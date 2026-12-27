"""USB devices on this computer, shared by all its printers."""
import asyncio
import glob
import json
import logging
import os
import re
import shutil
import tempfile
import time
from pathlib import Path

from . import boardedit, boardfiles, canbus
from .boardconfig import AVR, choices, katapult, settings
from .configs import MARK, SECTION, sections
from .jobs import Job, JobFailed
from .moonraker import MoonrakerError
from .newer import git, same_version
from .util import UserError, expand, read_json, write_json, write_text

log = logging.getLogger("klippantry.boards")
USB = {"1d50:614e": "klipper", "1d50:6177": "katapult",
       "0483:df11": "dfu", "2e8a:0003": "rp2040", "2e8a:000f": "rp2350",
       "1d50:606f": "can"}
BOOT = ("dfu", "katapult", "rp2040", "rp2350")
NAME = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,30}")
SERIAL = re.compile(r"usb-(Klipper|katapult|CanBoot)_([A-Za-z0-9_.-]+)-if00", re.I)
WAIT = 20
PAUSE = 1.5
ASK = 10
# "leave" starts the new firmware, so the board is gone before dfu-util has its last answer.
WRITTEN = b"File downloaded successfully"
# Just switched to flash mode, a board may need a moment longer than Klipper's script gives it.
EARLY = re.compile(rb"No DFU capable|Cannot open DFU|Lost device")
BASE = "[mcu {name}]\nserial: {path}"
CAN_BASE = "[mcu {name}]\ncanbus_uuid: {uuid}{interface}"
HINT = "# [resonance_tester]\n# accel_chip: {chip}\n# probe_points: <X>, <Y>, <Z>"
RULES = read_json(Path(__file__).resolve().parents[1] / "catalog/data/devices.json", [])
LINK = re.compile(r"usb-([A-Za-z0-9_.+-]+)-if[0-9a-f]{2}(?:-port\d+)?", re.I)


def field(folder, name):
    try:
        with open(folder / name, errors="replace") as f:
            value = f.read(128).strip()
        return "".join(c for c in value if c.isprintable() and c not in "<>")
    except OSError:                 # may have just been unplugged
        return ""


def inventory(root):
    usb = root / "sys/bus/usb/devices"
    folders = sorted(usb.glob("*"))
    # Interface names are part of the snapshot too. udev may finish later.
    ports = [(p, field(p, "devnum"), field(p, "idVendor"))
             for p in folders if ":" not in p.name]
    links = [(p, os.path.realpath(p)) for p in sorted((root / "dev/serial/by-id").glob("*"))
             if LINK.fullmatch(p.name) and p.exists()]
    return folders, ports, links


def interface(folder):
    return ":".join(field(folder, "bInterface" + key).lower()
                    for key in ("Class", "SubClass", "Protocol"))


def recognize(board, classes, interfaces, paths):
    def evidence(key, wanted):
        if key == "class":
            return "USB class " + wanted if wanted in classes else ""
        if key == "interface":
            return "USB " + wanted if wanted in interfaces else ""
        if key == "by_id":
            return next((p.name for p in paths if re.search(wanted, p.name, re.I)), "")
        value = board[key] or ""
        if key == "usb":
            return value if wanted in (value, value[:5] + "*") else ""
        return value if re.search(wanted, value, re.I) else ""

    for rule in RULES:
        for match in rule["match"]:
            fields = [evidence(k, v) for k, v in match.items()]
            if all(fields):
                board.update(device=rule, detected=" · ".join(fields))
                return


def devices(root, tree=None):
    folders, ports, links = tree or inventory(root)
    entries = {}
    for folder, _, vendor in ports:
        if not vendor:
            continue
        port = folder.name
        usb = (vendor + ":" + field(folder, "idProduct")).lower()
        entries[port] = dict(state=USB.get(usb), usb=usb, port=port, path=None,
                             serial=field(folder, "serial"), product=field(folder, "product"),
                             manufacturer=field(folder, "manufacturer"), chip="", paths=[])

    # Map each tty back to its physical USB parent, including multi-port bridges.
    for path, target in links:
        tty = root / "sys/class/tty" / Path(target).name / "device"
        board = next((entries[p] for p in reversed(Path(os.path.realpath(tty)).parts)
                      if p in entries), None)
        stem = LINK.fullmatch(path.name)[1]
        if not board:
            # Fallback for limited sysfs mounts and the simulator. Never pair
            # two converters just because they have the same vendor ID.
            matches = []
            for b in entries.values():
                if not b["port"]:
                    continue
                token = (b["serial"] or b["product"]).replace(" ", "_")
                if token and stem.endswith("_" + token):
                    matches.append(b)
            if len(matches) == 1:
                board = matches[0]
        if not board:
            # udev can be the only source of information.
            board = entries.setdefault("by-id/" + stem, dict(
                state=None, usb="", port="", serial=stem.split("_")[-1], path=None,
                manufacturer="", product="", chip="", paths=[]))
        board["paths"].append(path)

    found = []
    for b in entries.values():
        port = b["port"]
        paths = b.pop("paths")
        interfaces, classes = set(), set()
        if port:
            folder = root / "sys/bus/usb/devices" / port
            if (field(folder, "removable") == "fixed" or
                    re.search(r"\b(internal|integrated|built[ -]?in)\b", b["product"], re.I)):
                continue
            children = {p.name: p for p in folders if p.name.startswith(port + ":")}
            children.update({p.name: p for p in folder.glob(port + ":*")})
            interfaces = {interface(p) for p in children.values()}
            classes = {i[:2] for i in interfaces}
            classes.add(field(folder, "bDeviceClass").lower())
            if (classes & {"09", "e0"} or "01" in classes and "0e" not in classes
                    or any(i.startswith(("02:06:", "02:0d:")) for i in interfaces)
                    or b["state"] != "can" and any((p / "net").exists() for p in children.values())):
                continue
        for path in paths:
            match = SERIAL.fullmatch(path.name)
            if match:
                b["state"] = "klipper" if match[1].lower() == "klipper" else "katapult"
                b["chip"], _, serial = match[2].partition("_")
                if serial and not port:
                    b["serial"] = serial
                break
        description = " ".join([b["product"]] + [p.name for p in paths])
        if not b["state"] and (b["usb"] == "0483:5740" or
                               re.search("Marlin|3D[ _]Printer|STM32_Virtual", description, re.I)):
            b["state"] = "unknown"
        chip = boardfiles.CHIP.fullmatch(b["chip"]) or boardfiles.CHIP.search(b["product"])
        b["chip"] = boardfiles.chip_name(chip[0]).lower() if chip else ""
        if b["state"] in ("rp2040", "rp2350"):
            b["chip"] = b["state"]
        if b["state"] not in BOOT:
            recognize(b, classes, interfaces, paths)
        rule = b.get("device", {})
        if rule and rule["kind"] not in ("mcu", "can"):
            b["state"] = "device"
        if not b["state"]:
            continue
        b["paths"] = [str(p) for p in paths]
        if b["state"] in ("klipper", "katapult"):
            paths = [p for p in paths if SERIAL.fullmatch(p.name)]
        suffix = rule.get("serial_suffix", "")
        candidates = [p for p in paths if p.name.endswith(suffix)]
        b["path"] = str(candidates[0]) if len(candidates) == 1 else None
        key = b["serial"] or "port-" + port
        # The same 614e device may acquire its probe name only after udev runs.
        if b["state"] == "device" and b["usb"] != "1d50:614e":
            key = (b["usb"] or rule["id"]) + "-" + key
        b["key"] = "dfu-" + key if b["state"] == "dfu" else key
        found.append(b)
    return found


def mtime(path):
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return None


def address(option, value):
    return value if option.lower() == "serial" else canbus.uuid(value)


def configured(printer, stamps, includes, active):
    """Follow active includes. Only an MCU serial can own a managed board file."""
    for main in ("printer.cfg", "moonraker.conf"):
        files = {}
        start = printer.configs.dir / main
        stamps[start] = mtime(start)
        printer.configs._walk(start, files, includes)
        for path in files.values():
            stamps[path] = mtime(path)
            lines = path.read_text(errors="replace").splitlines()
            for section, marker, start, end in boardedit.blocks(lines):
                if not marker and section:
                    active[main].add(section)
                mcu = re.fullmatch(r"mcu (.+)", section, re.I)
                bare = [line.removeprefix(marker) for line in lines]
                own = {}
                if section and main == "printer.cfg" and not section.startswith("include "):
                    head = next((i for i in range(start, end) if SECTION.match(bare[i].lstrip())), start)
                    own = {o["rows"][0]: o for o in boardedit.options_of(bare, head + 1, end)
                           if o["name"] in ("serial", "canbus_uuid") and o["value"] and " " not in o["value"]}
                for i in range(start, end):
                    line = bare[i].split("#")[0].split(";")[0].strip()
                    if i in own:
                        serial = own[i]["name"], own[i]["value"]
                        name = mcu[1] if mcu else section
                        managed = bool(mcu and NAME.fullmatch(name)
                                       and path == printer.configs.managed_path("board-" + name, ".cfg")
                                       and not path.is_symlink() and lines[0].startswith(marker + MARK))
                        yield dict(file=str(path), line=i + 1, section=section, name=name,
                                   path=address(*serial), can=serial[0] != "serial",
                                   managed=managed, marker=marker,
                                   protected=section.lower() in boardedit.PROTECTED)
                    elif not marker:
                        for link in re.findall(r"/dev/serial/by-id/usb-[\w.+-]+", line):
                            yield dict(path=link)
            for block in boardedit.commented(lines) if main == "printer.cfg" else ():
                mcu = re.fullmatch(r"mcu (.+)", block["section"], re.I)
                option = next((o for o in ("serial", "canbus_uuid") if o in block["options"]), "serial")
                serial = block["options"].get(option)
                if mcu and serial and " " not in serial:
                    row = next(i for i in block["rows"]
                               if re.match(option + r"\b", lines[i][len(block["prefix"]):], re.I))
                    yield dict(file=str(path), line=row + 1, section=block["section"], name=mcu[1],
                               path=address(option, serial), can=option != "serial",
                               managed=False, marker=boardedit.COMMENTED, protected=False)
            for line in lines:
                if line.startswith("#*# "):
                    active[main].update(sections(line[4:]))


def aliases(root, path):
    # A simulator may use either /dev/... or the absolute path in its tree.
    local = root / path[1:] if path.startswith("/dev/") else Path(path)
    return {path, str(local), os.path.realpath(local)}


def flashtool(klipper=None):
    """Klipper ships a copy. The old CanBoot tool cannot tell chip and offset."""
    paths = [expand("~/katapult") / "scripts/flashtool.py"]
    if klipper:
        paths.append(klipper / "lib/katapult/flashtool.py")
    return next((p for p in paths if p.is_file()), None)


def flash_offset(vectors):
    """KiB in front of the firmware, from the address of its vector table. None: it does not tell."""
    for base, size in ((0x8000000, 0x200000), (0x10000000, 0x1000000)):
        if vectors is not None and base <= vectors < base + size:
            start = (vectors - base) & ~0x1ff       # an RP2040 starts 256 bytes later
            return start // 1024 if start % 1024 == 0 else start / 1024
    return None


def missing(state, mcu=None):
    tools = {"make": "make"}
    if mcu in AVR:
        tools.update({"avr-gcc": "gcc-avr", "avr-objcopy": "binutils-avr"})
    else:
        tools["arm-none-eabi-gcc"] = "gcc-arm-none-eabi"
    if state == "dfu":
        tools["dfu-util"] = "dfu-util"
    return [package for cmd, package in tools.items() if not shutil.which(cmd)]


def mode(board):
    return "pico" if board["state"].startswith("rp") else board["state"]


def choose(items, key):
    matches = [b for b in items if b["key"] == key]
    if len(matches) != 1:
        raise UserError("board_gone", 409)
    return matches[0]


def valid_name(name):
    if not isinstance(name, str) or not NAME.fullmatch(name) or name.lower() == "mcu":
        raise UserError("board_name")
    return name


class Boards:
    def __init__(self, server, types):
        self.server = server
        self.types = types
        self.download = self.expiry = None
        self.root = Path(os.environ.get("KLIPPANTRY_DEVICE_ROOT", "/")).resolve()
        self.path = server.data / "ignored-boards.json"
        self.ignored = read_json(self.path, {})
        if isinstance(self.ignored, list):
            self.ignored = {key: dict(name=key, date=None) for key in self.ignored}
        self.absent = {}
        self.back = {}
        self.serials = []
        self.lock = asyncio.Lock()
        self.last = None
        self.seen_path = server.data / "seen-devices.json"
        self.seen = set(read_json(self.seen_path, []))
        self.first = not self.seen_path.exists()
        self.new = set()
        self.choices_path = server.data / "device-choices.json"
        self.choices = read_json(self.choices_path, {})
        self.known_path = server.data / "known-boards.json"
        self.known = read_json(self.known_path, {})     # key: type, port and bootloader when last flashed
        self.asking = asyncio.Lock()
        self.tree = None
        self.stamps = {}
        self.includes = {}
        self.can = []               # CAN interfaces
        self.nodes = {}             # uuid: interface and application, from the last search
        self.netstate = None

    def klipper(self):
        """Any printer's Klipper checkout, for the tools that come with it."""
        return next((p.host.klipper for p in self.server.printers.values()
                     if (p.host.klipper / "lib/katapult/flashtool.py").is_file()), None)

    def network(self):
        found = canbus.interfaces(self.root)
        if found != self.netstate:
            self.links(found)
        up = {i["name"] for i in found if i["up"]}
        self.nodes = {k: n for k, n in self.nodes.items() if n["interface"] in up}

    def links(self, found):
        details = canbus.details(self.root) if found else {}
        self.can = [dict(i, **details.get(i["name"], dict(speed=None, state=""))) for i in found]
        for i in self.can:
            if i["bridge"]:
                i["speed"] = None       # its firmware decides, whatever Linux says
        self.netstate = found

    def scan(self, force=False):
        tree = inventory(self.root)
        self.network()
        changed = force or tree != self.tree
        if (not changed and all(mtime(p) == t for p, t in self.stamps.items())
                and all([Path(p) for p in sorted(glob.glob(os.path.join(str(base), pattern)))] == files
                        for (base, pattern), files in self.includes.items())):
            return self.cached

        hardware = devices(self.root, tree) if changed else self.hardware
        items = [b.copy() for b in hardware]
        stamps, includes = {}, {}
        managed, ports, serials = [], [], []
        for b in items:
            paths = set()
            for link in b.pop("paths"):
                paths.update(aliases(self.root, link))
            if b["port"]:
                # The tty may already be in use before udev makes the link.
                usb = self.root / "sys/bus/usb/devices" / b["port"]
                for tty in usb.glob("*/tty/tty*"):
                    paths.update(aliases(self.root, "/dev/" + tty.name))
            ports.append(paths)
            b.update(used_by=[], missing=[], flashtool=True)
            if b["state"] in BOOT:
                b["missing"] = missing(b["state"])
                if b["state"] == "katapult":
                    b["flashtool"] = bool(flashtool(self.klipper()))

        offered = {addon for b in items for addon in b.get("device", {}).get("addons", [])}
        installed = set()
        for p in self.server.printers.values():
            active = {"printer.cfg": set(), "moonraker.conf": set()}
            for entry in configured(p, stamps, includes, active):
                serial = entry["path"]
                if entry.get("can"):
                    serials.append(dict(entry, printer=p.id))
                    if entry["managed"]:
                        managed.append(dict(entry, printer=p.id))
                    continue
                if "section" in entry and Path(serial).parent in (
                        Path("/dev/serial/by-id"), self.root / "dev/serial/by-id"):
                    serials.append(dict(entry, printer=p.id))
                if entry.get("marker"):
                    continue
                paths = aliases(self.root, serial)
                for b, port in zip(items, ports):
                    if paths & port and p.name not in b["used_by"]:
                        b["used_by"].append(p.name)
                if entry.get("managed"):
                    managed.append(dict(entry, printer=p.id))
            for addon in offered & p.catalog.items.keys():
                if p.host.detect(p.catalog[addon], active["printer.cfg"], active["moonraker.conf"]):
                    installed.add(addon)

        keys = {b["key"] for b in items if b["state"] not in BOOT}
        self.new.intersection_update(keys)
        if self.first or keys - self.seen:
            write_json(self.seen_path, sorted(self.seen | keys))
            if not self.first:
                self.new.update(keys - self.seen)
            self.seen.update(keys)
            self.first = False
        self.tree, self.hardware = tree, hardware
        self.stamps, self.includes = stamps, includes
        self.serials = serials
        self.cached = items, managed, installed
        return self.cached

    def connections(self):
        # Check existence even on a cached scan and for unknown by-id names.
        absent, back, gone, off, used = {}, {}, [], [], []
        in_use = {(e["printer"], e["path"]) for e in self.serials if not e["marker"]}
        # With Klipper ready the controller answers again: nothing left to say.
        running = {p.id for p in self.server.printers.values()
                   if p.moonraker.klippy_state == "ready"}
        for entry in self.serials:
            serial = entry["path"]
            key = entry["printer"], entry["section"], serial
            path = self.root / serial[1:] if serial.startswith("/dev/") else Path(serial)
            if entry.get("can"):
                # Only a search tells who is on the bus. Never call one missing.
                seen = serial in self.nodes
                if entry["marker"] == boardedit.COMMENTED:
                    if seen and (entry["printer"], serial) not in in_use:
                        off.append(dict(entry, connected=True))
                elif entry["marker"]:
                    off.append(dict(entry, connected=True))
                elif not entry["protected"]:
                    used.append(entry)
                continue
            if entry["marker"] == boardedit.COMMENTED:
                # Old remarks are the user's business until the device is there.
                if path.exists() and (entry["printer"], serial) not in in_use:
                    off.append(dict(entry, connected=True))
            elif entry["marker"]:
                off.append(dict(entry, connected=path.exists()))
            elif not path.exists():
                since, count = self.absent.get(key, (time.time(), 0))
                absent[key] = since, count + 1
                if count:
                    gone.append(dict(entry, since=since))
            elif (entry["printer"] not in running
                  and (key in self.back or self.absent.get(key, (0, 0))[1] >= 2)):
                back[key] = self.back.get(key, time.time())
            if not entry["marker"] and not entry["protected"] and path.exists():
                used.append(entry)
        self.absent, self.back = absent, back
        return gone, off, used, [dict(e, returned=back[k]) for e in self.serials
                           if (k := (e["printer"], e["section"], e["path"])) in back]

    async def refresh(self, force=False):
        async with self.lock:
            cached, managed, installed = await asyncio.to_thread(self.scan, force)
            items = []
            installed = installed.union(*(p.installed_state for p in self.server.printers.values()))
            for item in cached:
                key = item["key"]
                rule = item.get("device", {})
                choice = next((o for o in rule.get("options", [])
                               if o["id"] == self.choices.get(key)), None)
                addons = (choice or rule).get("addons", [])
                configured = bool(item["used_by"] or addons and installed.issuperset(addons))
                if configured:
                    self.new.discard(key)
                prompt = (item["state"] in BOOT or
                          key in self.new and item["state"] != "unknown" and not rule.get("quiet"))
                items.append(dict(item, configured=configured, ignored=key in self.ignored, prompt=prompt,
                                  choice=choice and choice["id"], suggested=self.suggest(item)))
            items += self.on_bus()
            busy = any(p.moonraker.busy or not p.moonraker.connected
                       or p.moonraker.klippy_state == "disconnected"
                       or p.moonraker.klippy_state == "ready" and not p.moonraker.print_state
                       for p in self.server.printers.values())
            gone, off, used, back = self.connections()
            data = dict(items=items, can=self.can, managed=managed, busy=busy, missing=gone, off=off, used=used, back=back,
                        running=bool(self.server.jobs.running),
                        printing=[p.id for p in self.server.printers.values() if p.moonraker.busy],
                        ignored=[dict(key=k, **v) for k, v in self.ignored.items()])
            if data != self.last:
                self.last = data
                for p in self.server.printers.values():
                    p.broadcast("boards", data)
            return data

    def suggest(self, item):
        """The type it was flashed as, or the one its own name gives away. Never a guess from the chip."""
        known = self.known.get(item["key"])
        if not known and item["state"] == "dfu" and item["port"]:
            # In flash mode the chip has another serial number, but it still sits at the same port.
            known = next((k for k in self.known.values() if k.get("port") == item["port"]), None)
        if known:
            return known["type"]
        if item["state"] not in ("klipper", "katapult"):
            return None
        names = " ".join([item["serial"], item["product"], Path(item["path"] or "").name])
        return next((t["id"] for t in self.types if "by_id" in t and item["chip"] == t["mcu"]
                     and re.search(t["by_id"], names, re.I)), None)

    def remember(self, key, port, type_id, offset=None):
        old = self.known.pop(key, {})
        for other in self.known.values():
            if port and other.get("port") == port:
                other["port"] = ""
        if offset is None and old.get("type") == type_id:
            offset = old.get("bootloader")
        self.known[key] = dict(type=type_id, port=port, bootloader=offset)
        write_json(self.known_path, self.known)

    async def ask(self, printer, board):
        """Version and flash offset, from the board itself. Only while no Klipper uses it."""
        tool = canbus.simulated(self.root, "mcuinfo")
        argv = [tool] if tool else [str(expand("~/klippy-env/bin/python")),
                                    str(Path(__file__).with_name("mcuinfo.py")), str(printer.host.klipper)]
        async with self.asking:
            try:
                run = await asyncio.create_subprocess_exec(
                    *argv, board["path"], stdin=asyncio.subprocess.DEVNULL,
                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
            except OSError:
                return {}
            try:
                out, _ = await asyncio.wait_for(run.communicate(), ASK)
                found = json.loads(out.decode(errors="replace").splitlines()[-1])
                return dict(version=str(found["version"]), offset=flash_offset(found.get("vectors")))
            except (asyncio.TimeoutError, ValueError, LookupError, TypeError):
                return {}
            finally:
                if run.returncode is None:
                    run.kill()
                    await run.wait()

    def sections(self, board):
        """The controllers in the configurations that are this board."""
        paths = aliases(self.root, board["path"]) if board["path"] else set()
        return [e for e in self.serials if not e["marker"] and not e.get("can")
                and paths & aliases(self.root, e["path"])]

    async def host_version(self, printer):
        """What a build would give now. The running Klipper may be older."""
        return await asyncio.to_thread(git, printer.host.klipper, "describe", "--always", "--tags", "--long") or ""

    @staticmethod
    async def versions(printer):
        """Firmware of each controller Klipper is connected to, by section."""
        try:
            names = [o for o in (await printer.moonraker.call("printer.objects.list"))["objects"]
                     if o == "mcu" or o.startswith("mcu ")]
            status = await printer.moonraker.query(*names) if names else {}
        except (MoonrakerError, KeyError):
            return {}
        return {n: (status.get(n) or {}).get("mcu_version") or "" for n in names}

    async def look(self, printer, body):
        """Is the firmware of this board older than Klipper, and where does it start?"""
        data = await self.refresh()
        board = choose(data["items"], body.get("key"))
        if board["state"] != "klipper" or not board["path"]:
            raise UserError("board_mode", 409)
        if self.server.jobs.running:
            raise UserError("job_running", 409)
        if board["used_by"]:
            found = dict(offset=(self.known.get(board["key"]) or {}).get("bootloader"))
            for entry in self.sections(board):
                has = (await self.versions(self.server.printers[entry["printer"]])).get(entry["section"])
                found["version"] = has or found.get("version", "")
        else:
            found = await self.ask(printer, board)
        host, version = await self.host_version(printer), found.get("version") or ""
        return dict(host=host, version=version, offset=found.get("offset"),
                    old=bool(host and version) and not same_version(host, version))

    async def outdated(self, printer):
        """Controllers of this printer with other firmware than Klipper. `key`: can be updated from here."""
        items = (await self.refresh())["items"]
        host, found = await self.host_version(printer), []
        chips = await asyncio.to_thread(choices, printer.host.klipper)
        for section, version in (await self.versions(printer)).items():
            if not host or not version or same_version(host, version):
                continue
            board = next((b for b in items if b["state"] == "klipper" and b["path"] and not b.get("bus")
                          and chips.get(b["chip"], {}).get("update")
                          and any(e["printer"] == printer.id and e["section"] == section
                                  for e in self.sections(b))), None)
            found.append(dict(section=section, version=version, key=board and board["key"]))
        return dict(host=host, boards=found)

    def on_bus(self):
        """Boards found by the last search, shaped like the USB ones."""
        items = []
        for uuid, node in sorted(self.nodes.items()):
            key = "can-" + uuid
            names = {self.server.printers[e["printer"]].name for e in self.serials
                     if e.get("can") and e["path"] == uuid and not e["marker"]}
            items.append(dict(
                key=key, bus="can", uuid=uuid, interface=node["interface"], state=node["state"],
                usb="", port="", path=None, serial=uuid, product="", manufacturer="", chip="",
                used_by=sorted(names), configured=bool(names), missing=missing("katapult"),
                flashtool=bool(canbus.simulated(self.root, "flashtool") or flashtool(self.klipper())),
                ignored=key in self.ignored, prompt=False, choice=None))
        return items

    async def search(self, printer, body):
        """Look for boards on one CAN interface."""
        await self.refresh(force=True)
        if self.server.jobs.running:
            raise UserError("job_running", 409)
        for other in self.server.printers.values():
            await other.need_idle()
        name = body.get("interface")
        if name not in [i["name"] for i in self.can if i["up"]]:
            raise UserError("can_down", 409)
        await self.ask_bus(printer, name)
        # A bus that gave up looks "up" all the same.
        await asyncio.to_thread(lambda: self.links(canbus.interfaces(self.root)))
        return await self.refresh()

    async def ask_bus(self, printer, name):
        async with self.lock:
            found = await canbus.query(self.root, printer.host.klipper, name)
            self.nodes = {k: n for k, n in self.nodes.items() if n["interface"] != name}
            self.nodes.update({k: dict(interface=name, state=app) for k, app in found.items()})
        return found

    async def run(self):
        while True:
            try:
                await self.refresh()
            except Exception:
                log.exception("USB scan failed")
            await asyncio.sleep(3)

    async def ignore(self, key, ignored):
        if not isinstance(ignored, bool) or not isinstance(key, str):
            raise UserError("bad_request")
        if ignored:
            item = choose((await self.refresh())["items"], key)
            rule = item.get("device", {})
            choice = next((o for o in rule.get("options", []) if o["id"] == item["choice"]), {})
            name = choice.get("name") or rule.get("name") or item["product"] or item["chip"] or key
            self.ignored[key] = dict(name=name, date=time.time())
        else:
            if self.ignored.pop(key, None) and key in self.seen:
                self.seen.discard(key)
                write_json(self.seen_path, sorted(self.seen))
                self.tree = None
        write_json(self.path, self.ignored)
        await self.refresh()

    async def identify(self, key, option):
        item = choose((await self.refresh())["items"], key)
        if option not in [o["id"] for o in item.get("device", {}).get("options", [])]:
            raise UserError("bad_request")
        self.choices[key] = option
        write_json(self.choices_path, self.choices)
        await self.refresh()

    async def files(self, printer):
        async with self.lock:
            return await asyncio.to_thread(boardfiles.read, printer.host.klipper / "config")

    async def profile(self, printer, type_id):
        if not isinstance(type_id, str):
            raise UserError("board_type")
        if type_id == "other":
            return dict(name="Klipper", id=type_id)
        for profile in self.types:
            if profile["id"] == type_id:
                return profile
        files, _ = await self.files(printer)
        if type_id not in files:
            raise UserError("board_type")
        return files[type_id]

    def check_target(self, items, b, profile, action):
        state = b["state"] if b else "unknown"
        mcu = profile["mcu"]
        if b and b.get("bus") == "can":
            # Only Katapult takes firmware from the bus, and only CAN firmware answers there again.
            if (action not in ("flash", "download") or b["used_by"] or profile["connection"] != "can"
                    or state not in ("klipper", "katapult")):
                raise UserError("board_mode", 409)
            if any(b["uuid"] == i["bridge"] for i in self.can):
                raise UserError("can_bridge", 409)
            if action == "flash":
                if not profile["offset"]:
                    raise UserError("can_offset", 409)
                if not b["flashtool"]:
                    raise UserError("board_flashtool", 409)
                speed = next((i["speed"] for i in self.can if i["name"] == b["interface"]), None)
                if speed and speed != profile["speed"]:
                    raise UserError("can_speed", 409, speed=speed // 1000)
            packages = missing("katapult", mcu)
            if packages:
                raise UserError("board_tools", 409, missing=packages)
            return
        if b and (b["chip"] and b["chip"] != mcu or state == "dfu" and not mcu.startswith("stm32")):
            raise UserError("board_type")
        if action != "download":
            # Only an update may take a board from Klipper: it stops Klipper meanwhile.
            if not b or b["used_by"] and action != "update" or profile["uart"]:
                raise UserError("board_mode", 409)
            if action == "katapult":
                if state != "dfu" and not state.startswith("rp"):
                    raise UserError("board_mode", 409)
                if sum(mode(d) == mode(b) for d in items) != 1:
                    raise UserError("board_many", 409)
            elif action == "update":
                if (state != "klipper" or not b["path"] or b["chip"] != mcu
                        or profile["offset"] not in profile["update"]
                        or profile.get("flash") == "sd" or profile.get("no_make")):
                    raise UserError("board_mode", 409)
            else:
                if (action != "flash" or state not in BOOT
                        or state == "katapult" and (not b["path"] or not profile["offset"])
                        or state.startswith("rp") and profile["offset"]):
                    raise UserError("board_mode", 409)
                if sum(mode(d) == mode(b) for d in items) != 1:
                    raise UserError("board_many", 409)
                if not b["flashtool"]:
                    raise UserError("board_flashtool", 409)
        packages = missing(state if action in ("flash", "katapult") else action, mcu)
        if packages:
            raise UserError("board_tools", 409, missing=packages)

    async def firmware(self, printer, body):
        valid_name(body.get("name"))
        key, action = body.get("key"), body.get("action", "flash")
        profile = await self.profile(printer, body.get("type"))
        items = (await self.refresh(force=True))["items"]
        board = choose(items, key) if key is not None else None
        state = board["state"] if board else "unknown"
        chip = profile.get("chip")
        mcu = profile.get("mcu") or (chip and chip.lower()) or (board and board["chip"]) or body.get("mcu")
        if (not isinstance(mcu, str) or board and board["chip"] and board["chip"] != mcu
                or profile.get("chips") and mcu.upper() not in profile["chips"]
                or "mcu" in body and mcu != body["mcu"]):
            raise UserError("board_type")
        # Over the bus it is Katapult that writes, also when Klipper answers now.
        start = "katapult" if board and board.get("bus") == "can" else state
        if start in profile or start == "katapult":
            # Katapult's own place may differ from the maker's bootloader. It is compared before writing.
            profile = dict(profile, bootloader=profile.get(start))
        answers, read = body.get("settings", {}), False
        chips = await asyncio.to_thread(choices, printer.host.klipper) if action == "update" else {}
        if action == "update" and isinstance(answers, dict) and answers.get("bootloader") == "read":
            # The board says it itself, once Klipper has let go of it. Any valid one will do until then.
            if not chips.get(mcu, {}).get("update"):
                raise UserError("board_mode", 409)
            read, answers = True, {k: v for k, v in answers.items() if k != "bootloader"}
            profile = dict(profile, bootloader=chips[mcu]["update"][0])
        build = (katapult if action == "katapult" else settings)(mcu, profile, answers)
        profile = dict(profile, **build, mcu=mcu, type=body["type"])
        if action == "update":
            profile["update"] = chips[mcu]["update"]
        self.check_target(items, board, profile, action)
        if action == "katapult":
            job = Job("firmware", "Katapult · " + profile["name"])
            return await printer.jobs.start(job, self.server.printers.values(),
                                            lambda: self.bootloader(printer, job, board, profile))
        if action == "update" and board["used_by"] and profile["connection"] != "usb":
            raise UserError("board_mode", 409)     # its [mcu] would lose it
        job = Job("build" if action == "download" else "firmware", profile["name"])
        if board and action != "download" and not board.get("bus"):
            self.remember(board["key"], board["port"], body["type"])
        if action == "update":
            return await printer.jobs.start(job, self.server.printers.values(),
                                            lambda: self.update(printer, job, board, profile, answers, read))
        return await printer.jobs.start(job, self.server.printers.values(),
                                        lambda: self.build(printer, job, board, profile, action))

    def discard(self):
        if self.expiry:
            self.expiry.cancel()
        self.download = self.expiry = None

    async def compile(self, job, jobs, tmp, what, source, profile):
        """Build `what` with exactly the wanted settings."""
        # Both expand these unquoted in their make recipes.
        if not re.fullmatch(r"[/A-Za-z0-9_.-]+", tmp):
            raise JobFailed("The build path must be safe for make.")
        lines, address = profile["kconfig"], profile.get("launch", profile["address"])
        config = Path(tmp) / ".config"
        out = Path(tmp) / "out"
        make = ["make", "-j1", "KCONFIG_CONFIG=" + str(config), "OUT=%s/" % out]

        async def run(argv):
            if await jobs._exec(job, argv, cwd=str(source)):
                raise JobFailed("%s failed." % argv[0])

        jobs._step(job, "Build %s for %s" % (what, profile["name"]))
        write_text(config, "\n".join(lines) + "\n")
        await run(make + ["olddefconfig"])
        saved = config.read_text().splitlines()
        for line in lines:
            if line not in saved:
                raise JobFailed("%s did not accept %s. Check the %s version." % (what, line, what))
        symbol = "CONFIG_LAUNCH_APP_ADDRESS=" if "launch" in profile else "CONFIG_FLASH_APPLICATION_ADDRESS="
        addresses = [int(line.split("=")[1], 0) for line in saved if line.startswith(symbol)]
        if addresses and addresses != [address]:
            raise JobFailed("Unexpected Klipper flash address. Check the bootloader.")
        await run(make)
        if config.read_text().splitlines() != saved:
            raise JobFailed("The %s configuration changed during the build." % what)
        return make, out, run

    async def same(self, board, profile, action):
        """The board the user chose must still be there, alone and unchanged."""
        try:
            before = (await self.refresh(force=True))["items"]
            now = choose(before, board["key"])
            self.check_target(before, now, profile, action)
        except UserError as exc:
            raise JobFailed("Check the board and leave only one in flash mode (%s)." % exc) from None
        if any(now[k] != board[k] for k in ("state", "usb", "port", "path")):
            raise JobFailed("The selected board changed during the build.")
        return before

    async def bootloader(self, printer, job, board, profile):
        """Katapult on an empty chip. Klipper follows over USB or the CAN bus."""
        jobs = printer.jobs
        jobs._step(job, "Get Katapult")
        source, _ = await jobs._clone(job, printer.catalog["katapult"])
        with tempfile.TemporaryDirectory(dir=self.server.data.resolve(), prefix="firmware-") as tmp:
            make, out, run = await self.compile(job, jobs, tmp, "Katapult", source, profile)
            await jobs._check_idle(self.server.printers.values())
            before = await self.same(board, profile, "katapult")
            command = None
            if board["state"].startswith("rp") and self.root == Path("/"):
                # Katapult's own "make flash" takes any board that waits. Name this one.
                tool = "lib/rp2040_flash/rp2040_flash"
                await run(make + [tool])
                before = await self.same(board, profile, "katapult")
                usb = self.root / "sys/bus/usb/devices" / board["port"]
                command = ["sudo", tool, str(out / "katapult.withclear.uf2"), field(usb, "busnum"), field(usb, "devnum")]
                if not all(n.isdecimal() for n in command[-2:]):
                    raise JobFailed("The selected board changed during the build.")
            jobs._step(job, "Flash Katapult")
            await run(command or self.flash(board, make, out / "katapult.bin",
                                            "0x%x:mass-erase:force:leave" % profile["address"]))
            if profile["connection"] == "usb":
                jobs._step(job, "Wait for Katapult USB")
                await self.wait(job, board, profile, before, "katapult")
            else:
                await self.gone(jobs, job, board, profile)

    async def update(self, printer, job, board, profile, answers, read):
        """New firmware for a board with Klipper. Whoever uses it is stopped meanwhile and started again."""
        jobs, entries = printer.jobs, self.sections(board)
        users = [p for p in self.server.printers.values() if p.name in board["used_by"]]
        await jobs._check_idle(self.server.printers.values())
        for user in users:
            await user.jobs._note_state(job)
        stopped, problems = [], []
        try:
            for user in users:
                jobs._step(job, "Stop Klipper for %s" % user.name)
                stopped.append(user)
                await user.jobs._klipper_service("stop")
            jobs._step(job, "Ask the board for its version and bootloader")
            found = await self.ask(printer, board)
            offset = found.get("offset")
            job.say("Klipper %s, bootloader offset: %s" % (
                found.get("version") or "?", "?" if offset is None else "%g KiB" % offset))
            if offset is not None and offset != profile["offset"]:
                if offset not in profile["update"]:
                    raise JobFailed("Its firmware starts after %g KiB. Klipper cannot update that. "
                                    "Nothing was written." % offset)
                answers = {k: v for k, v in answers.items() if k != "bootloader"}
                profile = dict(profile, **settings(profile["mcu"], dict(profile, bootloader=offset), answers))
            elif offset is None and read:
                raise JobFailed("The board does not tell its bootloader offset. Nothing was written. "
                                "Choose the offset yourself and start again.")
            await self.build(printer, job, board, profile, "update")
            if job.result != board["path"]:
                self.follow(job, entries, job.result)
        finally:
            for user in stopped:
                try:
                    jobs._step(job, "Start Klipper for %s" % user.name)
                    await user.jobs._klipper_service("start")
                    await jobs._settled(job, user)
                except (JobFailed, MoonrakerError) as exc:
                    job.say(str(exc), "31")
                    problems.append(str(exc))
        if problems:
            raise JobFailed("The new firmware is on the board, but Klipper reports a problem.\n" + "\n".join(problems))

    def follow(self, job, entries, path):
        """Some makers' firmware has a serial number of its own. Ours has the chip's: another address."""
        done = set()
        for entry in entries:
            printer = self.server.printers[entry["printer"]]
            if (entry["file"], entry["line"]) in done or not entry["path"].startswith("/dev/serial/by-id/"):
                continue
            done.add((entry["file"], entry["line"]))
            try:
                body = dict(action="connect", options=[("serial", path)],
                            revision=boardedit.plan(printer, entry)[0]["revision"])
                edits = boardedit.changes(printer, entry, body)
                boardedit.apply(printer, job, printer.configs.backup("before-" + job.kind, title=job.title), edits)
            except UserError:
                raise JobFailed("The new firmware is on the board and has a new address. Put it into [%s] in %s "
                                "yourself:\nserial: %s" % (entry["section"], entry["file"], path)) from None

    async def write(self, job, jobs, source, board, make, binary, target, command):
        """Run the flash tool. Its exit code alone says too little about a DFU board."""
        said = bytearray()
        job.stream.watchers.add(said.extend)
        try:
            code = await jobs._exec(job, command, cwd=str(source))
        finally:
            job.stream.watchers.discard(said.extend)
        if not code:
            return
        if WRITTEN in said:
            job.say("The firmware is written. The board restarted before dfu-util got its last answer.")
            return
        waiting = board["state"] == "klipper" and await self.in_dfu(board)
        if waiting and EARLY.search(said):
            job.say("The board needed longer to get into flash mode. It is ready now, so once more.")
            await asyncio.sleep(PAUSE)
            await self.write(job, jobs, source, waiting, make, binary, target,
                             self.flash(waiting, make, binary, target))
            return
        raise JobFailed("%s failed.%s" % (Path(command[command[0] == "sudo"]).name, " The board waits in flash mode: open it under "
                                          "USB devices and flash it from there." if waiting else ""))

    async def in_dfu(self, board):
        end = time.monotonic() + WAIT / 4
        while board["port"] and time.monotonic() < end:
            for b in await asyncio.to_thread(devices, self.root):
                if b["state"] == "dfu" and b["port"] == board["port"]:
                    return b
            await asyncio.sleep(.5)
        return None

    async def build(self, printer, job, board, profile, action):
        self.discard()
        jobs = printer.jobs
        with tempfile.TemporaryDirectory(dir=self.server.data.resolve(), prefix="firmware-") as tmp:
            make, out, run = await self.compile(job, jobs, tmp, "Klipper", printer.host.klipper, profile)
            await jobs._check_idle(self.server.printers.values())
            if action == "download":
                binary = out / "klipper.bin"
                if profile["mcu"].startswith("rp") and not profile["offset"]:
                    binary = out / "klipper.uf2"
                if profile["mcu"] in AVR:
                    binary = out / "klipper.elf.hex"
                # Only fixed Klipper converters, never run commands from a comment.
                converter = profile.get("converter")
                if converter:
                    converted = out / "converted"
                    if converter == "srec":
                        await run(["arm-none-eabi-objcopy", "-O", "srec", str(out / "klipper.elf"), str(converted)])
                    else:
                        await run(["python3", "scripts/" + converter, str(binary), str(converted)])
                    binary = converted
                job.result = profile.get("filename") or binary.name
                content = await asyncio.to_thread(binary.read_bytes)
                if job.cancelled or not content:
                    raise JobFailed("No firmware available.")
                self.download = (printer.id, job.id, job.result, content)
                self.expiry = asyncio.get_running_loop().call_later(3600, self.discard)
                return
            before = await self.same(board, profile, action)
            if board.get("bus") == "can":
                await self.flash_can(printer, job, board, profile, out / "klipper.bin", run)
                return
            target = "0x%x:leave" % profile["address"]
            command = self.flash(board, make, out / "klipper.bin", target)
            if board["state"] == "katapult":
                await self.compare(printer, job, command[:-2], profile, out / "klipper.bin")
            jobs._step(job, "Flash %s" % profile["name"])
            await self.write(job, jobs, printer.host.klipper, board, make, out / "klipper.bin", target, command)
            if profile["connection"] == "usb":
                jobs._step(job, "Wait for Klipper USB")
                await self.wait(job, board, profile, before)
            else:
                await self.gone(jobs, job, board, profile)

    async def gone(self, jobs, job, board, profile):
        """CAN firmware does not come back as a USB serial device. A bridge comes back as an adapter."""
        bridge = profile["connection"] == "bridge"
        jobs._step(job, "Wait for the CAN adapter" if bridge else
                   "Wait for the board to leave USB flash mode")
        end, calm = time.monotonic() + WAIT, 0
        while time.monotonic() < end:
            if job.cancelled:
                raise JobFailed("Cancelled.")
            items = await asyncio.to_thread(devices, self.root)
            here = [b for b in items if b["key"] == board["key"] or board["port"] and b["port"] == board["port"]]
            if bridge:
                done = any(b["state"] == "can" for b in here)
            else:
                # It may only be on its way back to flash mode.
                calm = 0 if any(b["state"] in BOOT for b in here) else calm + 1
                done = calm > 2
            if done:
                await self.refresh()
                return
            await asyncio.sleep(.5)
        if bridge:
            raise JobFailed("The firmware was written, but no CAN adapter appeared. Press reset and check the CAN pins.")
        raise JobFailed("The board is still in flash mode. Press reset and check the boot jumper.")

    async def compare(self, printer, job, tool, profile, binary):
        """Ask Katapult for chip and offset before anything is written. It takes any firmware."""
        jobs = printer.jobs
        jobs._step(job, "Check chip and bootloader offset")
        said = await jobs._read(job, tool + ["-s", "-f", str(binary)], cwd=str(printer.host.klipper))
        chip = re.search(r"MCU type:\s*(\S+)", said)
        start = re.search(r"Application Start:\s*0x\s*([0-9a-f]+)", said, re.I)
        if not chip or not start:
            raise JobFailed("Katapult did not name its chip and offset. Nothing was written.")
        if boardfiles.chip_name(chip[1]).lower() != profile["mcu"]:
            raise JobFailed("The chip is %s, not %s. Nothing was written." % (chip[1], profile["mcu"]))
        if int(start[1], 16) != profile["address"]:
            raise JobFailed("Katapult starts Klipper at 0x%s, this firmware is built for 0x%x. "
                            "Nothing was written. Choose the matching bootloader offset."
                            % (start[1], profile["address"]))
        await jobs._check_idle(self.server.printers.values())

    async def flash_can(self, printer, job, board, profile, binary, run):
        """Over the bus. Ask Katapult for chip and offset before writing anything."""
        jobs, name, uuid = printer.jobs, board["interface"], board["uuid"]
        tool = canbus.simulated(self.root, "flashtool")
        tool = [tool] if tool else ["python3", str(flashtool(self.klipper()))]
        if not Path(tool[-1]).is_file():
            raise JobFailed("Katapult flash tool missing.")
        tool += ["-i", name, "-u", uuid]
        if board["state"] == "klipper":
            jobs._step(job, "Ask the board to start Katapult")
            await run(tool + ["-r"])
            await asyncio.sleep(PAUSE)
        try:
            await self.compare(printer, job, tool, profile, binary)
        except JobFailed as exc:
            raise JobFailed("%s\nSwitch the board off and on before the next search. Without Katapult on it, "
                            "it can only be flashed over USB." % exc) from None
        jobs._step(job, "Flash %s over CAN" % profile["name"])
        await run(tool + ["-f", str(binary)])
        # The tool has read the firmware back. Few searches: they disturb the bus.
        jobs._step(job, "Wait for Klipper on the CAN bus")
        for _ in range(2):
            await asyncio.sleep(2 * PAUSE)
            if (await self.ask_bus(printer, name)).get(uuid) == "klipper":
                job.result = uuid
                await self.refresh()
                return
        raise JobFailed("The firmware was written and read back, but Klipper does not answer on %s. Search again. "
                        "If it stays silent, speed or CAN pins are wrong: flash the board over USB." % name)

    def flash(self, board, make, binary, target):
        state, binary = board["state"], str(binary)
        # A simulated USB tree must never send a command to the host's USB bus.
        simulated = self.root != Path("/")
        if state == "katapult":
            tool = flashtool(self.klipper())
            if not tool:
                raise JobFailed("Katapult flash tool missing.")
        elif simulated:
            tool = self.root / "bin" / ("dfu-util" if state == "dfu" else "make")
        if simulated and (not tool.is_file() or self.root not in tool.resolve().parents):
            raise JobFailed("Simulation only. No simulated flash tool.")
        if state == "dfu":
            cmd = [str(tool)] if simulated else ["sudo", "dfu-util"]
            if re.fullmatch(r"\d+-[\d.]+", board["port"]):
                cmd += ["-p", board["port"]]
            if board["serial"]:
                if not re.fullmatch(r"[a-zA-Z0-9._-]+", board["serial"]):
                    raise JobFailed("Invalid DFU serial number.")
                cmd += ["-S", board["serial"]]
            return cmd + ["-d", ",0483:df11", "-R", "-a", "0", "-s", target,
                          "-D", binary]
        if state == "katapult":
            return ["python3", str(tool), "-d", board["path"], "-f", binary]
        if simulated:
            make = [str(tool)] + make[1:]
        device = board["path"] if state == "klipper" else board["usb"]
        if not re.fullmatch(r"[/A-Za-z0-9_.:-]+", device):
            raise JobFailed("Invalid USB device path.")
        return make + ["flash", "FLASH_DEVICE=" + device]

    async def wait(self, job, board, profile, before, state="klipper"):
        paths = {b["path"] for b in before if b["state"] == state}
        updating = board["state"] == "klipper"
        if updating:
            paths.discard(board["path"])
        end = time.monotonic() + WAIT
        while time.monotonic() < end:
            if job.cancelled:
                raise JobFailed("Cancelled.")
            items = await asyncio.to_thread(devices, self.root)
            new = [b for b in items if b["state"] == state and b["path"]
                   and b["path"] not in paths and b["chip"] == profile["mcu"]
                   and (not updating or board["port"] or b["path"] == board["path"])
                   and (not board["port"] or not b["port"] or b["port"] == board["port"])]
            gone = not any(b["state"] == board["state"] and b["key"] == board["key"] for b in items)
            if len(new) == 1 and (updating or gone):
                job.result = new[0]["path"]
                job.say(job.result)
                self.remember(new[0]["key"], new[0]["port"], profile["type"],
                              profile["offset"] if state == "klipper" else None)
                await self.refresh()
                return
            await asyncio.sleep(.5)
        raise JobFailed("No new serial device. Press reset and check the boot jumper.")

    async def device(self, printer, body):
        data = await self.refresh(force=True)
        for group in ("missing", "off", "used", "managed"):
            for device in data[group]:
                if (device["printer"] == printer.id and all(device[k] == body.get(k)
                        for k in ("file", "line", "path", "section"))):
                    if device["protected"]:
                        raise UserError("board_protected", 409)
                    if group == "managed" and body.get("action") not in ("remove", "connect"):
                        raise UserError("board_changed", 409)
                    return device
        raise UserError("board_changed", 409)

    async def preview(self, printer, body):
        device = await self.device(printer, body)
        return boardedit.plan(printer, device)[0]

    async def edit(self, printer, body):
        jobs = printer.jobs
        device = await self.device(printer, body)
        if body.get("action") == "connect":
            if not re.match(r"mcu \S", device["section"], re.I):
                raise UserError("board_protected", 409)     # a probe has its own firmware
            board = choose((await self.refresh())["items"], body.get("key"))
            if board["state"] != "klipper" or board["used_by"] or not (board["path"] or board.get("uuid")):
                raise UserError("board_mode", 409)
            options = [("serial", board["path"])]
            if board.get("uuid"):
                options = [("canbus_uuid", board["uuid"])]
                if board["interface"] != "can0":
                    options.append(("canbus_interface", board["interface"]))
            body = dict(body, options=options, revision=boardedit.plan(printer, device)[0]["revision"])
        edits = boardedit.changes(printer, device, body)
        affected = boardedit.targets(printer, edits)
        for target in affected:
            if target.moonraker.busy:
                raise UserError("printer_busy", 409, name=target.name)
        job = Job("board_config", device["name"])
        job.recovery = True
        if body["action"] == "connect":
            job.connects = device["name"]

        async def apply(backup, local, shared, undo, targets):
            await jobs._check_idle(affected)
            if (await self.device(printer, body) != device
                    or boardedit.plan(printer, device)[0]["revision"] != body["revision"]
                    or boardedit.targets(printer, edits) != affected):
                raise UserError("board_changed", 409)
            if job.cancelled:
                raise JobFailed("Cancelled.")
            boardedit.apply(printer, job, backup, edits)

        return await jobs.start(job, affected, lambda: jobs._change(job, affected, apply))

    async def config(self, printer, body, remove=False):
        name = valid_name(body.get("name"))
        addon = "board-" + name
        configs, jobs = printer.configs, printer.jobs
        if remove:
            data = await self.refresh(force=True)
            device = next((m for m in data["managed"]
                           if m["printer"] == printer.id and m["name"] == name), None)
            if not device:
                raise UserError("board_gone", 409)
            request = dict(device, action="remove", refs=body.get("refs", []))
            if request["refs"] and not body.get("revision"):
                raise UserError("board_changed", 409)
            request["revision"] = body.get("revision") or (await self.preview(printer, request))["revision"]
            return await self.edit(printer, request)

        job = Job("board_config", name)

        async def check():
            data = await self.refresh()
            b = choose(data["items"], body.get("key"))
            on_can = b.get("bus") == "can"
            if b["state"] != "klipper" or not (b["path"] or on_can):
                raise UserError("board_mode", 409)
            profile = await self.profile(printer, body["type"]) if "type" in body else {}
            if b["chip"] and (profile.get("mcu", b["chip"]) != b["chip"]
                              or profile.get("chips") and b["chip"].upper() not in profile["chips"]):
                raise UserError("board_type")
            options = profile.get("config", {})
            wanted = body.get("sections", [])
            if not isinstance(wanted, list) or not all(
                    isinstance(s, str) and s in options for s in wanted):
                raise UserError("bad_request")
            interface = "" if b.get("interface") == "can0" else "\ncanbus_interface: %s" % b.get("interface")
            parts = [CAN_BASE.format(name=name, uuid=b["uuid"], interface=interface) if on_can
                     else BASE.format(name=name, path=b["path"])]
            for key, text in options.items():
                if key in wanted:
                    parts.append(text.format(name=name))
                    parts.append(HINT.format(chip=key))
            text = "\n\n".join(parts)
            active = await asyncio.to_thread(configs.active, "printer.cfg")
            if (b["used_by"] or os.path.lexists(configs.managed_path(addon, ".cfg"))
                    or set(s.lower() for s in sections(text)) & set(s.lower() for s in active)):
                raise UserError("board_taken", 409)
            return text

        preview = await check()

        async def apply(backup, local, shared, undo, targets):
            if await check() != preview:
                raise JobFailed("The board changed. Check its serial path.")
            if job.cancelled:
                raise JobFailed("Cancelled.")
            jobs._step(job, "Add [mcu %s]" % name)
            job.say("wrote %s" % configs.put_klipper(addon, preview))

        return await jobs._start(job, set(), {"klipper"}, apply)

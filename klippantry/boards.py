"""USB devices on this computer, shared by all its printers."""
import asyncio
import logging
import os
import re
import shutil
import tempfile
import time
from pathlib import Path

from . import boardedit, boardfiles
from .boardconfig import AVR, choices, settings
from .configs import MARK, sections
from .jobs import Job, JobFailed
from .util import UserError, expand, read_json, write_json, write_text

log = logging.getLogger("klippantry.boards")
USB = {"1d50:614e": "klipper", "1d50:6177": "katapult",
       "0483:df11": "dfu", "2e8a:0003": "rp2040", "2e8a:000f": "rp2350",
       "1d50:606f": "can"}
BOOT = ("dfu", "katapult", "rp2040", "rp2350")
NAME = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,30}")
SERIAL = re.compile(r"usb-(Klipper|katapult|CanBoot)_([A-Za-z0-9_.-]+)-if00", re.I)
WAIT = 20
BASE = "[mcu {name}]\nserial: {path}"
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
                token = b["serial"] or b["product"].replace(" ", "_")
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
                    or any((p / "net").exists() for p in children.values())):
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
                for i in range(start, end):
                    line = lines[i].removeprefix(marker).split("#")[0].split(";")[0].strip()
                    serial = re.fullmatch(r"serial\s*[:=]\s*(\S+)", line, re.I)
                    if serial and section and main == "printer.cfg" and not section.startswith("include "):
                        name = mcu[1] if mcu else section
                        managed = bool(mcu and NAME.fullmatch(name)
                                       and path == printer.configs.managed_path("board-" + name, ".cfg")
                                       and not path.is_symlink() and lines[0].startswith(marker + MARK))
                        yield dict(file=str(path), line=i + 1, section=section, name=name,
                                   path=serial[1], managed=managed, marker=marker,
                                   protected=section.lower() in boardedit.PROTECTED)
                    elif not marker:
                        for link in re.findall(r"/dev/serial/by-id/usb-[\w.+-]+", line):
                            yield dict(path=link)
            for block in boardedit.commented(lines) if main == "printer.cfg" else ():
                mcu = re.fullmatch(r"mcu (.+)", block["section"], re.I)
                serial = block["options"].get("serial")
                if mcu and serial and " " not in serial:
                    row = next(i for i in block["rows"]
                               if re.match(r"serial\b", lines[i][len(block["prefix"]):], re.I))
                    yield dict(file=str(path), line=row + 1, section=block["section"], name=mcu[1],
                               path=serial, managed=False, marker=boardedit.COMMENTED, protected=False)
            for line in lines:
                if line.startswith("#*# "):
                    active[main].update(sections(line[4:]))


def aliases(root, path):
    # A simulator may use either /dev/... or the absolute path in its tree.
    local = root / path[1:] if path.startswith("/dev/") else Path(path)
    return {path, str(local), os.path.realpath(local)}


def flashtool():
    for folder in ("~/katapult", "~/CanBoot"):
        for name in ("flashtool.py", "flash_can.py"):
            path = expand(folder) / "scripts" / name
            if path.is_file():
                return path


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
        self.tree = None
        self.stamps = {}
        self.includes = {}

    def scan(self, force=False):
        tree = inventory(self.root)
        changed = force or tree != self.tree
        if (not changed and all(mtime(p) == t for p, t in self.stamps.items())
                and all(sorted(base.glob(pattern)) == files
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
                    b["flashtool"] = bool(flashtool())

        offered = {addon for b in items for addon in b.get("device", {}).get("addons", [])}
        installed = set()
        for p in self.server.printers.values():
            active = {"printer.cfg": set(), "moonraker.conf": set()}
            for entry in configured(p, stamps, includes, active):
                serial = entry["path"]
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
                                  choice=choice and choice["id"]))
            busy = any(p.moonraker.busy or not p.moonraker.connected
                       or p.moonraker.klippy_state == "disconnected"
                       or p.moonraker.klippy_state == "ready" and not p.moonraker.print_state
                       for p in self.server.printers.values())
            gone, off, used, back = self.connections()
            data = dict(items=items, managed=managed, busy=busy, missing=gone, off=off, used=used, back=back,
                        running=bool(self.server.jobs.running),
                        printing=[p.id for p in self.server.printers.values() if p.moonraker.busy],
                        ignored=[dict(key=k, **v) for k, v in self.ignored.items()])
            if data != self.last:
                self.last = data
                for p in self.server.printers.values():
                    p.broadcast("boards", data)
            return data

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
        if b and (b["chip"] and b["chip"] != mcu or state == "dfu" and not mcu.startswith("stm32")):
            raise UserError("board_type")
        if action != "download":
            if not b or b["used_by"] or profile["uart"]:
                raise UserError("board_mode", 409)
            if action == "update":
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
        packages = missing(state if action == "flash" else action, mcu)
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
        if state in profile:
            profile = dict(profile, bootloader=profile[state])
        build = settings(mcu, profile, body.get("settings", {}))
        profile = dict(profile, **build, mcu=mcu)
        if action == "update":
            chips = await asyncio.to_thread(choices, printer.host.klipper)
            profile["update"] = chips[mcu]["update"]
        self.check_target(items, board, profile, action)
        job = Job("build" if action == "download" else "firmware", profile["name"])
        return await printer.jobs.start(job, self.server.printers.values(),
                                        lambda: self.build(printer, job, board, profile, action))

    def discard(self):
        if self.expiry:
            self.expiry.cancel()
        self.download = self.expiry = None

    async def build(self, printer, job, board, profile, action):
        self.discard()
        jobs = printer.jobs
        lines = profile["kconfig"]
        with tempfile.TemporaryDirectory(dir=self.server.data.resolve(), prefix="firmware-") as tmp:
            # Klipper expands these unquoted in its make recipes.
            if not re.fullmatch(r"[/A-Za-z0-9_.-]+", tmp):
                raise JobFailed("The build path must be safe for make.")
            config = Path(tmp) / ".config"
            out = Path(tmp) / "out"
            make = ["make", "-j1", "KCONFIG_CONFIG=" + str(config), "OUT=%s/" % out]

            async def run(argv):
                if await jobs._exec(job, argv, cwd=str(printer.host.klipper)):
                    raise JobFailed("%s failed." % argv[0])

            jobs._step(job, "Build Klipper for %s" % profile["name"])
            write_text(config, "\n".join(lines) + "\n")
            await run(make + ["olddefconfig"])
            saved = config.read_text().splitlines()
            for line in lines:
                if line not in saved:
                    raise JobFailed("Klipper did not accept %s. Check the Klipper version." % line)
            addresses = [int(line.split("=")[1], 0) for line in saved
                         if line.startswith("CONFIG_FLASH_APPLICATION_ADDRESS=")]
            if addresses and addresses != [profile["address"]]:
                raise JobFailed("Unexpected Klipper flash address. Check the bootloader.")
            await run(make)
            if config.read_text().splitlines() != saved:
                raise JobFailed("The Klipper configuration changed during the build.")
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
            try:
                before = (await self.refresh(force=True))["items"]
                now = choose(before, board["key"])
                self.check_target(before, now, profile, action)
            except UserError as exc:
                raise JobFailed("Check the board and leave only one in flash mode (%s)." % exc) from None
            if any(now[k] != board[k] for k in ("state", "usb", "port", "path")):
                raise JobFailed("The selected board changed during the build.")
            jobs._step(job, "Flash %s" % profile["name"])
            await run(self.flash(board, make, out, profile["address"]))
            jobs._step(job, "Wait for Klipper USB")
            await self.wait(job, board, profile, before)

    def flash(self, board, make, out, address):
        state = board["state"]
        binary = str(out / "klipper.bin")
        # A simulated USB tree must never send a command to the host's USB bus.
        simulated = self.root != Path("/")
        if state == "katapult":
            tool = flashtool()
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
            return cmd + ["-d", ",0483:df11", "-R", "-a", "0", "-s", "0x%x:leave" % address,
                          "-D", binary]
        if state == "katapult":
            return ["python3", str(tool), "-d", board["path"], "-f", binary]
        if simulated:
            make = [str(tool)] + make[1:]
        device = board["path"] if state == "klipper" else board["usb"]
        if not re.fullmatch(r"[/A-Za-z0-9_.:-]+", device):
            raise JobFailed("Invalid USB device path.")
        return make + ["flash", "FLASH_DEVICE=" + device]

    async def wait(self, job, board, profile, before):
        paths = {b["path"] for b in before if b["state"] == "klipper"}
        updating = board["state"] == "klipper"
        if updating:
            paths.discard(board["path"])
        end = time.monotonic() + WAIT
        while time.monotonic() < end:
            if job.cancelled:
                raise JobFailed("Cancelled.")
            items = await asyncio.to_thread(devices, self.root)
            new = [b for b in items if b["state"] == "klipper" and b["path"]
                   and b["path"] not in paths and b["chip"] == profile["mcu"]
                   and (not updating or board["port"] or b["path"] == board["path"])
                   and (not board["port"] or not b["port"] or b["port"] == board["port"])]
            gone = not any(b["state"] == board["state"] and b["key"] == board["key"] for b in items)
            if len(new) == 1 and (updating or gone):
                job.result = new[0]["path"]
                job.say(job.result)
                await self.refresh()
                return
            await asyncio.sleep(.5)
        raise JobFailed("No new Klipper serial device. Press reset and check the boot jumper.")

    async def device(self, printer, body):
        data = await self.refresh(force=True)
        for group in ("missing", "off", "used", "managed"):
            for device in data[group]:
                if (device["printer"] == printer.id and all(device[k] == body.get(k)
                        for k in ("file", "line", "path", "section"))):
                    if device["protected"]:
                        raise UserError("board_protected", 409)
                    if group == "managed" and body.get("action") != "remove":
                        raise UserError("board_changed", 409)
                    return device
        raise UserError("board_changed", 409)

    async def preview(self, printer, body):
        device = await self.device(printer, body)
        return boardedit.plan(printer, device)[0]

    async def edit(self, printer, body):
        jobs = printer.jobs
        device = await self.device(printer, body)
        edits = boardedit.changes(printer, device, body)
        affected = boardedit.targets(printer, edits)
        for target in affected:
            if target.moonraker.busy:
                raise UserError("printer_busy", 409, name=target.name)
        job = Job("board_config", device["name"])
        job.recovery = True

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
            if b["state"] != "klipper" or not b["path"]:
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
            parts = [BASE.format(name=name, path=b["path"])]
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

"""CAN interfaces of this computer and the boards that answer on them."""
import asyncio
import json
import re
import subprocess
from pathlib import Path

from .util import UserError, expand

NODE = re.compile(r"canbus_uuid=([0-9a-f]{12}), Application: (\w+)")
IFACE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_-]{0,14}")
ADAPTER = "1d50:606f"
APPS = {"Klipper": "klipper", "CanBoot": "katapult", "Katapult": "katapult"}


def simulated(root, name):
    """A simulated bus must never reach the tools of the real one."""
    return None if root == Path("/") else str(root / "bin" / name)


def uuid(value):
    """One spelling for all that Klipper takes for the same number."""
    try:
        number = int(value, 16)
    except ValueError:
        return value.lower()
    return "%012x" % number if 0 <= number < 1 << 48 else value.lower()


def bridge_uuid(serial):
    """The CAN address of a Klipper bridge, from its USB serial number (as in Katapult's flashtool)."""
    try:
        data = bytes.fromhex(serial)
    except ValueError:
        return None
    mask, factor = (1 << 64) - 1, 0x880355F21E6D1965

    def mix(h):
        h = (h ^ h >> 23) * 0x2127599BF4325C37 & mask
        return h ^ h >> 47
    result = 0xA16231A7 ^ len(data) * factor & mask
    for i in range(0, len(data), 8):
        result = (result ^ mix(int.from_bytes(data[i:i + 8], "little"))) * factor & mask
    return mix(result).to_bytes(8, "little")[:6].hex()


def read(path):
    try:
        return path.read_text().strip()
    except (OSError, UnicodeDecodeError):
        return ""


def interfaces(root):
    """Name, up, and the USB port of the adapter. Cheap enough for every scan."""
    found = []
    for folder in sorted((root / "sys/class/net").glob("*")):
        if read(folder / "type") == "280" and IFACE.fullmatch(folder.name):
            device = folder / "device"
            port = device.resolve().name.split(":")[0] if device.exists() else ""
            try:
                up = bool(int(read(folder / "flags") or "0", 16) & 1)
            except ValueError:
                up = False
            usb = root / "sys/bus/usb/devices" / port
            bridge = None
            if (port and read(usb / "idVendor") + ":" + read(usb / "idProduct") == ADAPTER
                    and read(usb / "manufacturer").lower() == "klipper"):
                bridge = bridge_uuid(read(usb / "serial")) or "?"
            found.append(dict(name=folder.name, up=up, port=port, queue=read(folder / "tx_queue_len"),
                              bridge=bridge))
    return found


def details(root):
    """Speed and controller state (ERROR-ACTIVE is the healthy one) of each interface."""
    try:
        out = subprocess.run([simulated(root, "ip") or "ip", "-details", "-json", "link", "show", "type", "can"],
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=5).stdout
        found = {}
        for link in json.loads(out or "[]"):
            if link.get("ifname"):
                data = link.get("linkinfo", {}).get("info_data", {})
                found[link["ifname"]] = dict(speed=data.get("bittiming", {}).get("bitrate"),
                                             state=str(data.get("state") or ""))
        return found
    except (OSError, ValueError, AttributeError, subprocess.SubprocessError):
        return {}


async def query(root, klipper, interface):
    """Ask who has no address yet. Boards a running Klipper uses do not answer."""
    tool = simulated(root, "canbus_query")
    argv = [tool, interface] if tool else [str(expand("~/klippy-env/bin/python")),
                                           str(klipper / "scripts/canbus_query.py"), interface]
    try:
        run = await asyncio.create_subprocess_exec(
            *argv, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT)
    except OSError as exc:
        raise UserError("can_query", 409, detail=str(exc)) from None
    try:
        out, _ = await asyncio.wait_for(run.communicate(), 12)
    except asyncio.TimeoutError:
        run.kill()
        await run.wait()
        raise UserError("can_query", 409, detail="No answer within 12 s.") from None
    text = out.decode(errors="replace").strip()
    if run.returncode or "uuids found" not in text:
        raise UserError("can_query", 409, detail=(text.splitlines() or ["?"])[-1][:200])
    return {m[1]: APPS.get(m[2], "unknown") for m in NODE.finditer(text)}

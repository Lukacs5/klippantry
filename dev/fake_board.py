#!/usr/bin/env python3
"""Simulation only. Set KLIPPANTRY_DEVICE_ROOT to an empty folder for both
the server and this script, then run e.g. python dev/fake_board.py dfu
or python dev/fake_board.py --device can --node 0e0d81e4210c:katapult:stm32g0b1xx:8.
--device bridge is a mainboard whose Klipper is the CAN adapter for the others.
"""
import argparse
import json
import os
import re
import sys
import time
from pathlib import Path


# Example descriptors only. The by-id names and interfaces drive recognition.
DEVICES = {
    "beacon": ("04d8:0001", "Beacon", "Beacon RevH", ""),
    "cartographer": ("1d50:614e", "Cartographer", "614e", ""),
    "camera": ("046d:0825", "Logitech", "Webcam C270", "0e"),
    "nfc": ("072f:2200", "ACS", "ACR122U", "0b"),
    "can": ("1d50:606f", "OpenMoko", "CAN adapter", ""),
    "bridge": ("1d50:606f", "Klipper", "", ""),       # product: its chip
    "ch340": ("1a86:7523", "1a86", "USB Serial", ""),
    "ace": ("28e9:018a", "ANYCUBIC", "ACE", ""),
}
TOOLS = ("ip", "canbus_query", "flashtool")
ADAPTERS = ("can", "bridge")
STATE = ".fake-can.json"


def can_node(value):
    match = re.fullmatch(r"([0-9a-f]{12}):(klipper|katapult):([a-z0-9_]+):([0-9]+)",
                         value.lower())
    if not match:
        raise argparse.ArgumentTypeError("Expected UUID:APP:CHIP:OFFSET (KiB).")
    uuid, app, chip, offset = match.groups()
    return uuid, dict(app=app, chip=chip, offset=int(offset))


def add_can(root, interface, args):
    net = root / "sys/class/net/can0"
    for path in [net, root / STATE] + [root / "bin" / name for name in TOOLS]:
        if path.exists() or path.is_symlink():
            sys.exit("Refusing to overwrite %s" % path)
    net.mkdir(parents=True)
    interface.mkdir(exist_ok=True)
    (net / "device").symlink_to(interface)
    (net / "type").write_text("280")
    (net / "flags").write_text("0x40081" if args.can == "up" else "0x40080")
    (net / "tx_queue_len").write_text("128")
    state = dict(up=args.can == "up", speed=args.speed, nodes=dict(args.node))
    (root / STATE).write_text(json.dumps(state))
    (root / "bin").mkdir(exist_ok=True)
    for name in TOOLS:
        (root / "bin" / name).symlink_to(Path(__file__).resolve())


def remove_can(root):
    for name in TOOLS:
        tool = root / "bin" / name
        if tool.is_symlink() and tool.resolve() == Path(__file__).resolve():
            tool.unlink()
    (root / STATE).unlink(missing_ok=True)
    net = root / "sys/class/net/can0"
    if net.is_dir() and not net.is_symlink():
        for name in ("type", "flags", "tx_queue_len", "device"):
            (net / name).unlink(missing_ok=True)
        if not any(net.iterdir()):
            net.rmdir()


def flash(path, state, args):
    nodes = state["nodes"]
    node = nodes.get(args.u)
    if not node:
        sys.exit("Unknown CAN UUID")
    if args.s:
        if node["app"] != "katapult":
            sys.exit("Node is not running Katapult")
        base = 0x10000000 if node["chip"].startswith("rp") else 0x8000000
        print("Application Start: %#x" % (base + node["offset"] * 1024))
        print("MCU type:", node["chip"])
        print("Status Request Complete")
        return

    if node["offset"]:
        node["app"] = "katapult"
    else:
        del nodes[args.u]  # ROM bootloader
    if args.f:
        node["app"] = "klipper"
        nodes[args.u] = node
    path.write_text(json.dumps(state))
    if args.f:
        print("Programming Complete")


def can_tool(tool):
    path = tool.parent.parent / STATE
    state = json.loads(path.read_text())
    if tool.name == "ip":
        flags = ["NOARP", "ECHO"]
        if state["up"]:
            flags.extend(["UP", "LOWER_UP"])
        info = dict(info_kind="can", info_data=dict(bittiming=dict(bitrate=state["speed"])))
        print(json.dumps([dict(ifname="can0", flags=flags, linkinfo=info,
                               operstate="UP" if state["up"] else "DOWN")]))
        return

    parser = argparse.ArgumentParser()
    query = tool.name == "canbus_query"
    if query:
        parser.add_argument("iface")
    else:
        parser.add_argument("-i", dest="iface", default="can0")
        parser.add_argument("-u", type=str.lower)
        action = parser.add_mutually_exclusive_group()
        action.add_argument("-q", action="store_true")
        action.add_argument("-r", action="store_true")
        action.add_argument("-s", action="store_true")
        parser.add_argument("-f", metavar="FILE")       # with -s only compared, as in the real tool
    args = parser.parse_args()
    if not query and not (args.q or args.r or args.s or args.f):
        parser.error("Nothing to do.")
    if args.iface != "can0" or not state["up"]:
        sys.exit("CAN interface unavailable")
    if not query and not args.q:
        return flash(path, state, args)
    prefix = "Found canbus_uuid=" if query else "Detected UUID: "
    for uuid, node in state["nodes"].items():
        app = "Klipper" if node["app"] == "klipper" else "CanBoot"
        print("%s%s, Application: %s" % (prefix, uuid, app))
    if query:
        print("Total %d uuids found" % len(state["nodes"]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--device", choices=DEVICES)
    parser.add_argument("stage", nargs="?", choices=("none", "dfu", "katapult", "klipper"))
    parser.add_argument("--root", default=os.environ.get("KLIPPANTRY_DEVICE_ROOT"))
    parser.add_argument("--serial", default="A001")
    parser.add_argument("--chip", default="stm32g0b1xx")
    parser.add_argument("--tty", default="/dev/null")
    parser.add_argument("--can", choices=("up", "down"), default="up")
    parser.add_argument("--speed", type=int, default=1000000)
    parser.add_argument("--node", type=can_node, action="append", default=[],
                        metavar="UUID:APP:CHIP:OFFSET")
    args = parser.parse_args()
    if bool(args.stage) == bool(args.device):
        parser.error("Choose a stage or --device.")
    if args.speed <= 0 or len(dict(args.node)) != len(args.node):
        parser.error("Use a positive bitrate and distinct CAN UUIDs.")
    if not args.root or Path(args.root).resolve() == Path("/"):
        parser.error("Set KLIPPANTRY_DEVICE_ROOT to a simulation folder.")
    if not all(re.fullmatch("[a-zA-Z0-9]+", s) for s in (args.chip, args.serial)):
        parser.error("Use letters and digits for chip and serial.")
    if args.device == "bridge":
        # The mainboard itself is on the bus too, under an address made from its serial number.
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from klippantry.canbus import bridge_uuid
        own = bridge_uuid(args.serial)
        if not own:
            parser.error("The serial number of a bridge has an even number of hex digits.")
        args.node.insert(0, (own, dict(app="klipper", chip=args.chip, offset=0)))
    root = Path(args.root).resolve()
    usb = root / "sys/bus/usb/devices/simulation"
    links = root / "dev/serial/by-id"
    marker = root / ".fake-board"
    if root.exists() and any(root.iterdir()) and not marker.is_file():
        parser.error("Start with an empty folder.")
    usb.mkdir(parents=True, exist_ok=True)
    links.mkdir(parents=True, exist_ok=True)
    if marker.is_file():
        name = marker.read_text()
        if name in ADAPTERS:
            remove_can(root)
        if name.startswith("usb-") and "/" not in name and (links / name).is_symlink():
            (links / name).unlink()
    marker.write_text("")
    (usb / "idVendor").unlink(missing_ok=True)
    print("USB simulation", root, args.device or args.stage)
    interface = usb.with_name("simulation:1.0") / "bInterfaceClass"
    interface.unlink(missing_ok=True)
    if args.stage == "none":
        return
    if args.device:
        ident, maker, product, code = DEVICES[args.device]
        product = product or args.chip
    else:
        ident = dict(dfu="0483:df11", katapult="1d50:6177", klipper="1d50:614e")[args.stage]
        maker = dict(dfu="STM", katapult="katapult", klipper="Klipper")[args.stage]
        product, code = ("DFU" if args.stage == "dfu" else args.chip), ""
    if code:
        interface.parent.mkdir(exist_ok=True)
        interface.write_text(code)
    elif args.device in ADAPTERS:
        add_can(root, interface.parent, args)
        marker.write_text(args.device)
    elif args.stage != "dfu":
        name = "usb-%s_%s_%s-if00" % (maker, product.replace(" ", "_"), args.serial)
        (links / name).symlink_to(Path(args.tty).absolute())
        marker.write_text(name)
    vendor, pid = ident.split(":")
    (usb / "manufacturer").write_text(maker)
    (usb / "product").write_text(product)
    (usb / "serial").write_text(("D" if args.stage == "dfu" else "") + args.serial)
    (usb / "devnum").write_text(str(time.time_ns()))
    (usb / "idProduct").write_text(pid)
    (usb / "idVendor").write_text(vendor)


if __name__ == "__main__":
    # The simulated commands are links to this script.
    tool = Path(sys.argv[0])
    if tool.name in TOOLS:
        can_tool(tool)
    else:
        main()

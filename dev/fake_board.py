"""Simulation only. Set KLIPPANTRY_DEVICE_ROOT to an empty folder for both
the server and this script, then run e.g. python dev/fake_board.py dfu
or python dev/fake_board.py --device beacon.
"""
import argparse
import os
import re
import time
from pathlib import Path


# Example descriptors only. The by-id names and interfaces drive recognition.
DEVICES = {
    "beacon": ("04d8:0001", "Beacon", "Beacon RevH", ""),
    "cartographer": ("1d50:614e", "Cartographer", "614e", ""),
    "camera": ("046d:0825", "Logitech", "Webcam C270", "0e"),
    "nfc": ("072f:2200", "ACS", "ACR122U", "0b"),
    "can": ("1d50:606f", "OpenMoko", "CAN adapter", ""),
    "ch340": ("1a86:7523", "1a86", "USB Serial", ""),
    "ace": ("28e9:018a", "ANYCUBIC", "ACE", ""),
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--device", choices=DEVICES)
    parser.add_argument("stage", nargs="?", choices=("none", "dfu", "katapult", "klipper"))
    parser.add_argument("--root", default=os.environ.get("KLIPPANTRY_DEVICE_ROOT"))
    parser.add_argument("--serial", default="A001")
    parser.add_argument("--chip", default="stm32g0b1xx")
    parser.add_argument("--tty", default="/dev/null")
    args = parser.parse_args()
    if bool(args.stage) == bool(args.device):
        parser.error("Choose a stage or --device.")
    if not args.root or Path(args.root).resolve() == Path("/"):
        parser.error("Set KLIPPANTRY_DEVICE_ROOT to a simulation folder.")
    if not all(re.fullmatch("[a-zA-Z0-9]+", s) for s in (args.chip, args.serial)):
        parser.error("Use letters and digits for chip and serial.")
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
    else:
        ident = dict(dfu="0483:df11", katapult="1d50:6177", klipper="1d50:614e")[args.stage]
        maker = dict(dfu="STM", katapult="katapult", klipper="Klipper")[args.stage]
        product, code = ("DFU" if args.stage == "dfu" else args.chip), ""
    if code:
        interface.parent.mkdir(exist_ok=True)
        interface.write_text(code)
    elif args.stage != "dfu" and args.device != "can":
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
    main()

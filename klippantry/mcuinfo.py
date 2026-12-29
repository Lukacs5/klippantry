"""Ask a running Klipper board for its version and where its firmware starts.

Runs on its own with Klipper's Python: mcuinfo.py <klipper folder> <serial device>.
It reads the way Klipper does when it connects and changes nothing on the board.
"""
import json
import sys

VTOR = 0xE000ED08       # Cortex-M: the address of the vector table, so of the firmware


def main(klipper, device):
    sys.path.insert(0, klipper + "/klippy")
    import reactor
    import serialhdl
    loop = reactor.Reactor()
    found = {}

    def ask(eventtime):
        serial = serialhdl.SerialReader(loop)
        try:
            serial.connect_uart(device, 250000)
            parser = serial.get_msgparser()
            found["version"] = parser.get_version_info()[0]
            found["mcu"] = str(parser.get_constants().get("MCU", ""))
            if found["mcu"].startswith(("stm32", "rp2")):
                found["vectors"] = serial.send_with_response(
                    "debug_read order=2 addr=%d" % VTOR, "debug_result")["val"] & 0xffffffff
        finally:
            serial.disconnect()
            loop.end()

    loop.register_callback(ask)
    loop.run()
    print(json.dumps(found))


if __name__ == "__main__":
    main(*sys.argv[1:3])

"""Average idle scan CPU time. Run from the project root with python -m tests.usb_scan."""
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

from klippantry.boards import Boards
from klippantry.configs import Configs


def main():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        printer = SimpleNamespace(configs=Configs(root, root / "backup"),
                                  catalog=SimpleNamespace(items={}))
        (root / "printer.cfg").write_text("[include mcu.cfg]\n")
        (root / "mcu.cfg").write_text("[mcu]\nserial: /dev/ttyAMA0\n")
        boards = Boards(SimpleNamespace(data=root, printers={"a": printer}), [])
        boards.root = root
        for i in range(20):
            folder = root / "sys/bus/usb/devices" / ("1-%d" % (i + 1))
            folder.mkdir(parents=True)
            (folder / "devnum").write_text(str(i + 2))
            (folder / "idVendor").write_text("046d")
            (folder / "idProduct").write_text("0825")
            child = folder.with_name(folder.name + ":1.0")
            child.mkdir()
            (child / "bInterfaceClass").write_text("0e")
        assert len(boards.scan()[0]) == 20
        count = 1000
        start = time.process_time()
        for _ in range(count):
            boards.scan()
        print("20 USB devices, %d idle scans: %.3f ms CPU/scan" %
              (count, (time.process_time() - start) * 1000 / count))


if __name__ == "__main__":
    main()

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


SOURCE = Path(__file__).resolve().parents[1]


class CanSetup(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name).resolve()
        self.root = home / "test root"
        self.root.mkdir()
        self.interfaces = self.root / "etc/network/interfaces"
        self.ifcfg = self.root / "etc/network/interfaces.d/can0"
        self.network = self.root / "etc/systemd/network"
        self.unit = self.network / "25-can.network"
        self.rule = self.root / "etc/udev/rules.d/10-can.rules"
        self.net = self.root / "sys/class/net"
        self.log = home / "log"
        self.bin = home / "bin"
        self.bin.mkdir()
        # Keep host ip and ifup out of the missing-command tests.
        for name in ("head", "grep", "mkdir", "mktemp", "cat", "chmod", "mv", "rm"):
            (self.bin / name).symlink_to(shutil.which(name))
        self.stub("id", 'echo "${USER_ID:-0}"')
        self.stub("systemctl", """
if [ "$1" = is-enabled ]; then
    echo "$STATE"
    [ "$STATE" = enabled ]
fi
""")
        self.stub("ip", 'if [ "$1" = -details ]; then echo "$5: UP"; fi')
        for name in ("networkctl", "udevadm", "ifup", "ifdown"):
            self.stub(name, "exit 0")

    def stub(self, name, body):
        path = self.bin / name
        path.write_text('#!/bin/sh\necho "${0##*/} $*" >> "$LOG"\n' + body + "\n")
        path.chmod(0o755)

    def put(self, path, text):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def setup_can(self, *args, status=0, state="enabled", user="0"):
        self.log.write_text("")
        env = dict(PATH=str(self.bin), KLIPPANTRY_ROOT=str(self.root),
                   USER_ID=user, LOG=str(self.log), STATE=state)
        result = subprocess.run([SOURCE / "can-setup.sh", *args], env=env,
                                text=True, capture_output=True, timeout=10)
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode, status, output)
        self.calls = self.log.read_text().splitlines()
        return output

    def link(self, name, kind="280"):
        self.put(self.net / name / "type", kind + "\n")

    def snapshot(self):
        files = {}
        for path in self.root.rglob("*"):
            stat = path.lstat()
            files[path] = (stat.st_ino, stat.st_mode, stat.st_mtime_ns,
                           path.read_bytes() if path.is_file() else None)
        return files

    def refused(self, message, *args, status=3, **kwargs):
        before = self.snapshot()
        output = self.setup_can(*args, status=status, **kwargs)
        self.assertIn(str(message), output)
        self.assertEqual(len(output.splitlines()), 1)
        self.assertEqual(self.snapshot(), before)
        for call in self.calls:
            self.assertIn(call, ("id -u", "systemctl is-enabled systemd-networkd.service"))

    def check_file(self, path, output):
        self.assertIn(str(path), output)
        self.assertIn("Klippantry", path.read_text().splitlines()[0])
        self.assertEqual(path.stat().st_mode & 0o777, 0o644)

    def test_requirements(self):
        self.refused("root", user="1000", status=1)
        for args in [("",), ("125000",), ("+500000",), ("1000000", "250000")]:
            self.refused("Usage", *args, status=1)
        (self.bin / "ip").unlink()
        self.refused("ip", status=1)

    def test_existing_can(self):
        for path, line in [
            (self.interfaces, "  iface can12 can static"),
            (self.ifcfg.with_name("custom"), "\tiface can0 inet manual"),
            (self.network / "custom.network", " Name = can*"),
            (self.unit, "Name=can0"),
            (self.network / "other.network", " Kind = can"),
        ]:
            with self.subTest(path=path):
                self.put(path, "# local\n# Klippantry\n" + line + "\n")
                self.refused(path)
                path.unlink()

    def test_protect_destinations(self):
        for path in (self.unit, self.rule, self.ifcfg):
            if path == self.ifcfg:
                self.put(self.interfaces, "source /etc/network/interfaces.d/*\n")
            for text in ("# unrelated\n", "# My Klippantry notes\n"):
                self.put(path, text)
                self.refused(path)
            path.unlink()

    def test_ifupdown(self):
        self.put(self.interfaces, "# iface can4\nsource /etc/network/interfaces.d/*\n")
        (self.net / "wlan0").mkdir(parents=True)
        output = self.setup_can()
        self.check_file(self.ifcfg, output)
        self.assertIn("automatically", output)
        self.assertEqual(self.calls, ["id -u"])
        self.assertEqual(self.ifcfg.read_text().splitlines()[1:], [
            "allow-hotplug can0", "iface can0 can static", "    bitrate 1000000",
            "    up ip link set $IFACE txqueuelen 128", "",
            "allow-hotplug can1", "iface can1 can static", "    bitrate 1000000",
            "    up ip link set $IFACE txqueuelen 128"])
        self.link("can0")
        self.put(self.interfaces, "  source-directory interfaces.d\n")
        output = self.setup_can("250000")
        self.assertIn("bitrate 250000", self.ifcfg.read_text())
        self.assertIn("can0: UP", output)
        self.assertEqual(self.calls, ["id -u", "ifdown --force can0", "ifup can0",
                                      "ip -details link show dev can0"])
        self.assertFalse(self.unit.exists())
        self.stub("ifdown", "exit 1")
        self.setup_can()
        self.assertIn("ip link set can0 down", self.calls)

    def test_networkd_guard(self):
        for state in ("masked", "masked-runtime"):
            self.refused("masked", state=state)
        self.refused("networkd", state="not-found", status=1)
        other = self.network / "10-lan.network"
        self.put(other, "[Match]\nName=eth*\n")
        self.refused(other, state="disabled")
        self.refused(other, state="enabled-runtime")
        for folder in ("run", "usr/lib"):
            hidden = self.root / folder / "systemd/network/80-lan.network"
            other.rename(self.root / "aside")
            self.put(hidden, "[Match]\nName=eth*\n")
            self.refused(hidden, state="disabled")
            hidden.unlink()
            (self.root / "aside").rename(other)
        self.put(self.root / "usr/lib/systemd/network/80-container-host0.network", "[Match]\nKind=veth\n")
        self.setup_can()
        self.assertEqual(other.read_text(), "[Match]\nName=eth*\n")
        self.assertNotIn("enable --now", self.log.read_text())
        self.assertNotIn("wait-online", self.log.read_text())

    def test_conflict_after_setup(self):
        self.setup_can()
        other = self.network / "50-can.network"
        self.put(other, "[Match]\nName=eth0 can1\n")
        self.refused(other, "250000")
        self.assertIn("BitRate=1000000", self.unit.read_text())

    def test_networkd_enable_and_rerun(self):
        self.put(self.interfaces, "# source /etc/network/interfaces.d/*\n")
        self.put(self.network / "ignored.link", "Name=can0\n")
        output = self.setup_can(state="disabled")
        self.check_file(self.unit, output)
        self.check_file(self.rule, output)
        self.assertIn("No CAN", output)
        self.assertIn("delete", output)
        self.assertEqual(self.unit.read_text().splitlines()[1:], [
            "[Match]", "Name=can*", "Type=can", "", "[CAN]", "BitRate=1000000",
            "RestartSec=0.1s", "", "[Link]", "RequiredForOnline=no"])
        self.assertEqual(self.rule.read_text().splitlines()[1:],
                         ['SUBSYSTEM=="net", ACTION=="change|add", KERNEL=="can*", ATTR{type}=="280", '
                          'ATTR{tx_queue_len}="128"'])
        self.assertEqual(self.calls[2:], [
            "systemctl is-enabled systemd-networkd-wait-online.service",
            "systemctl enable --now systemd-networkd.service",
            "systemctl disable systemd-networkd-wait-online.service",
            "udevadm control --reload", "networkctl reload"])
        self.setup_can("500000", state="disabled")
        self.assertIn("BitRate=500000", self.unit.read_text())
        self.assertFalse(self.ifcfg.exists())

    def test_networkd_existing_links(self):
        self.put(self.interfaces, "source /etc/network/interfaces.d/*\n")
        (self.bin / "ifup").unlink()
        self.put(self.network / "10-other.network", "; Name=can*\n# Kind=can\n")
        for name in ("can0", "can12"):
            self.link(name)
        for name in ("canary0", "wlan0", "eth0", "vcan0"):     # named like one, but Ethernet
            self.link(name, "1")
        output = self.setup_can("1000000")
        expected = ["udevadm control --reload", "networkctl reload"]
        for name in ("can0", "can12"):
            self.assertIn(name + ": UP", output)
            expected.extend(["ip link set %s down" % name, "networkctl reconfigure " + name,
                             "ip link set %s txqueuelen 128" % name])
        self.assertEqual(self.calls[2:], expected + ["ip -details link show dev can0",
                                                    "ip -details link show dev can12"])


class FakeCan(unittest.TestCase):
    stm = "0e0d81e4210c"
    rp = "1a2b3c4d5e6f"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.net = self.root / "sys/class/net/can0"
        self.usb = self.root / "sys/bus/usb/devices/simulation"
        self.bin = self.root / "bin"

    def command(self, *args, status=0):
        result = subprocess.run(args, text=True, capture_output=True, timeout=10)
        self.assertEqual(result.returncode, status, result.stdout + result.stderr)
        return result.stdout + result.stderr

    def board(self, *args, status=0):
        return self.command(sys.executable, SOURCE / "dev/fake_board.py", "--root",
                            self.root, *args, status=status)

    def ip(self):
        text = self.command(self.bin / "ip", "-details", "-json", "link", "show", "type", "can")
        link, = json.loads(text)
        self.assertEqual(link["ifname"], "can0")
        self.assertEqual(link["linkinfo"]["info_kind"], "can")
        return link

    def query(self, status=0):
        return self.command(self.bin / "canbus_query", "can0", status=status)

    def flash(self, uuid, *args, status=0):
        return self.command(self.bin / "flashtool", "-i", "can0", "-u", uuid, *args,
                            status=status)

    def test_adapter(self):
        self.board("--device", "can")
        self.assertEqual((self.usb / "idProduct").read_text(), "606f")
        self.assertEqual((self.net / "device").resolve(), self.usb.with_name("simulation:1.0"))
        self.assertTrue((self.net / "device").is_dir())
        for field, value in [("flags", "0x40081"), ("type", "280"), ("tx_queue_len", "128")]:
            self.assertEqual((self.net / field).read_text().strip(), value)
        link = self.ip()
        self.assertEqual(link["operstate"], "UP")
        self.assertIn("UP", link["flags"])
        self.assertEqual(link["linkinfo"]["info_data"]["bittiming"]["bitrate"], 1000000)
        self.assertEqual(self.query(), "Total 0 uuids found\n")
        self.board("--device", "can", "--can", "down", "--speed", "500000")
        self.assertEqual((self.net / "flags").read_text().strip(), "0x40080")
        link = self.ip()
        self.assertEqual(link["operstate"], "DOWN")
        self.assertNotIn("UP", link["flags"])
        self.assertEqual(link["linkinfo"]["info_data"]["bittiming"]["bitrate"], 500000)
        self.query(status=1)
        self.flash(self.stm, "-s", status=1)

    def test_nodes(self):
        self.board("--device", "can", "--can", "up", "--node", self.stm + ":katapult:stm32g0b1xx:8",
                   "--node", self.rp + ":klipper:rp2040:0")
        first = "Found canbus_uuid=0e0d81e4210c, Application: CanBoot\n"
        self.assertEqual(self.query(), first +
                         "Found canbus_uuid=1a2b3c4d5e6f, Application: Klipper\n"
                         "Total 2 uuids found\n")
        query = self.command(self.bin / "flashtool", "-i", "can0", "-q")
        self.assertIn(self.stm, query)
        self.assertIn(self.rp, query)
        self.assertEqual(self.flash(self.stm, "-s"),
                         "Application Start: 0x8002000\nMCU type: stm32g0b1xx\n"
                         "Status Request Complete\n")
        self.assertTrue(self.flash(self.rp, "-s", status=1))
        self.flash(self.rp, "-r")
        self.assertEqual(self.query(), first + "Total 1 uuids found\n")
        for args in [("-s",), ("-r",), ("-f", "firmware.bin")]:
            self.assertTrue(self.flash(self.rp, *args, status=1))
        self.assertIn("Programming Complete", self.flash(self.stm, "-f", "firmware.bin"))
        self.assertIn("Application: Klipper", self.query())
        self.flash(self.stm, "-r")
        self.assertEqual(self.query(), first + "Total 1 uuids found\n")

    def test_rp_flash(self):
        self.board("--device", "can", "--node", self.rp + ":klipper:rp2040:16")
        self.assertIn("Programming Complete", self.flash(self.rp, "-f", "firmware.bin"))
        self.assertIn("Application: Klipper", self.query())
        self.flash(self.rp, "-r")
        self.assertIn("Application Start: 0x10004000", self.flash(self.rp, "-s", "-f", "firmware.bin"))
        self.assertIn("Application: CanBoot", self.query())
        self.command(self.bin / "canbus_query", "can1", status=1)

    def test_flash_returns_to_klipper(self):
        self.board("--device", "can", "--node", self.rp + ":klipper:rp2040:0")
        self.assertIn("Programming Complete", self.flash(self.rp, "-f", "firmware.bin"))
        self.assertIn("Application: Klipper", self.query())

    def test_change_device(self):
        for args in [("--device", "beacon"), ("klipper", "--serial", "Test1"), ("none",)]:
            self.board("--device", "can")
            (self.bin / "other").write_text("keep")
            (self.net.parent / "can1").mkdir(exist_ok=True)
            self.board(*args)
            self.assertFalse(self.net.exists())
            self.assertTrue((self.net.parent / "can1").is_dir())
            self.assertEqual(list(self.bin.iterdir()), [self.bin / "other"])
            self.assertFalse(list(self.root.glob("*.json")))
        self.assertFalse((self.usb / "idVendor").exists())
        self.board("dfu")
        self.net.mkdir()
        (self.net / "type").write_text("other")
        (self.bin / "ip").write_text("other")
        self.board("none")
        self.assertEqual((self.net / "type").read_text(), "other")
        self.assertEqual((self.bin / "ip").read_text(), "other")

    def test_keep_foreign_tool(self):
        self.board("--device", "can")
        ip = self.bin / "ip"
        ip.unlink()
        ip.write_text("other")
        self.board("none")
        self.assertEqual(ip.read_text(), "other")
        self.board("--device", "can", status=1)
        self.assertEqual(ip.read_text(), "other")
        self.assertFalse(self.net.exists())

    def test_bad_node_keeps_simulation(self):
        self.board("--device", "can")
        for node in ("invalid", "123:klipper:rp2040:0", self.rp + ":other:rp2040:0",
                     self.stm + ":klipper:stm32:-1"):
            self.board("--device", "can", "--node", node, status=2)
        self.assertEqual(self.query(), "Total 0 uuids found\n")


if __name__ == "__main__":
    unittest.main()

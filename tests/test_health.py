import io
import json
from pathlib import Path
import re
import tempfile
import time
import unittest
from unittest.mock import patch
import zipfile

from klippantry import health
from klippantry.configs import Configs
from tests import test_backend


# Klippy strings with the format arguments filled in as in klippy.log.
MESSAGES = {
    "emergency": "Shutdown due to M112 command",
    "requested": "Shutdown due to webhooks request",
    "timer": "Timer too close",
    "missed": "Missed scheduling of next digital out event",
    "lost": "Lost communication with MCU 'toolhead'",
    "rescheduled": "Rescheduled timer in the past",
    "no_step": "No next step",
    "stepper": "Stepper too far in past",
    "adc": "ADC out of range",
    "heater": "Heater extruder not heating at expected rate",
    "spi": "MAX31855 : Open Circuit",
    "i2c": "MCU 'mcu' I2C request to addr 68 reports error NACK",
    "sensor": "LM75 temperature 101.0 outside range of 0.0:100.0",
    "tmc": "TMC 'stepper_x' reports error: DRV_STATUS: 0c000000 otpw=1(OvertempWarning!) s2ga=1(ShortToGND_A!)",
    "uart": "Unable to read tmc uart 'stepper_y' register IFCNT",
    "bounds": "Move out of range: 300.000 0.000 2.000 [0.000]",
    "home": "Must home axis first: 5.000 0.000 2.000 [0.000]",
    "trigger": "No trigger on x after full movement",
    "probe": "Probe triggered prior to movement",
    "retract": "Endstop y still triggered after retract",
    "protocol": "MCU Protocol error",
    "can": "Unable to open CAN port: [Errno 19] No such device",
    "serial": "Unable to open serial port: [Errno 2] No such file or directory",
    "connect": "Unable to connect",
    "include": "Include file '/home/pi/printer_data/config/mainsail.cfg' does not exist",
    "option": "Option 'max_accel_to_decel' is not valid in section 'printer'",
    "section": "Section 'bed_tilt1' is not a valid config section",
    "pin": "pin PA4 used multiple times in config",
    "cold": "Extrude below minimum temp",
    "extrusion": "Move exceeds maximum extrusion (1.100mm^2 vs 0.640mm^2)",
    "idle": "idle timeout gcode execution",
    "resume": "Print is not paused, resume aborted",
    "internal": "Unhandled exception during run",
    "config": "Config error",
    "shutdown": "Transition to shutdown state: MCU shutdown",
}
START = "Start printer at Tue Jan  2 12:00:00 2024 (1704196800.0 500.0)\n"


class History(unittest.TestCase):
    def test_patterns(self):
        self.assertEqual(len(MESSAGES), len(health.REASONS))
        for row in health.REASONS:
            with self.subTest(id=row["id"]):
                message = MESSAGES[row["id"]]
                self.assertRegex(message, re.compile(row["pattern"], re.I))
                self.assertEqual(health.reason(message), row["id"])
                self.assertTrue(row["checks"] and row["meaning"] and row["title"])

    def test_sessions(self):
        log = START + """Starting SD card print (position 0)
Stats 505.5: sd_pos=320 mcu: bytes_write=123
Transition to shutdown state: MCU shutdown
MCU 'tool' shutdown: Timer too close
MCU 'mcu' shutdown: Command request
""" + START + """Config error
Traceback (most recent call last):
  File "/home/pi/klipper/klippy/configfile.py", line 435, in check_unused
configparser.Error: Option 'foo' is not valid in section 'printer'
""" + START + """Stats 501.0: sysload=0.1
Transition to shutdown state: Shutdown due to M112 command
MCU 'mcu' shutdown: Command request
"""
        stops, stats = health.parse_log(log)
        self.assertEqual([s["id"] for s in stops], ["emergency", "option", "timer"])
        self.assertFalse(stops[0]["fault"])
        self.assertFalse(stops[0]["printing"])
        self.assertIsNone(stops[1]["time"])
        self.assertEqual(stops[2]["time"], 1704196805.5)
        self.assertEqual(stops[2]["mcu"], "tool")
        self.assertEqual(stops[2]["line"], "MCU 'tool' shutdown: Timer too close")
        self.assertTrue(stops[2]["printing"])
        self.assertEqual(stats["boards"], {})

    def test_traceback_and_flags(self):
        stops, _ = health.parse_log("""Stats 134.2: sd_pos=82
Unhandled exception during ready callback
Traceback (most recent call last):
  File "/home/pi/klipper/klippy/extras/demo.py", line 1, in read
ValueError: unexpected data
Transition to shutdown state: Internal error during ready callback: unexpected data
""" + START + MESSAGES["tmc"])
        self.assertEqual(len(stops), 2)
        self.assertEqual(stops[1]["extra"], "demo.py")
        self.assertTrue(stops[1]["printing"])
        self.assertIsNone(stops[1]["time"])
        self.assertEqual(stops[0]["flags"], ["otpw", "s2ga"])

    def test_connection(self):
        log = """mcu 'tool': Unable to open CAN port: No such device
mcu 'tool': Unable to open CAN port: No such device
MCU error during connect
serialhdl.error: mcu 'tool': Unable to connect
mcu.error: mcu 'tool': Unable to connect
"""
        stops, _ = health.parse_log(log)
        self.assertEqual([(s["id"], s["mcu"]) for s in stops], [("can", "tool")])

    def test_recovered_port_and_sensor_warnings(self):
        log = """mcu 'tool': Unable to open serial port: No such file
Loaded MCU 'tool' 126 commands (v0.13 / gcc)
MAX31855 : Open Circuit
MAX31855 : Open Circuit
"""
        stops, stats = health.parse_log(log)
        self.assertEqual(stops, [])
        self.assertEqual(list(health.findings(stats)), [dict(id="spi", level="warn", count=2)])

    def test_protocol_traceback(self):
        stops, _ = health.parse_log("Protocol error\nmsgproto.error: mcu 'tool': Command format mismatch: foo vs bar")
        self.assertEqual(len(stops), 1)
        self.assertEqual(stops[0]["id"], "protocol")
        self.assertEqual(stops[0]["mcu"], "tool")

    def test_limit_and_no_clock(self):
        log = "".join("Stats %d.0: sysload=0.1\nLost communication with MCU '%d'\n"
                      % (n, n) for n in range(14))
        stops, _ = health.parse_log(log)
        self.assertEqual([s["mcu"] for s in stops], list(map(str, range(13, 3, -1))))
        self.assertTrue(all(s["time"] is None for s in stops))

    def test_tail_and_rotation(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "klippy.log"
            self.assertEqual(health.read_log(path), ([], {}))
            with path.open("wb") as file:
                file.write(b"Config error\n")
                file.seek(400 << 20)
                file.write(b"\nMCU 'x' shutdown: Timer too close\n")
            with patch.object(health, "tail", wraps=health.tail) as read:
                stops, _ = health.read_log(path)
                self.assertEqual([s["id"] for s in stops], ["timer"])
                health.read_log(path)
                self.assertEqual(read.call_count, 1)
                path.rename(path.with_suffix(".old"))
                path.write_bytes(b"\xff\nConfig error\n")
                self.assertEqual(health.read_log(path)[0][0]["id"], "config")
                self.assertEqual(read.call_count, 2)


class Stats(unittest.TestCase):
    def test_last_hour(self):
        log = """Stats 100: mcu: bytes_write=5 mcu_awake=5 sysload=42 print_stall=2
Stats 200: mcu: bytes_write=20000 bytes_retransmit=50000 bytes_invalid=1 tool: bytes_write=123 bytes_retransmit=20 bytes_invalid=0 print_stall=8 sysload=0.02 memavail=102400
Stats 3800: mcu: mcu_awake=4.5 mcu_task_avg=0.00075 mcu_task_stddev=0.0005 bytes_write=30000 bytes_retransmit=50400 bytes_invalid=1 tool: bytes_write=3123 bytes_retransmit=20 bytes_invalid=300 print_stall=11 sysload=6.7 memavail=53200
"""
        _, stats = health.parse_log(log)
        self.assertEqual(stats["seconds"], 3600)
        mcu, tool = (stats["boards"][k] for k in ("mcu", "tool"))
        self.assertEqual(mcu["retransmit"], 4)
        self.assertEqual(mcu["invalid"], 0)
        self.assertEqual(tool["invalid"], 10)
        self.assertEqual(tool["retransmit"], 0)
        self.assertEqual(mcu["awake"], 90)
        self.assertAlmostEqual(mcu["load"], 90)
        self.assertEqual(stats["host"], dict(sysload=6.7, print_stall=3, memavail=53200))
        stats["host"]["cpu_count"] = 4
        self.assertEqual({i["id"] for i in health.findings(stats)},
                         {"sysload", "memory_past", "stalls", "awake", "load", "retransmit", "invalid"})

    def test_reset_idle_and_startup(self):
        _, stats = health.parse_log("""Stats 1: mcu: bytes_write=51000 bytes_retransmit=700 print_stall=12
Stats 2: mcu: bytes_write=0 bytes_retransmit=0 print_stall=0
Stats 3: mcu: bytes_write=10 bytes_retransmit=7 mcu_task_avg=0.005 mcu_task_stddev=0.004
""")
        self.assertEqual(stats["boards"]["mcu"]["bytes_write"], 10)
        self.assertEqual(list(health.findings(stats)), [])

    def test_repeated_invalid(self):
        _, stats = health.parse_log("""Stats 5: tool: bytes_write=1000 bytes_invalid=1
Stats 6: tool: bytes_write=2000 bytes_invalid=2
Stats 7: tool: bytes_write=3000 bytes_invalid=3
""")
        self.assertEqual(list(health.findings(stats)),
                         [dict(id="invalid", mcu="tool", level="warn", count=2)])

    def test_host(self):
        proc = dict(cpu_temp=84, system_memory=dict(available=50000),
                    throttled_state=dict(bits=1 | (4 << 16)))
        info = dict(cpu_info=dict(cpu_count=4), network=dict(wlan0=dict(signal_dbm=-82)))
        host = health.host_stats(proc, info, 10000000)
        issues = {i["id"]: i["level"] for i in health.findings(dict(host=host))}
        self.assertEqual(issues, dict(voltage="bad", throttle_past="warn", memory="warn",
                                      disk="warn", hot="warn", wifi="warn"))
        host = health.host_stats(dict(throttled_state=None, cpu_temp=None), {}, None)
        self.assertEqual(list(health.findings(dict(host=host))), [])


class Configuration(unittest.TestCase):
    def test_display_and_multiline(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "printer.cfg").write_text("""[display]
[virtual_sdcard]
[exclude_object]
[pause_resume]
[include test.cfg]
[gcode_macro FOO]
gcode:
  G1 X0
""")
            (root / "test.cfg").write_text("[gcode_macro FOO]\ngcode:\n  G1 X5\n")
            issues, _ = health.lint(Configs(root, root / "backups"), {})
            self.assertEqual(issues, [dict(id="override", level="warn", section="gcode_macro FOO",
                                           option="gcode", winner="printer.cfg:7", loser="test.cfg:2")])

    def test_order_and_saved(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "printer.cfg").write_text("""[printer]
max_velocity: 250
[include parts/*.cfg]
[printer]
max_accel: 4000
#*# [printer]
#*# max_accel = 2345
""")
            parts = root / "parts"
            parts.mkdir()
            (parts / "a.cfg").write_text("[include b.cfg]\n[printer]\nmax_accel: 3000\n")
            (parts / "b.cfg").write_text("[printer]\nmax_velocity = 250 # same\n[virtual_sdcard]\n")
            (root / "unused.cfg").write_text("[display_status]\n")
            (root / "printer-20241011_000001.cfg").touch()
            files = {}
            issues, _ = health.lint(Configs(root, root / "backups"), files)
            self.assertEqual(len(files), 3)
            self.assertEqual([i["id"] for i in issues],
                             ["override", "display_status", "pause_resume", "exclude_object", "unused"])
            self.assertEqual(issues[0]["winner"], "printer.cfg:5")
            self.assertEqual(issues[0]["loser"], "parts/a.cfg:3")
            self.assertEqual(issues[-1]["file"], "unused.cfg")
            self.assertEqual([i["level"] for i in issues[-2:]], ["hint", "hint"])


MOON = """[mqtt]
address: mqtt.example.org
username: private-user
password: private pass with spaces
client_id = private-client
[notifier telegram]
url: tgram://123456:private-bot/-1234
[notifier discord]
url: https://discord.com/api/webhooks/555/private-hook
[simplyprint]
printer_token: private-printer
api_key: private-key
[spoolman]
server: http://bob:private-pass@8.8.8.8:7912
[include devices.conf]
"""


class Report(unittest.TestCase):
    def test_secrets(self):
        data = MOON + """# wpa_psk = private-psk
network: {"ssid": "private-network", "connected": true}
{'refresh_token': 'private-token', 'ok': True}
client_secret:
  private-secret
X-API-Key: private-api
Wi-Fi name: private-name
11:42:00.500 Connected to SSID "private-house"
POST https://api.telegram.org/bot1234:private-chat/sendMessage
discord://123456/private-webhook
/home/private-home/printer_data user+private@example.org [2001:4860:4860::8888]
"""
        scrubbed = health.redact(data)
        for word in ("private", "bob", "8.8.8.8", "2001:4860", "@example.org"):
            self.assertNotIn(word, scrubbed)
        self.assertIn("address: mqtt.example.org", scrubbed)
        self.assertIn("[spoolman]", scrubbed)
        self.assertIn("11:42:00.500", scrubbed)

    def test_more_secrets(self):
        text = "\n".join([
            "Cookie: session=PRIVATE", "url: slack://PRIVATE/PRIVATE/x", "https://hooks.slack.com/services/PRIVATE",
            "GET /machine?api=1&key=PRIVATE&x=2", "#password:", "#   PRIVATE", "",
            "https://github.com/Klipper3d/klipper", "serial: usb://dev"])
        scrubbed = health.redact(text)
        self.assertNotIn("PRIVATE\n", scrubbed + "\n")
        self.assertNotIn("PRIVATE/", scrubbed)
        self.assertNotIn("PRIVATE&", scrubbed)
        for kept in ("&x=2", "https://github.com/Klipper3d/klipper"):
            self.assertIn(kept, scrubbed)
        self.assertNotIn("PRIVATE", health.redact("x" * 970 + " https://alice:PRIVATE-and-more@host/"))
        self.assertNotIn("PRIVATE", health.redact("https://alice:PRIVATE'@host/"))
        self.assertNotIn("PRIVATE", health.redact("# password:\n#\n#   PRIVATE"))
        start = time.time()
        health.redact("a" * 200_000 + "@")
        self.assertLess(time.time() - start, 1)

    def test_empty_dump_is_no_stop(self):
        stops, _ = health.parse_log("Lost communication with MCU 'tool'\nMCU 'tool' shutdown: \nclocksync state")
        self.assertEqual([s["id"] for s in stops], ["lost"])

    def test_api_and_archive(self):
        # The backend fixture connects HTTP frames by socketpair.
        backend = test_backend.Backend()
        backend.setUp()
        self.addCleanup(backend.doCleanups)
        self.addCleanup(backend.tearDown)
        api = "/klippantry/api/p/a/health"
        for path in (api, api + "/report"):
            self.assertEqual(backend.fetch(path).code, 401)
        reply = backend.fetch("/klippantry/api/session", headers={"X-Klippantry": "1"},
                              method="POST", body=json.dumps(dict(action="setup",
                              code=backend.kp.auth.data["setup_code"], password="test-pass")))
        headers = {"Cookie": reply.headers["Set-Cookie"].split(";")[0]}
        root = backend.a.printer_data
        (root / "logs").mkdir()
        (root / "logs/klippy.log").write_text("password: private\n" + MESSAGES["timer"])
        (root / "logs/moonraker.log").write_text("api_key=private")
        (root / "config/moonraker.conf").write_text(MOON)
        (root / "config/devices.conf").write_text("token: private")
        (root / "config/unused.cfg").write_text("private")
        data = json.loads(backend.fetch(api, headers=headers).body)
        self.assertEqual(set(data), {"stops", "stats", "findings", "checked"})
        self.assertEqual(data["stops"][0]["id"], "timer")
        self.assertFalse(json.loads(backend.fetch(api.replace("/a/", "/b/"), headers=headers).body)["stops"])
        async def moon(method, timeout):
            return {"machine.system_info": {"system_info": {}},
                    "machine.proc_stats": {"cpu_temp": 86},
                    "machine.update.status": {"version_info": {
                        "klipper": {"version": "v0.13.0"}, "test": {"version": "1.2"}}}}[method]

        backend.a.moonraker.call = moon
        backend.a.installed_state["test"] = {}
        reply = backend.fetch(api + "/report", headers=headers)
        self.assertEqual(reply.headers["Content-Type"], "application/zip")
        with zipfile.ZipFile(io.BytesIO(reply.body)) as archive:
            self.assertEqual(set(archive.namelist()), {"config/printer.cfg", "config/devices.conf",
                             "config/moonraker.conf", "klippy.log", "moonraker.log", "versions.txt", "findings.txt"})
            self.assertIn(b"virtual_sdcard", archive.read("findings.txt"))
            self.assertIn(b"86", archive.read("findings.txt"))
            self.assertIn(b"klipper: v0.13.0", archive.read("versions.txt"))
            self.assertIn(b"test: 1.2", archive.read("versions.txt"))
            for name in archive.namelist():
                self.assertNotIn(b"private", archive.read(name))

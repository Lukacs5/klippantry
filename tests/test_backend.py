import asyncio
import json
import os
import re
import socket
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from tornado.httpclient import AsyncHTTPClient, HTTPClientError, HTTPRequest
from tornado.httpserver import HTTPServer, _HTTPRequestContext
from tornado.iostream import IOStream
from tornado.testing import AsyncTestCase, gen_test
from tornado.web import Application
from tornado.websocket import WebSocketHandler, websocket_connect

from klippantry.app import Klippantry, Printer, make_app
from klippantry import boardedit, boardfiles, canbus, updating
from klippantry.boardconfig import CHIPS, choices, settings
from klippantry.boards import RULES, devices, flash_offset
from klippantry.catalog import Catalog
from klippantry.configs import Configs, difference
from klippantry.contents import contents
from klippantry.jobs import Job, JobFailed, Jobs, unfinished
from klippantry.pages import menu
from klippantry.ptys import question, reading_tty
from klippantry.site import page_rules, render
from klippantry.util import UserError, write_json

BRIDGE = "0e8d8d0dba92"


REAL_EXEC = Jobs._exec


# Head comments from Klipper config/, through the first active section.
SKR = """# This file contains common pin mappings for the BIGTREETECH SKR mini
# E3 v3.0. To use this config, the firmware should be compiled for the
# STM32G0B1 with a "8KiB bootloader" and USB communication.

# The "make flash" command does not work on the SKR mini E3. Instead,
# after running "make", copy the generated "out/klipper.bin" file to a
# file named "firmware.bin" on an SD card and then restart the SKR
# mini E3 with that SD card.

# See docs/Config_Reference.md for a description of parameters.
"""

LEVIATHAN = """# This file contains common pin mappings for the LDO Leviathan v1.2.

# To use this config, during "make menuconfig", select "Enable
# low-level configuration options", select the STM32F446 micro-controller,
# select a "32KiB bootloader", and select a "12Mhz crystal".

# See docs/Config_Reference.md for a description of parameters.

# HV-STEPPER-0
"""

SPIDER = """# This file contains common pin mappings for the Fysetc Spider board.
# To use this config, the firmware should be compiled for the STM32F446.
# When calling "menuconfig", enable "extra low-level configuration setup"
# and select the "12MHz crystal" as clock reference.
# For flashing, write the compiled klipper.bin to memory location 0x08000000

# See docs/Config_Reference.md for a description of parameters.
"""

PICO = """# This file contains common pin mappings for the BIGTREETECH SKR Pico V1.0
# To use this config, the firmware should be compiled for the RP2040 with
# USB communication.

# The "make flash" command does not work on the SKR Pico V1.0. Instead,
# after running "make", copy the generated "out/klipper.uf2" file
# to the mass storage device in RP2040 boot mode

# See docs/Config_Reference.md for a description of parameters.
"""

EBB = """# This file contains common pin mappings for the BIGTREETECH EBBCan
# Canbus board. To use this config, the firmware should be compiled for the
# STM32G0B1 with "8 MHz crystal" and "USB (on PA11/PA12)" or "CAN bus (on PB0/PB1)".
# The "EBB Can" micro-controller will be used to control the components on the nozzle.

# See docs/Config_Reference.md for a description of parameters.
"""

F6 = """# This file contains common pin mappings for a Fysetc F6 board.
# To use this config, the firmware should be compiled for the AVR atmega2560.

# See docs/Config_Reference.md for a description of parameters.
"""

class ShaperNow(unittest.TestCase):
    def test_in_use_until_restart(self):
        sent = []
        kp = SimpleNamespace(gcode_log=[], shaper={}, broadcast=lambda *a: sent.append(a))
        hear = lambda *a: Printer._on_moonraker(kp, *a)
        hear("gcode", "// shaper_type_x:mzv shaper_freq_x:70.000 damping_ratio_x:0.100000")
        hear("gcode", "// shaper_type_y:ei shaper_freq_y:35.800 damping_ratio_y:0.1")
        hear("gcode", "// Recommended shaper_type_x = mzv, shaper_freq_x = 99.0 Hz")
        self.assertEqual(kp.shaper, {"x": {"name": "mzv", "freq": 70.0}, "y": {"name": "ei", "freq": 35.8}})
        hear("klippy", "ready")
        self.assertEqual(kp.shaper, {})
        self.assertIn(("shaper", {}), sent)


class SensorOff(unittest.TestCase):
    def test_commented_out_accelerometer(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            configs = Configs(root, root / "backup")
            (root / "old.cfg").write_text("#[adxl345]\n")      # not included
            (root / "printer.cfg").write_text("[include shaper.cfg]\n#[include old.cfg]\n")
            (root / "shaper.cfg").write_text(
                "###adxl fly\n#[mcu adxl]\n#[adxl345]\n#cs_pin: a:b\n"
                "# [resonance_tester]\n#[adxl345]\n[input_shaper]\n")
            self.assertEqual(configs.sensor_off(), {
                "file": "shaper.cfg", "sections": ["adxl345", "resonance_tester"]})
            (root / "shaper.cfg").write_text("#[resonance_tester]\n[adxl345]\n")
            self.assertIsNone(configs.sensor_off())

    def test_shaper_in_an_included_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            configs = Configs(root, root / "backup")
            (root / "printer.cfg").write_text("[include shaper.cfg]\n")
            for text, file in (("#[input_shaper]\n#shaper_freq_x: 60\n", None),
                               ("[input_shaper]\n[printer]\nshaper_x: 1\n", None),
                               ("\n[input_shaper]\n#a\nshaper_freq_x: 68.6 #80\n", "shaper.cfg")):
                (root / "shaper.cfg").write_text(text)
                self.assertEqual(configs.shaper_file(), file)
            (root / "printer.cfg").write_text("[input_shaper]\nshaper_freq_x: 60\n")
            self.assertIsNone(configs.shaper_file())


class BoardFiles(unittest.TestCase):
    def test_defaults(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            menu = root / "src/stm32/Kconfig"
            menu.parent.mkdir(parents=True)
            menu.write_text("config STM32_FLASH_START_2000\nconfig STM32_FLASH_START_8000\n"
                            "config STM32_FLASH_START_0000\nconfig STM32_CLOCK_REF_8M\n"
                            "config STM32_USB_PA11_PA12\n")
            chips = choices(root)
            self.assertEqual(chips["stm32f446"]["defaults"],
                             dict(bootloader=32, crystal=8, usb="PA11/PA12"))
            self.assertEqual(chips["stm32g0b1"]["defaults"]["bootloader"], 8)
            with self.assertRaises(UserError):
                settings("stm32f446", {}, {})

    def test_comments(self):
        for text, chip, boot, crystal, pins, flash in (
                (SKR, "STM32G0B1", 8, None, None, "sd"),
                (LEVIATHAN, "STM32F446", 32, 12, None, None),
                (SPIDER, "STM32F446", 0, 12, None, None),
                (PICO, "RP2040", None, None, None, "uf2"),
                (EBB, "STM32G0B1", None, 8, "PA11/PA12", None),
                (F6, "ATMEGA2560", None, None, None, None)):
            b = boardfiles.parse("generic-test.cfg", text + "[mcu]\n# STM32F405 16KiB bootloader")
            self.assertEqual((b["chip"], b["bootloader"], b["crystal"], b["usb"], b["flash"]),
                             (chip, boot, crystal, pins, flash))
            self.assertEqual(b["text"], text.strip())
        self.assertEqual(boardfiles.parse("a", SKR)["name"], "BIGTREETECH SKR mini E3 v3.0")
        self.assertEqual(boardfiles.parse("a", SKR)["filename"], "firmware.bin")
        self.assertEqual(boardfiles.parse("a", SKR.replace("firmware.bin", "Robin_3.bin"))["filename"], "Robin_3.bin")
        b = boardfiles.parse("generic-new-board.cfg", "# STM32F401 32KiB bootloader or STM32F103 28KiB bootloader")
        self.assertEqual(b["name"], "new board")
        self.assertIsNone(b["chip"])
        self.assertIsNone(b["bootloader"])
        self.assertIsNone(boardfiles.parse("a", '# "make flash" does not work')["flash"])

    def test_settings(self):
        for chip, offset, address, symbol in (
                ("stm32f103", 2, 0x8000800, "STM32_FLASH_START_800"),
                ("stm32f407", 128.5, 0x8020200, "STM32_FLASH_START_20200"),
                ("stm32f446", 32, 0x8008000, "STM32_FLASH_START_8000"),
                ("stm32h743", 128, 0x8020000, "STM32_FLASH_START_20000"),
                ("lpc1769", 16, 0x4000, "LPC_FLASH_START_4000"),
                ("rp2040", 0, 0x10000100, "RPXXXX_FLASH_START_0100"),
                ("rp2350", 0, 0x10000000, "RPXXXX_FLASH_START_0000"),
                ("samd21g18", 8, 0x2000, "SAMD_FLASH_START_2000"),
                ("same54p20", 16, 0x4000, "SAMD_FLASH_START_4000"),
                ("sam3x8e", None, 0x80000, "ATSAM_USB"),
                ("sam4s8c", None, 0x400000, "ATSAM_USB"),
                ("atmega32u4", None, None, "AVR_USB")):
            clock = 8 if chip.startswith(("stm", "at")) else .032768
            data = settings(chip, {}, dict(bootloader=offset, crystal=clock, usb="PA11/PA12"))
            self.assertEqual(data["address"], address)
            self.assertIn("CONFIG_" + symbol + "=y", data["kconfig"])
        for bad in (dict(bootloader=None), dict(bootloader=8), dict(crystal=11),
                    dict(usb="PB14/PB15"), dict(usb=None), dict(crystal=False)):
            answers = dict(bootloader=32, crystal=12, usb="PA11/PA12")
            answers.update(bad)
            with self.assertRaises(UserError):
                settings("stm32f446", {}, answers)
        self.assertNotIn("atmega2560", CHIPS)

    @unittest.skipUnless(os.getenv("KLIPPER_CONFIG"), "set KLIPPER_CONFIG to Klipper's config directory")
    def test_klipper_files(self):
        folder = Path(os.environ["KLIPPER_CONFIG"])
        files, examples = boardfiles.read(folder)
        self.assertTrue(files)
        self.assertIs(boardfiles.read(folder)[0], files)
        self.assertEqual(set(files), {p.name for pattern in boardfiles.PATTERNS for p in folder.glob(pattern)})
        complete = known = confirm = serial = 0
        chips = choices(folder.parent)
        for name, profile in files.items():
            self.assertIn(profile["text"], examples[name])
            chip = (profile["chip"] or "").lower()
            known += bool(chip)
            try:
                settings(chip, profile, {})
                complete += 1
            except UserError:
                defaults = chips.get(chip, {}).get("defaults", {})
                answers = {k: v for k, v in defaults.items() if profile.get(k) in (None, [])}
                # Exercise a listed wiring choice for coverage only. It is
                # never a default and the dialog still asks for the port.
                ports = profile.get("serial")
                if ports:
                    answers["serial"] = ports[0]
                try:
                    settings(chip, profile, answers)
                    confirm += 1
                    serial += bool(ports)
                except UserError:
                    pass
        print("Klipper: %d files, %d with one chip, %d complete, %d with defaults to confirm "
              "(%d also need a listed serial port), %d not buildable from the file"
              % (len(files), known, complete, confirm, serial, len(files) - complete - confirm))
        src = folder.parent / "src"
        if not (src / "Kconfig").exists():
            return
        kconfig = "\n".join(f.read_text() for f in src.rglob("Kconfig"))
        for chip, spec in CHIPS.items():
            for offset in spec.get("bootloader", [None]):
                answers = {k: v[0] for k, v in spec.items() if k in ("usb", "serial", "crystal") and v}
                build = settings(chip, {}, dict(answers, bootloader=offset))
                for line in build["kconfig"]:
                    symbol = line[7:-2]
                    self.assertTrue("config " + symbol + "\n" in kconfig, symbol)
                    if "_FLASH_START_" in symbol and (offset or chip.startswith("rp")):
                        match = re.search(r"default (0x[0-9a-fA-F]+) if " + symbol + r"\b", kconfig)
                        self.assertEqual(int(match[1], 16), build["address"])


class FakeMoon(WebSocketHandler):
    def initialize(self, machine):
        self.machine = machine

    def on_message(self, message):
        request = json.loads(message)
        method = request["method"]
        m = self.machine
        status = {"print_stats": {"state": m.printing}, "configfile": {
                      "settings": {"adxl345": {}, "load_cell tool": {}}, "save_config_pending_items": getattr(m, "pending", {})},
                  "manual_probe": {"is_active": getattr(m, "probing", False)},
                  "motion_report": {"trapq": ["toolhead", "extruder", "manual_stepper x"]}}
        status.update(getattr(m, "status", {}))
        m.calls.append((method, request.get("params") or {}))
        if method == "printer.gcode.script" and hasattr(m, "gcode"):
            m.gcode(request["params"]["script"])
        answers = {
            "server.info": dict(klippy_connected=True, klippy_state=m.state, warnings=getattr(m, "warnings", [])),
            "machine.update.status": {"version_info": dict.fromkeys(getattr(m, "watched", []), {})},
            "printer.info": dict(state=m.state, state_message=m.message, process_id=getattr(m, "pid", None)),
            "machine.system_info": {"system_info": {"service_state": {
                n: {"active_state": m.service} for n in ("klipper-a", "klipper-b")}}},
            "printer.objects.list": {"objects": list(status)},
            "server.history.list": {"jobs": m.history[
                (request.get("params") or {}).get("start", 0):][:100]},
            "printer.objects.subscribe": {"status": status},
            "printer.objects.query": {"status": status},
        }
        if method in getattr(m, "updates", {}):
            answer = m.updates[method](self, request.get("params") or {})
            bad = isinstance(answer, Exception)
            self.write_message({"id": request["id"], **({"error": {"message": str(answer)}} if bad else {"result": answer})})
            return
        if method == "server.restart":
            m.restarts.append("moonraker")
            self.write_message({"id": request["id"], "result": {}})
            self.close()
            return
        if method == "printer.firmware_restart":
            m.restarts.append("firmware")
            m.state, m.message = "ready", m.usual
        if method == "machine.services.restart":
            m.restarts.append(request["params"]["service"])
            if not m.stuck:
                m.state = "error" if m.fail else "ready"
            m.message = "bad module" if m.fail is True else m.fail or m.usual
            m.fail = False
        self.write_message({"id": request["id"], "result": answers.get(method, {})})


class FakeKlippy(WebSocketHandler):
    """Moonraker's /klippysocket: answers a subscription with one message."""
    seen = []

    def on_message(self, message):
        request = json.loads(message)
        self.seen.append(request)
        params = request["params"]
        self.write_message({"id": request["id"], "result": {}})
        data = [[1.0, 1, 2, 3]] if "sensor" in params or "load_cell" in params else (
            # 10 mm at 45 degrees with a CoreXY: only one motor turns.
            [[5.0, 1.0, 10.0, 0.0, [0, 0, 0], [.5 ** .5, .5 ** .5, 0]],
             [6.0, 1.0, 0.0, 4.0, [0, 0, 0], [-1, 0, 0]]]
            if params["name"] == "toolhead" else
            [[5.0, 2.0, -1.0, 0.0, [0, 0, 0], [1, 1, 0]]])
        self.write_message(dict(params["response_template"], params={"data": data}))


class Service(AsyncTestCase):
    """Klippantry with two printers, both pretended."""

    def setUp(self):
        super().setUp()
        self.servers = {}
        self.streams = []
        self.remote_ip = "127.0.0.1"
        self.servers[7178] = HTTPServer(self.get_app())
        self.http_client = AsyncHTTPClient(force_instance=True)

        # Real Tornado HTTP and websocket frames, without listening on a port.
        async def connect(client, host, port, **kwargs):
            left, right = socket.socketpair()
            server, client = IOStream(left), IOStream(right)
            self.streams.extend([server, client])
            self.servers[port].handle_stream(server, (self.remote_ip, port))
            return client

        original = _HTTPRequestContext.__init__
        def context(ctx, *args, **kwargs):
            original(ctx, *args, **kwargs)
            ctx.remote_ip = self.remote_ip

        for mock in (patch("tornado.tcpclient.TCPClient.connect", connect),
                     patch.object(_HTTPRequestContext, "__init__", context)):
            mock.start()
            self.addCleanup(mock.stop)

    def tearDown(self):
        for printer in self.kp.printers.values():
            printer.moonraker._closed()
        for stream in self.streams:
            stream.close()
        self.http_client.close()
        super().tearDown()

    def get_url(self, path):
        return "http://127.0.0.1:7178" + path

    def fetch(self, path, **kwargs):
        return self.io_loop.run_sync(lambda: self.http_client.fetch(
            self.get_url(path), raise_error=False, **kwargs))

    def get_app(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.data = self.root / "store"
        self.extras = self.root / "klipper/klippy/extras"
        self.extras.mkdir(parents=True)
        self.clone = self.root / "addon"
        self.entries, self.machines = [], []
        for i, pid in enumerate(("a", "b")):
            folder = self.root / pid
            (folder / "config").mkdir(parents=True)
            (folder / "config/printer.cfg").write_text("[printer]\n")
            machine = SimpleNamespace(state="ready", message="", usual="", stuck=False, service="active", fail=False, restarts=[], calls=[], printing="standby", history=[])
            port = 7125 + i
            self.servers[port] = HTTPServer(Application([
                ("/websocket", FakeMoon, {"machine": machine}),
                ("/klippysocket", FakeKlippy)]))
            self.machines.append(machine)
            self.entries.append(dict(id=pid, name=pid.upper(), printer_data=str(folder),
                                     moonraker="http://127.0.0.1:%d" % port,
                                     klipper=str(self.root / "klipper"),
                                     moonraker_dir=str(self.root / "moonraker"),
                                     klipper_service="klipper-" + pid,
                                     moonraker_service="moonraker_" + pid))
        write_json(self.data / "printers.json", self.entries)
        self.args = SimpleNamespace(data=self.data, api_key=None, no_terminal=True)
        self.kp = Klippantry(self.args)
        self.kp.boards.root = self.root
        self.a, self.b = self.kp.printers.values()
        self.kp.catalog.items = {"test": dict(
            id="test", name="Test", repo="https://github.com/example/test",
            printer_cfg="[demo]", install=dict(method="link", clone_dir=str(self.clone),
                links=[dict(src="demo.py", dst="klipper/klippy/extras/demo.py"),
                       dict(src="demo.cfg", dst="printer_data/config/demo.cfg")]))}

        async def fake_exec(jobs, job, argv, cwd=None):
            self.clone.mkdir()
            (self.clone / "demo.py").touch()
            (self.clone / "demo.cfg").touch()
            return 0

        for mock in (patch.object(Jobs, "_exec", fake_exec),
                     patch("klippantry.jobs.SETTLE", 0),
                     patch("klippantry.jobs.POLL", .01),
                     patch("klippantry.moonraker.RECONNECT_DELAY", .005)):
            mock.start()
            self.addCleanup(mock.stop)
        return make_app(self.kp)

    async def connect(self):
        for printer in (self.a, self.b):
            moon = printer.moonraker
            asyncio.create_task(moon.run())
            while not moon.objects_configured and not moon.objects:
                await asyncio.sleep(.005)

    async def request(self, path, body=None, headers=None):
        """Status and content of one call; `body` makes it a POST."""
        more = {} if body is None else dict(method="POST", body=json.dumps(body))
        reply = await self.http_client.fetch(
            self.get_url("/klippantry/api/" + path), raise_error=False,
            headers={"X-Klippantry": "1", **(headers or {})}, **more)
        self.cookie = reply.headers.get("Set-Cookie", "").split(";")[0]
        text = reply.headers.get("Content-Type", "").startswith("text/")
        return reply.code, reply.body.decode() if text else json.loads(reply.body)

    async def login(self):
        """Sets the first password and returns `ask`, which is logged in."""
        code, _ = await self.request("session", dict(
            action="setup", code=self.kp.auth.data["setup_code"], password="test-1234"))
        self.assertEqual(code, 200)
        headers = {"Cookie": self.cookie}

        async def ask(path, body=None):
            return await self.request(path, body, headers)
        return ask

    async def finish(self, job, expected="done"):
        while job.state == "running":
            await asyncio.sleep(.005)
        self.assertEqual(job.state, expected, bytes(job.stream.buffer))

    def usb(self, usb, serial="123", port="1-1", product=""):
        folder = self.root / "sys/bus/usb/devices" / port
        folder.mkdir(parents=True, exist_ok=True)
        for key, value in zip(("idVendor", "idProduct", "serial", "product"),
                              [*usb.split(":"), serial, product]):
            (folder / key).write_text(value + "\n")
        return folder

    def serial(self, name="Klipper_stm32g0b1xx_123", tty="ttyACM0"):
        path = self.root / "dev/serial/by-id" / ("usb-" + name + "-if00")
        path.parent.mkdir(parents=True, exist_ok=True)
        (self.root / "dev" / tty).touch()
        path.symlink_to("../../" + tty)
        return path

    def interface(self, folder, code, number=0):
        child = folder.with_name(folder.name + ":1." + str(number))
        child.mkdir(exist_ok=True)
        for part, value in zip(("Class", "SubClass", "Protocol"), code.split(":")):
            (child / ("bInterface" + part)).write_text(value + "\n")


class Backend(Service):
    @gen_test
    async def test_device_rules(self):
        boards = self.kp.boards
        await boards.refresh()
        catalog = Catalog(Path(__file__).resolve().parents[1] / "catalog")
        for rule in RULES:
            self.assertTrue(rule["source"])
            if "plan" in rule:
                self.assertIn(rule["plan"], rule["addons"])
                entry = catalog[rule["plan"]]
                self.assertNotEqual(entry["install"]["method"], "manual")
                self.assertEqual(rule["config"].splitlines()[0], entry["printer_cfg"].splitlines()[0])
            for addon in rule["addons"]:
                self.assertTrue(catalog[addon]["install"]["guide"].startswith("https://"))
            if rule.get("ask"):
                self.assertEqual(set(rule["addons"]), {a for o in rule["options"] for a in o["addons"]})
        examples = [
            ("beacon", "04d8:0001", "Beacon_Beacon_RevH", ""),
            ("cartographer", "1d50:614e", "Cartographer_614e", ""),
            ("cartographer", "1d50:614e", "cartographer_probe", ""),
            ("idm", "1d50:614e", "idm_idm", ""),
            ("ace", "28e9:018a", "ANYCUBIC_ACE", ""),
            ("nevermore", "2e8a:000a", "Nevermore_Filter_pico", ""),
            ("rp2040", "1d50:614e", "Klipper_rp2040", ""),
            ("can", "1d50:606f", "", ""),
            ("camera", "046d:0825", "", "0E:01:00"),
            ("nfc", "072f:2200", "", "0b:00:00"),
            ("keyboard", "046d:c31c", "", "03:01:01"),
            ("android", "18d1:4ee7", "", "ff:42:01"),
            ("storage", "0781:5567", "", "08:06:50"),
            ("touch", "222a:0001", "", "03:00:00"),
            ("serial", "1a86:7523", "1a86_USB_Serial", ""),
            ("serial", "10c4:ea60", "Silicon_Labs_CP2102", ""),
            ("serial", "0403:6001", "FTDI_FT232R", ""),
            ("serial", "303a:1001", "Espressif_USB_JTAG", ""),
        ]
        self.assertEqual({r["id"] for r in RULES}, {e[0] for e in examples})
        for i, (kind, usb, stem, code) in enumerate(examples):
            serial = "AB%03d" % i
            folder = self.usb(usb, serial, "2-%d" % i, "Touch Display" if kind == "touch" else "")
            if code:
                self.interface(folder, code)
            if stem:
                self.serial(stem + "_" + serial, "ttyACM%d" % i)
        items = (await boards.refresh())["items"]
        self.assertEqual(len(items), len(examples))
        for b in items:
            kind, _, stem, _ = examples[int(b["serial"][2:])]
            self.assertEqual(b["device"]["id"], kind)
            self.assertTrue(b["detected"])
            self.assertEqual(b["prompt"], kind not in ("keyboard", "storage"))
            self.assertEqual(bool(b["device"].get("ask")), kind in ("serial", "rp2040"))
            if stem and kind != "nevermore":
                self.assertIn(stem, b["path"])

    @gen_test
    async def test_composite_devices(self):
        camera = self.usb("046d:0825", "A")
        for n, code in enumerate(("01:01:00", "0e:01:00", "0e:02:00", "03:01:01")):
            self.interface(camera, code, n)
        self.usb("2e8a:000a", "B", "1-2", "Nevermore Filter")
        console = self.serial("Nevermore_Filter_pico_B")
        link = console.with_name(console.name.replace("-if00", "-if02"))
        link.symlink_to(console.readlink())
        items = (await self.kp.boards.refresh())["items"]
        self.assertEqual([b["device"]["id"] for b in items], ["camera", "nevermore"])
        self.assertEqual(items[1]["path"], str(link))
        link.unlink()
        self.assertIsNone((await self.kp.boards.refresh())["items"][1]["path"])

    @gen_test
    async def test_usb_exclusions_and_text(self):
        for i, code in enumerate(("09:00:00", "01:01:00", "e0:01:01", "03:01:02",
                                  "ff:42:02", "02:06:00", "0e:01:00")):
            folder = self.usb("abcd:1234", str(i), "2-%d" % i)
            self.interface(folder, code)
            if i == 6:
                (folder / "removable").write_text("fixed")
        folder = self.usb("04d8:0001", "123", product="Beacon RevH\n<img>\x00\x1b\u202e" + "x" * 300)
        (folder / "manufacturer").write_text("Beacon")
        items = (await self.kp.boards.refresh())["items"]
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["device"]["id"], "beacon")
        value = items[0]["product"]
        self.assertTrue(value.isprintable())
        self.assertNotRegex(value, "[<>]")
        self.assertLessEqual(len(value), 128)

    @gen_test
    async def test_first_scan_and_choices(self):
        boards = self.kp.boards
        self.usb("0483:df11", "D")
        self.usb("1d50:606f", "C", "1-2")
        dfu, can = (await boards.refresh())["items"]
        self.assertTrue(dfu["prompt"])
        self.assertFalse(can["prompt"])
        self.assertEqual(json.loads(boards.seen_path.read_text()), [can["key"]])
        self.usb("1a86:7523", "", "1-3", "USB Serial")
        link = self.serial("1a86_USB_Serial", "ttyUSB0")
        device = (await boards.refresh())["items"][-1]
        self.assertTrue(device["prompt"])
        self.assertIsNone(device["choice"])
        self.assertEqual(device["path"], str(link))
        key = device["key"]
        with self.assertRaises(UserError):
            await boards.identify(key, "eddy")
        await boards.identify(key, "printer")
        with patch.dict(os.environ, KLIPPANTRY_DEVICE_ROOT=str(self.root)):
            saved = Klippantry(self.args).boards
        device = (await saved.refresh())["items"][-1]
        self.assertFalse(device["prompt"])
        self.assertEqual(device["choice"], "printer")
        link.unlink()
        folder = self.root / "sys/bus/usb/devices/1-3"
        (folder / "idVendor").unlink()
        await boards.refresh()
        self.usb("1a86:7523", "", "1-3", "USB Serial")
        self.assertFalse((await boards.refresh())["items"][-1]["prompt"])

    @gen_test
    async def test_late_serial_link_and_shared_bridge(self):
        boards = self.kp.boards
        self.usb("1d50:614e", "A", product="614e")
        await boards.refresh()
        self.serial("Cartographer_614e_A")
        probe, = (await boards.refresh())["items"]
        self.assertEqual(probe["device"]["id"], "cartographer")
        self.assertFalse(probe["prompt"])

        bridge = self.usb("0403:6010", "", "2-1", "Dual USB")
        for i in range(2):
            tty = "ttyUSB%d" % i
            link = self.root / "sys/class/tty" / tty / "device"
            link.parent.mkdir(parents=True)
            link.symlink_to(bridge)
            path = self.serial("FTDI_Dual_USB_%d" % i, tty)
        (self.a.configs.dir / "moonraker.conf").write_text("[tftbridge]\ntft_device: %s\n" % path)
        probe, adapter = (await boards.refresh())["items"]
        self.assertIsNone(adapter["path"])  # Neither port is preferred.
        self.assertEqual(adapter["used_by"], ["A"])
        self.assertFalse(adapter["prompt"])

    @gen_test
    async def test_device_in_use_and_cache(self):
        boards = self.kp.boards
        await boards.refresh()
        self.a.installed_state["idm"] = {}
        self.serial("idm_idm_123")
        self.serial("Beacon_Beacon_RevH_456", "ttyACM1")
        folder = self.usb("1d50:614e", "123")
        (folder / "devnum").write_text("4")
        cfg = self.b.configs.dir
        (cfg / "printer.cfg").write_text("[include probes/*.cfg]\n")
        sub = cfg / "probes"
        sub.mkdir()
        line = "port = /dev/serial/by-id/usb-Beacon_Beacon_RevH_456-if00\n"
        (cfg / "unused.cfg").write_text(line)
        (sub / "one.cfg").write_text("# " + line)
        idm, beacon = (await boards.refresh())["items"]
        self.assertFalse(idm["prompt"])
        self.assertTrue(beacon["prompt"])
        with patch("klippantry.boards.devices") as scan, patch.object(self.a.configs, "_walk") as walk:
            await boards.refresh()
            scan.assert_not_called()
            walk.assert_not_called()
        (sub / "two.cfg").write_text("[beacon]\n" + line)
        with patch("klippantry.boards.devices") as scan:
            beacon = (await boards.refresh())["items"][1]
            scan.assert_not_called()
        self.assertEqual(beacon["used_by"], ["B"])
        self.assertFalse(beacon["prompt"])
        (sub / "two.cfg").write_text("# " + line)
        self.assertFalse((await boards.refresh())["items"][1]["used_by"])
        (folder / "devnum").write_text("5")
        with patch("klippantry.boards.devices", wraps=devices) as scan:
            await boards.refresh()
            scan.assert_called_once()

    @gen_test
    async def test_boards(self):
        boards = self.kp.boards
        self.assertEqual((await boards.refresh())["items"], [])
        ids = ["1d50:614E", "1D50:6177", "0483:df11", "2e8a:0003", "2e8a:000f",
               "1d50:606f", "0483:5740", "1a86:7523", "046d:0825"]
        for i, usb in enumerate(ids):
            self.usb(usb, str(i), "1-%d" % i)
        path = self.serial("Klipper_stm32g0b1xx_0")
        self.serial("CanBoot_stm32f072xb_1", "ttyACM1")
        self.serial("katapult_stm32g0b1xx_222", "ttyACM2")
        self.serial("CH340_serial", "ttyUSB0")
        items = (await boards.refresh())["items"]
        self.assertEqual([b["state"] for b in items], [
            "klipper", "katapult", "dfu", "rp2040", "rp2350", "can", "unknown", "device", "katapult"])
        self.assertEqual(items[0]["chip"], "stm32g0b1")
        self.assertEqual(items[0]["path"], str(path))
        self.assertEqual(items[1]["chip"], "stm32f072")
        self.assertNotEqual(items[2]["key"], "2")
        await boards.ignore("0", True)
        with patch.dict(os.environ, KLIPPANTRY_DEVICE_ROOT=str(self.root)):
            saved = Klippantry(self.args).boards
        self.assertTrue((await saved.refresh())["items"][0]["ignored"])
        await boards.ignore("0", False)
        self.assertFalse((await boards.refresh())["items"][0]["ignored"])
        alias = self.root / "dev/serial/by-path/usb-1"
        alias.parent.mkdir()
        alias.symlink_to("../../ttyACM0")
        cfg = self.b.configs.dir
        (cfg / "printer.cfg").write_text("[include sub/*.cfg]\n")
        (cfg / "sub").mkdir()
        for serial in ("/dev/serial/by-path/usb-1", "/dev/ttyACM0", str(path)):
            (cfg / "sub/mcu.cfg").write_text("[mcu aux]\nserial = %s # here\n" % serial)
            self.assertEqual((await boards.refresh())["items"][0]["used_by"], ["B"])
            with self.assertRaisesRegex(UserError, "board_taken"):
                await boards.config(self.a, dict(key="0", name="ebb"))

    def test_question(self):
        for text in (b"Cloning into 'x'...", b"Collecting foo", b"Progress: 80%]\r",
                     b"Done?\r\n", b"== Install:", b"\x1b[0m "):
            self.assertIsNone(question(text, lambda: None))
        self.assertIsNone(question(b"Connecting:", lambda: False))
        self.assertEqual(question(b"Choose a number", lambda: True), "Choose a number")
        self.assertEqual(question(b"old\r\n\x1b[32mDelete saved graphs? [y/N]\x1b[0m ", lambda: None),
                         "Delete saved graphs? [y/N]")
        self.assertEqual(question(b"[sudo] password for pi: ", lambda: None), "[sudo] password for pi:")
        self.assertEqual(len(question(b"a" * 250 + b"\x07?", lambda: None)), 200)
        self.assertIsNone(reading_tty(self.root))
        (self.root / "wchan").write_text("n_tty_read")
        self.assertTrue(reading_tty(self.root))
        (self.root / "wchan").write_text("hrtimer_nanosleep")
        self.assertFalse(reading_tty(self.root))
        (self.root / "wchan").write_text("wait_woken")
        (self.root / "fd").mkdir()
        (self.root / "fd/4").symlink_to("/dev/tty")
        with patch("os.uname", return_value=SimpleNamespace(machine="aarch64")):
            (self.root / "syscall").write_text("63 0x4 0x0 0x1")
            self.assertTrue(reading_tty(self.root))
            (self.root / "syscall").write_text("64 0x4 0x0 0x1")
            self.assertFalse(reading_tty(self.root))

    @gen_test
    async def test_question_lifetime(self):
        jobs = self.a.jobs
        for cancel in (False, True):
            job = Job("install", "Test")
            events = []
            with patch("klippantry.jobs.QUESTION_DELAY", .04), patch.object(
                    self.a, "broadcast", lambda kind, data: events.append(data["question"])):
                run = asyncio.create_task(REAL_EXEC(jobs, job, [
                    "/bin/sh", "-c", "printf 'Delete saved graphs? [y/N] '; read answer; echo done; sleep .1"]))
                while not job.question and not run.done():
                    await asyncio.sleep(.01)
                await asyncio.sleep(.04)
                self.assertEqual(events, ["Delete saved graphs? [y/N]"])
                if cancel:
                    jobs.cancel(job)
                    self.assertIsNone(job.question)
                    with self.assertRaises(JobFailed):
                        await run
                else:
                    job.pty.write(b"private-input\r", private=True)
                    while job.question:
                        await asyncio.sleep(.005)
                    self.assertFalse(run.done())
                    self.assertEqual(await run, 0)
                    self.assertNotIn(b"private-input", job.stream.buffer)
                self.assertEqual(events, ["Delete saved graphs? [y/N]", None])

    @gen_test
    async def test_missing(self):
        boards = self.kp.boards
        main = self.a.configs.dir / "printer.cfg"
        main.write_text("[mcu]\nserial: /dev/serial/by-id/usb-main\n"
                        "[printer]\nserial: /dev/serial/by-id/usb-test\n"
                        "[mcu aux]\nserial: /dev/ttyAMA0\n[mcu host]\nserial: /tmp/host\n"
                        "[mcu can]\ncanbus_uuid: 123\n[include probes.cfg]\n")
        (main.parent / "probes.cfg").write_text(
            "[beacon]\nserial: /dev/serial/by-id/usb-beacon\n"
            "[idm]\nserial = /dev/serial/by-id/usb-idm # probe\n"
            "[ace]\nserial: /dev/serial/by-id/usb-ace\n")
        (main.parent / "unused.cfg").write_text("[mcu x]\nserial: /dev/serial/by-id/usb-x\n")
        self.assertFalse((await boards.refresh())["missing"])
        missing = (await boards.refresh())["missing"]
        self.assertEqual([m["name"] for m in missing], ["mcu", "printer", "beacon", "idm", "ace"])
        self.assertEqual({m["printer"] for m in missing}, {"a"})
        for device in missing[:2]:
            with self.assertRaisesRegex(UserError, "board_protected"):
                await boards.edit(self.a, dict(device, action="off"))
        path = self.root / "dev/serial/by-id/usb-main"
        path.parent.mkdir(parents=True)
        path.touch()
        data = await boards.refresh()
        self.assertEqual([m["name"] for m in data["back"]], ["mcu"])
        self.assertEqual(len(data["missing"]), 4)
        self.a.moonraker.klippy_state = "ready"
        self.assertFalse((await boards.refresh())["back"])
        self.a.moonraker.klippy_state = "disconnected"
        path.unlink()
        self.assertEqual(len((await boards.refresh())["missing"]), 4)
        self.assertGreater((await boards.refresh())["missing"][0]["since"], missing[0]["since"])

    @gen_test
    async def test_switch_sections(self):
        await self.connect()
        boards = self.kp.boards
        main = self.a.configs.dir / "printer.cfg"
        aux = main.parent / "parts.cfg"
        tail = b"#*# <---------------------- SAVE_CONFIG ---------------------->\r\n#*# [probe]\r\n"
        original = (b"[include parts.cfg]\r\n[printer]\r\n# pin: aux:PA1\r\n"
                    b"[fan]\r\npin: !aux:PA5\r\n" + tail)
        user = (b"# keep\r\n[mcu aux]\r\nserial: /dev/serial/by-id/usb-aux\r\n# comment\r\n"
                b"[adxl345]\r\ncs_pin: aux:PB4\r\n[extruder]\r\nstep_pin: otheraux:PB2")
        main.write_bytes(original)
        aux.write_bytes(user)
        await boards.refresh()
        device, = (await boards.refresh())["missing"]
        preview = await boards.preview(self.a, device)
        self.assertEqual([(r["section"], r["line"]) for r in preview["refs"]],
                         [("fan", 4), ("adxl345", 5)])
        self.assertEqual([r["reference"] for r in preview["refs"]], [5, 6])
        self.assertEqual(preview["main"]["text"].encode(), user[user.index(b"[mcu"):user.index(b"[adxl")])
        request = dict(device, action="remove", revision=preview["revision"], refs=[0, 1])
        machine = self.machines[0]
        for machine.printing in ("printing", "paused"):
            with self.assertRaisesRegex(UserError, "printer_busy"):
                await boards.edit(self.a, request)
        machine.printing = "standby"
        aux.write_bytes(user.replace(b"# comment", b"# changed"))
        with self.assertRaisesRegex(UserError, "board_changed"):
            await boards.edit(self.a, request)
        aux.write_bytes(user)
        machine.state, machine.message, machine.fail = "error", "missing controller", True
        job = await boards.edit(self.a, request)
        await self.finish(job)
        self.assertIn("bad module", job.message)
        self.assertEqual((self.a.configs.backup_dir / job.backup / aux.name).read_bytes(), user)
        self.assertIn(b"#kp-off# ", aux.read_bytes())
        self.assertTrue(main.read_bytes().endswith(tail))
        self.assertIn(b"[extruder]\r\n", aux.read_bytes())
        path = self.root / device["path"][1:]
        path.parent.mkdir(parents=True)
        path.touch()
        off, = (await boards.refresh())["off"]
        self.assertTrue(off["connected"])
        preview = await boards.preview(self.a, off)
        await self.finish(await boards.edit(self.a, dict(off, action="on", revision=preview["revision"])))
        self.assertEqual(main.read_bytes(), original)
        self.assertEqual(aux.read_bytes(), user)

    @gen_test
    async def test_commented_by_hand(self):
        """A sensor used now and then, in a file with a second variant."""
        await self.connect()
        boards = self.kp.boards
        shaper = self.a.configs.dir / "shaper.cfg"
        (self.a.configs.dir / "printer.cfg").write_text("[include shaper.cfg]\n[printer]\n")
        other = ("###adxl ldo\n#[mcu rpi]\n#serial: /tmp/klipper_host_mcu\n\n#[adxl345]\n"
                 "#cs_pin: rpi:None\n#[resonance_tester]\n#accel_chip: adxl345\n"
                 "#probe_points:\n#   117.5, 117.5, 20 # one\n\n###adxl fly\n")
        serial = "/dev/serial/by-id/usb-Klipper_rp2040_E66-if00"
        mine = ("#[mcu adxl]\n#serial: %s\n\n#[adxl345]\n#cs_pin: adxl:gpio9\n"
                "#spi_software_sclk_pin: adxl:gpio10\n\n#[resonance_tester]\n"
                "#accel_chip: adxl345\n#probe_points:\n#   117.5, 117.5, 10\n" % serial)
        tail = "###adxl\n\n[input_shaper]\nshaper_freq_x: 68.6 #80.2\n#shaper_type_y: mzv\n"
        shaper.write_text(other + mine + tail)
        data = await boards.refresh(force=True)
        self.assertEqual((data["off"], data["missing"]), ([], []))   # not there: say nothing
        path = self.serial("Klipper_rp2040_E66")
        device, = (await boards.refresh())["off"]
        self.assertEqual((device["name"], device["marker"], device["path"]), ("adxl", "#", serial))
        preview = await boards.preview(self.a, device)
        self.assertEqual([(r["section"], r["line"]) for r in preview["refs"]],
                         [("adxl345", 16), ("resonance_tester", 20)])
        request = dict(device, action="on", revision=preview["revision"])
        machine = self.machines[0]
        machine.fail = True                       # wrong firmware on the sensor, say
        await self.finish(await boards.edit(self.a, request), "rolled_back")
        self.assertEqual(shaper.read_text(), other + mine + tail)
        machine.fail, machine.state = False, "ready"
        await self.finish(await boards.edit(self.a, request))
        on = other + mine.replace("\n#", "\n")[1:] + tail
        self.assertEqual(shaper.read_text(), on)

        # Off before unplugging: the tester goes with its accelerometer, and all come back.
        data = await boards.refresh(force=True)
        self.assertEqual(data["off"], [])
        used, = data["used"]
        preview = await boards.preview(self.a, used)
        self.assertEqual([r["section"] for r in preview["refs"]], ["adxl345", "resonance_tester"])
        await self.finish(await boards.edit(self.a, dict(
            used, action="off", revision=preview["revision"], refs=[0, 1])))
        self.assertEqual(self.a.configs.active("printer.cfg").keys(),
                         {"include shaper.cfg", "printer", "input_shaper"})
        self.assertEqual(self.a.configs.sensor_off()["sections"], ["adxl345", "resonance_tester"])
        path.unlink()
        self.assertFalse((await boards.refresh())["off"][0]["connected"])
        self.serial("Klipper_rp2040_E66")
        off, = (await boards.refresh())["off"]
        preview = await boards.preview(self.a, off)
        await self.finish(await boards.edit(self.a, dict(off, action="on", revision=preview["revision"])))
        self.assertEqual(shaper.read_text(), on)

    def test_commented_blocks(self):
        lines = ("#[a b]\n#x: 1\n# a remark\n#gcode:\n#   M117 y: 2\n\n#   G28\n#z: 3 # why\n"
                 "\n#w: 4\n# [c]\n# k: v\n#[d]\nfoo: 1\n#*# [e]\n#[f]\n").splitlines(True)
        self.assertEqual([(b["section"], b["rows"]) for b in boardedit.commented(lines)],
                         [("a b", [0, 1, 3, 4, 6, 7]), ("c", [10, 11]), ("d", [12])])

    @gen_test
    async def test_shared_include_backup(self):
        await self.connect()
        boards = self.kp.boards
        shared = self.root / "shared.cfg"
        original = b"[beacon]\r\nserial: /dev/serial/by-id/usb-probe"
        shared.write_bytes(original)
        for printer in (self.a, self.b):
            (printer.configs.dir / "printer.cfg").write_text("[include %s]\n" % shared)
        await boards.refresh()
        device = (await boards.refresh())["missing"][0]
        preview = await boards.preview(self.a, device)
        job = await boards.edit(self.a, dict(device, action="off", revision=preview["revision"]))
        await self.finish(job)
        self.assertIn(b"#kp-off# ", shared.read_bytes())
        self.assertEqual(self.a.configs.restore(job.backup), [str(shared)])
        self.assertEqual(shared.read_bytes(), original)

    @gen_test
    async def test_managed_switch(self):
        await self.connect()
        boards = self.kp.boards
        path = self.serial()
        body = dict(key="123", name="tool", type="ebb12", sections=["adxl345"])
        await self.finish(await boards.config(self.a, body))
        cfg = self.a.configs.folder / "board-tool.cfg"
        original = cfg.read_bytes()
        path.unlink()
        await boards.refresh()
        device, = (await boards.refresh())["missing"]
        preview = await boards.preview(self.a, device)
        request = dict(device, action="off", revision=preview["revision"])
        # A second printer includes the same file.
        (self.b.configs.dir / "printer.cfg").write_text("[include %s]\n" % cfg)
        self.machines[1].printing = "paused"
        with self.assertRaisesRegex(UserError, "printer_busy"):
            await boards.edit(self.a, request)
        self.machines[1].printing = "standby"
        await self.finish(await boards.edit(self.a, request))
        self.assertTrue(all(line.startswith(b"#kp-off# ") for line in cfg.read_bytes().splitlines()))
        self.serial()
        off = (await boards.refresh())["off"][0]
        preview = await boards.preview(self.a, off)
        await self.finish(await boards.edit(self.a, dict(off, action="on", revision=preview["revision"])))
        self.assertEqual(cfg.read_bytes(), original)
        self.assertEqual(len(self.machines[1].restarts), 2)

    @gen_test
    async def test_ignored_unplugged(self):
        boards = self.kp.boards
        path = self.serial()
        await boards.ignore("123", True)
        path.unlink()
        ignored, = (await boards.refresh())["ignored"]
        self.assertTrue(ignored["name"] and ignored["date"])
        await boards.ignore("123", False)
        self.assertEqual(json.loads(boards.path.read_text()), {})
        write_json(boards.path, ["old"])
        old = Klippantry(self.args).boards
        old.root = self.root
        self.assertEqual((await old.refresh())["ignored"][0]["key"], "old")
        await old.ignore("old", False)

    @gen_test
    async def test_board_config(self):
        await self.connect()
        boards = self.kp.boards
        path = self.serial()
        body = dict(key="123", name="tool", type="ebb12", sections=["adxl345"])
        for bad in (dict(key="../tty"), dict(name="bad\n[mcu]"), dict(type="../ebb"),
                    dict(sections=["adxl345", "[heater]"])):
            with self.assertRaises(UserError):
                await boards.config(self.a, dict(body, **bad))
        cfg = self.a.configs.folder / "board-tool.cfg"
        main = self.a.configs.dir / "printer.cfg"
        main.write_text("[mcu TOOL]\n")
        with self.assertRaisesRegex(UserError, "board_taken"):
            await boards.config(self.a, body)
        main.write_text("[printer]\n")
        self.machines[0].fail = True
        await self.finish(await boards.config(self.a, body), "rolled_back")
        self.assertFalse(cfg.exists())
        self.assertEqual(main.read_text(), "[printer]\n")
        self.assertEqual(len(self.machines[0].restarts), 2)
        # Even an unchanged error cannot count as a successful board setup.
        machine = self.machines[0]
        machine.state, machine.stuck = "error", True
        await self.finish(await boards.config(self.a, body), "rolled_back")
        self.assertFalse(cfg.exists())
        machine.state, machine.stuck = "ready", False
        machine.fail = "Can not update MCU 'tool' config as it is shutdown"
        await self.finish(await boards.config(self.a, body))
        self.assertEqual(machine.restarts[-1], "firmware")
        self.assertIn("[mcu tool]\nserial: %s" % path, cfg.read_text())
        self.assertIn("cs_pin: tool:PB12\nspi_bus: spi2_PB2_PB11_PB10", cfg.read_text())
        self.assertTrue(self.a.configs.list_backups())
        with self.assertRaisesRegex(UserError, "board_taken"):
            await boards.config(self.a, dict(body, name="another"))
        path.unlink()                 # still removable after unplugging
        self.machines[0].fail = True
        await self.finish(await boards.config(self.a, body, True), "rolled_back")
        self.assertTrue(cfg.exists())
        await self.finish(await boards.config(self.a, body, True))
        self.assertFalse(cfg.exists())

    def tools(self, build=":"):
        folder = self.root / "bin"
        folder.mkdir()
        env = patch.dict(os.environ, PATH=str(folder) + ":/usr/bin:/bin", HOME=str(self.root))
        env.start()
        self.addCleanup(env.stop)
        for name, script in {
            "arm-none-eabi-gcc": ":",
            "make": """
echo "$@" >> "$HOME/commands"
for arg; do
    case "$arg" in
        OUT=*) out=${arg#OUT=} ;;
        KCONFIG_CONFIG=*) config=${arg#KCONFIG_CONFIG=} ;;
    esac
done
cat "$config" >> "$HOME/commands"
mkdir -p "$out"
touch "${out}klipper.bin"
""" + build,
            "dfu-util": """
echo "$@" >> "$HOME/commands"
echo 1d50 > "$HOME/sys/bus/usb/devices/1-1/idVendor"
echo 614e > "$HOME/sys/bus/usb/devices/1-1/idProduct"
mkdir -p "$HOME/dev/serial/by-id"
touch "$HOME/dev/serial/by-id/usb-Klipper_stm32g0b1xx_456-if00"
""",
        }.items():
            path = folder / name
            path.write_text("#!/bin/sh\nset -e\n" + script + "\n")
            path.chmod(0o755)
        return folder

    @gen_test
    async def test_board_download(self):
        await self.connect()
        boards = self.kp.boards
        folder = self.a.host.klipper / "config"
        folder.mkdir(parents=True)
        file = folder / "generic-skr.cfg"
        file.write_text(SKR + "[stepper_x]\nstep_pin: PA1\n")
        (folder / "generic-secret.cfg").symlink_to(self.a.configs.dir / "printer.cfg")
        self.tools('echo klipper > "${out}klipper.bin"')
        with patch.object(boardfiles, "parse", wraps=boardfiles.parse) as parse:
            await boards.refresh()
            parse.assert_not_called()
            self.assertEqual(list((await boards.files(self.a))[0]), [file.name])
            await boards.files(self.a)
            parse.assert_called_once()
        api = self.get_url("/klippantry/api/")
        reply = await self.http_client.fetch(api + "session", method="POST",
            headers={"X-Klippantry": "1"}, body=json.dumps(dict(
                action="setup", code=self.kp.auth.data["setup_code"], password="test-1234")))
        headers = {"Cookie": reply.headers["Set-Cookie"].split(";")[0], "X-Klippantry": "1"}
        url = api + "p/a/boards/"
        fetch = self.http_client.fetch
        self.assertEqual((await fetch(url + "file", raise_error=False)).code, 401)
        self.assertEqual((await fetch(url + "files?file=../printer.cfg", headers=headers, raise_error=False)).code, 404)
        example = await fetch(url + "files?file=" + file.name, headers=headers)
        self.assertEqual(json.loads(example.body)["text"], file.read_text())
        data = json.loads((await fetch(url + "files", headers=headers)).body)
        self.assertEqual(data["files"][0]["chip"], "STM32G0B1")
        self.assertEqual(data["chips"]["stm32g0b1"]["bootloader"], [0, 8])
        body = dict(type=file.name, action="download", name="tool", settings=dict(crystal=8))
        with self.assertRaisesRegex(UserError, "board_settings"):
            await boards.firmware(self.a, body)
        body["settings"]["usb"] = "PA11/PA12"
        with patch.object(Jobs, "_exec", REAL_EXEC):
            response = await fetch(url + "firmware", headers=headers, method="POST", body=json.dumps(body))
            job = self.a.jobs.get(json.loads(response.body)["id"])
            await self.finish(job)
            self.assertEqual(job.result, "firmware.bin")
            self.assertNotIn(" flash ", (self.root / "commands").read_text())
            reply = await fetch(url + "file", headers=headers)
            self.assertEqual(reply.headers["Content-Disposition"], 'attachment; filename="firmware.bin"')
            self.assertEqual(reply.body, b"klipper\n")
            self.assertAlmostEqual(boards.expiry.when() - asyncio.get_running_loop().time(), 3600, delta=3)
            await self.finish(await boards.firmware(self.a, body))
            for path in ("a/boards/file?job=" + job.id, "b/boards/file"):
                reply = await fetch(api + "p/" + path, headers=headers, raise_error=False)
                self.assertEqual(reply.code, 404)
            boards.discard()
            self.assertEqual((await fetch(url + "file", headers=headers, raise_error=False)).code, 404)

    @gen_test
    async def test_board_offset_and_update(self):
        await self.connect()
        boards = self.kp.boards
        folder = self.a.host.klipper / "config"
        folder.mkdir(parents=True)
        (folder / "generic-ldo.cfg").write_text(LEVIATHAN)
        self.usb("0483:df11")
        tools = self.tools()
        dfu = tools / "dfu-util"
        dfu.write_text(dfu.read_text().replace("stm32g0b1xx", "stm32f446xx"))
        body = dict(key="dfu-123", name="tool", type="generic-ldo.cfg", settings=dict(usb="PA11/PA12"))
        with patch.object(Jobs, "_exec", REAL_EXEC):
            job = await boards.firmware(self.a, body)
            await self.finish(job)
            commands = self.root / "commands"
            self.assertIn("-s 0x8008000:leave", commands.read_text())
            self.assertIn("CONFIG_STM32_CLOCK_REF_12M=y", commands.read_text())
            update = dict(body, key="456", action="update")
            with self.assertRaisesRegex(UserError, "board_mode"):
                await boards.firmware(self.a, update)
            script = self.a.host.klipper / "scripts/flash_usb.py"
            script.parent.mkdir()
            script.write_text("MCUTYPES = {'stm32f4': flash_stm32f4}")
            await self.finish(await boards.firmware(self.a, update))
            self.assertIn("flash FLASH_DEVICE=" + job.result, commands.read_text())
            chips = choices(self.a.host.klipper)
            self.assertEqual(chips["stm32f207"]["update"], [])
            self.assertEqual(chips["atmega32u4"]["update"], [])

    def test_flash_offset(self):
        for vectors, offset in ((0x8000000, 0), (0x8002000, 8), (0x8020200, 128.5), (0x10000100, 0),
                                (0x10004000, 16), (0x20000000, None), (0, None), (None, None)):
            self.assertEqual(flash_offset(vectors), offset)

    @gen_test
    async def test_board_named_by_its_maker(self):
        boards = self.kp.boards
        self.usb("1d50:614e", "EBB36 GEN", product="stm32g0b1xx")
        self.serial("Klipper_stm32g0b1xx_EBB36_GEN")
        item, = (await boards.refresh())["items"]
        self.assertEqual((item["chip"], item["suggested"]), ("stm32g0b1", "ebb36g2"))
        for serial, chip in (("EBB36 GEN", "rp2040"), ("3B004100", "stm32g0b1xx")):
            self.assertIsNone(boards.suggest(dict(item, key="x", serial=serial, chip=chip, path=None)))
        # In flash mode it has another number. The port tells which one it was.
        boards.remember("3B004100", "1-1", "ebb12", 8)
        dfu = dict(item, key="3380", state="dfu", serial="3380")
        self.assertEqual(boards.suggest(dfu), "ebb12")
        boards.remember("other", "1-1", "ebb36g2")
        self.assertEqual(boards.suggest(dfu), "ebb36g2")
        self.assertIsNone(boards.suggest(dict(dfu, port="1-2")))
        with patch.dict(os.environ, KLIPPANTRY_DEVICE_ROOT=str(self.root)):
            self.assertEqual(Klippantry(self.args).boards.known, boards.known)

    def running(self, serial="EBB36_GEN", vectors=0x8000000):
        """A simulated board that runs older firmware and answers questions about it."""
        self.usb("1d50:614e", serial, product="stm32g0b1xx")
        folder = self.tools()
        script = self.a.host.klipper / "scripts/flash_usb.py"
        script.parent.mkdir()
        script.write_text("MCUTYPES = {'stm32g0': flash_stm32f4}")
        tool = folder / "mcuinfo"
        tool.write_text("#!/bin/sh\necho 'noise'\necho '%s'\n" % json.dumps(
            dict(version="v0.13.0-146-g14cbb8dd2", mcu="stm32g0b1xx", vectors=vectors)))
        tool.chmod(0o755)
        return folder, self.serial("Klipper_stm32g0b1xx_" + serial)

    @gen_test
    async def test_firmware_written_although_dfu_util_complains(self):
        await self.connect()
        boards = self.kp.boards
        folder, path = self.running()
        dfu, make = folder / "dfu-util", folder / "make"
        flashed = dfu.read_text() + "echo 'File downloaded successfully'\necho 'Error during download get_status'\nexit 74\n"
        dfu.write_text(flashed)
        # Klipper's script asks dfu-util before the board is ready.
        early = """
case "$*" in *" flash "*)
    rm "%s"
    echo 0483 > "$HOME/sys/bus/usb/devices/1-1/idVendor"
    echo df11 > "$HOME/sys/bus/usb/devices/1-1/idProduct"
    echo "dfu-util: No DFU capable USB device available"
    exit 1
esac
""" % path
        make.write_text(make.read_text() + early)
        body = dict(key="EBB36_GEN", name="tool", type="ebb36g2", action="update", settings=dict(bootloader="read"))
        with patch.object(Jobs, "_exec", REAL_EXEC), patch("klippantry.boards.PAUSE", .01):
            job = await boards.firmware(self.a, body)
            await self.finish(job)
        self.assertTrue(job.result.endswith("_456-if00"))
        commands = (self.root / "commands").read_text()
        self.assertIn("CONFIG_STM32_FLASH_START_0000=y", commands)
        self.assertIn("-s 0x8000000:leave", commands)
        self.assertEqual(boards.known["EBB36_GEN"]["type"], "ebb36g2")
        # Any other complaint stays an error.
        (self.root / "dev/serial/by-id/usb-Klipper_stm32g0b1xx_456-if00").unlink()
        self.usb("0483:df11")
        dfu.write_text("#!/bin/sh\necho 'Lost device after RESET?'\nexit 1\n")
        with patch.object(Jobs, "_exec", REAL_EXEC):
            job = await boards.firmware(self.a, dict(key="dfu-123", name="tool", type="ebb36g2"))
            await self.finish(job, "failed")
        self.assertIn("dfu-util failed.", job.message)

    @gen_test
    async def test_update_of_a_board_in_use(self):
        await self.connect()
        boards, machine = self.kp.boards, self.machines[0]
        folder, path = self.running(vectors=0x8002000)
        make = folder / "make"
        make.write_text(make.read_text() + """
case "$*" in *" flash "*)
    echo flashed >> "$HOME/order"
    rm "%s"
    echo 456 > "$HOME/sys/bus/usb/devices/1-1/serial"
    touch "$HOME/dev/serial/by-id/usb-Klipper_stm32g0b1xx_456-if00"
esac
""" % path)
        order = self.root / "order"

        def service(action):
            def answer(handler, params):
                with order.open("a") as f:
                    f.write("%s %s\n" % (action, params["service"]))
                return "ok"
            return answer
        versions = {"mcu": {"mcu_version": "v0.14.0-20-gabcdef"}, "mcu tool": {"mcu_version": "v0.13.0-146-g14cbb8dd2"}}
        machine.updates = {
            "machine.services.stop": service("stop"), "machine.services.start": service("start"),
            "printer.objects.list": lambda *_: {"objects": ["mcu", "mcu tool", "print_stats"]},
            "printer.objects.query": lambda *_: {"status": dict(versions, print_stats={"state": machine.printing})}}
        cfg = self.a.configs.dir / "printer.cfg"
        name = "/dev/serial/by-id/" + path.name
        cfg.write_text("[printer]\n[mcu]\nserial: /dev/ttyUSB7\n[mcu tool]\nserial: %s  # head\n" % name)
        with patch("klippantry.boards.git", return_value="v0.14.0-20-gabcdef"):
            self.assertEqual(await boards.outdated(self.a), dict(host="v0.14.0-20-gabcdef", boards=[
                dict(section="mcu tool", version="v0.13.0-146-g14cbb8dd2", key="EBB36_GEN")]))
            seen = await boards.look(self.a, dict(key="EBB36_GEN"))
            self.assertEqual((seen["old"], seen["offset"]), (True, None))
            versions["mcu tool"] = versions["mcu"]
            self.assertFalse((await boards.look(self.a, dict(key="EBB36_GEN")))["old"])
            self.assertEqual((await boards.outdated(self.a))["boards"], [])
        body = dict(key="EBB36_GEN", name="tool", type="ebb36g2", settings=dict(bootloader="read"))
        with self.assertRaisesRegex(UserError, "board_settings"):
            await boards.firmware(self.a, dict(body, action="flash"))
        body["action"] = "update"
        with self.assertRaisesRegex(UserError, "board_mode"):
            await boards.firmware(self.a, dict(body, settings=dict(bootloader=0, connection="can")))
        machine.printing = "printing"
        with self.assertRaisesRegex(UserError, "printer_busy"):
            await boards.firmware(self.a, body)
        machine.printing = "standby"
        with patch.object(Jobs, "_exec", REAL_EXEC):
            await self.finish(await boards.firmware(self.a, body))
        self.assertEqual(order.read_text().splitlines(), ["stop klipper-a", "flashed", "start klipper-a"])
        # Its own word about the offset counts, and the configuration follows the new address.
        self.assertIn("CONFIG_STM32_FLASH_START_2000=y", (self.root / "commands").read_text())
        self.assertIn("[mcu tool]\nserial: %s\n# head" % (path.parent / "usb-Klipper_stm32g0b1xx_456-if00"), cfg.read_text())
        self.assertIn("serial: /dev/ttyUSB7", cfg.read_text())
        self.assertEqual(boards.known["456"], dict(type="ebb36g2", port="1-1", bootloader=8))

    @gen_test
    async def test_klipper_starts_again_after_a_failed_update(self):
        await self.connect()
        boards, order = self.kp.boards, []
        folder, path = self.running(vectors=None)
        self.machines[0].updates = {
            "machine.services." + a: lambda h, p, a=a: order.append(a) or "ok" for a in ("stop", "start")}
        (self.a.configs.dir / "printer.cfg").write_text(
            "[printer]\n[mcu tool]\nserial: /dev/serial/by-id/%s\n" % path.name)
        body = dict(key="EBB36_GEN", name="tool", type="ebb36g2", action="update", settings=dict(bootloader="read"))
        job = await boards.firmware(self.a, body)
        await self.finish(job, "failed")
        self.assertIn("does not tell its bootloader offset", job.message)
        self.assertEqual(order, ["stop", "start"])
        self.assertFalse((self.root / "commands").exists())

    @gen_test
    async def test_firmware(self):
        await self.connect()
        self.usb("0483:df11")
        self.tools()
        boards = self.kp.boards
        body = dict(key="dfu-123", name="tool", type="ebb12")
        self.machines[1].printing = "paused"
        with self.assertRaisesRegex(UserError, "printer_busy"):
            await boards.firmware(self.a, body)
        self.machines[1].printing = "standby"
        config = self.a.host.klipper / ".config"
        config.write_text("owner")
        with patch.object(Jobs, "_exec", REAL_EXEC):
            job = await boards.firmware(self.a, body)
            await self.finish(job)
        self.assertTrue(job.public()["result"].endswith("usb-Klipper_stm32g0b1xx_456-if00"))
        commands = (self.root / "commands").read_text()
        for line in ("olddefconfig", "CONFIG_STM32_FLASH_START_0000=y", "-s 0x8000000:leave",
                     "OUT=%s/" % self.data.resolve(), "KCONFIG_CONFIG=%s/" % self.data.resolve()):
            self.assertIn(line, commands)
        self.assertEqual(config.read_text(), "owner")
        self.assertFalse((self.a.host.klipper / "out").exists())

    @gen_test
    async def test_firmware_refused(self):
        await self.connect()
        boards = self.kp.boards
        self.usb("0483:df11")
        body = dict(key="dfu-123", name="tool", type="ebb12")
        with patch.dict(os.environ, PATH=str(self.root)):
            with self.assertRaisesRegex(UserError, "board_tools") as error:
                await boards.firmware(self.a, body)
            self.assertEqual(error.exception.info["missing"], ["make", "gcc-arm-none-eabi", "dfu-util"])
        self.tools('echo CONFIG_MACH_STM32=y > "$config"')
        for field in ("key", "type", "name"):
            for value in ("../bad", "x; touch /tmp/bad", "x\n[heater]", [], None):
                with self.assertRaises(UserError):
                    await boards.firmware(self.a, dict(body, **{field: value}))
        for name in ("mcu", "1bad", "A" * 32):
            with self.assertRaises(UserError):
                await boards.config(self.a, dict(body, name=name), True)
        with patch.object(Jobs, "_exec", REAL_EXEC):
            job = await boards.firmware(self.a, body)
            await self.finish(job, "failed")
            self.assertIn("CONFIG_MACH_STM32G0B1", job.message)
        self.usb("0483:df11", "567", "1-2")
        with self.assertRaisesRegex(UserError, "board_many"):
            await boards.firmware(self.a, body)

    @gen_test
    async def test_bootloaders(self):
        await self.connect()
        boards = self.kp.boards
        self.tools()
        body = dict(key="123", name="tool", type="ebb12")
        path = self.serial("katapult_stm32g0b1xx_123")
        with self.assertRaisesRegex(UserError, "board_flashtool"):
            await boards.firmware(self.a, body)
        tool = self.root / "katapult/scripts/flashtool.py"
        tool.parent.mkdir(parents=True)
        tool.touch()
        calls = []

        async def run(jobs, job, argv, cwd):
            calls.append(argv)
            if "olddefconfig" in argv:
                config = Path(next(a.split("=", 1)[1] for a in argv if a.startswith("KCONFIG_CONFIG=")))
                job.say(config.read_text())
            return 0

        async def read(jobs, job, argv, cwd=None):
            return "Application Start: 0x8002000\nMCU type: stm32g0b1xx\n"

        with patch.object(Jobs, "_exec", run), patch.object(Jobs, "_read", read), \
                patch("klippantry.boards.WAIT", 0):
            job = await boards.firmware(self.a, body)
            await self.finish(job, "failed")
            self.assertIn(b"CONFIG_STM32_FLASH_START_2000=y", job.stream.buffer)
            self.assertEqual(calls[-1][:5], ["python3", str(tool), "-d", str(path), "-f"])
            self.assertIn("jumper", job.message)
            path.unlink()
            self.usb("2e8a:0003")
            with self.assertRaisesRegex(UserError, "board_type"):
                await boards.firmware(self.a, body)
            job = await boards.firmware(self.a, dict(body, type="rp2040"))
            await self.finish(job, "failed")
            self.assertEqual(calls[-1][-2:], ["flash", "FLASH_DEVICE=2e8a:0003"])
            self.assertIn(b"CONFIG_RPXXXX_FLASH_START_0100=y", job.stream.buffer)

    @gen_test
    async def test_board_api(self):
        await self.connect()
        api = self.get_url("/klippantry/api/")
        reply = await self.http_client.fetch(api + "session", method="POST",
            headers={"X-Klippantry": "1"}, body=json.dumps(dict(
                action="setup", code=self.kp.auth.data["setup_code"], password="test-1234")))
        headers = {"Cookie": reply.headers["Set-Cookie"].split(";")[0]}
        url = api + "p/a/boards"
        anon = await self.http_client.fetch(url, raise_error=False)
        self.assertEqual(anon.code, 401)
        reply = await self.http_client.fetch(url + "/ignore", method="POST",
            headers=headers, body="{}", raise_error=False)
        self.assertEqual(reply.code, 403)
        headers["X-Klippantry"] = "1"
        ws = await websocket_connect(HTTPRequest(
            api.replace("http:", "ws:") + "p/b/ws", headers=headers))
        self.serial()
        data = json.loads((await self.http_client.fetch(url, headers=headers)).body)
        self.assertEqual(data["printer"], "a")
        self.assertFalse(data["busy"])
        self.assertEqual(json.loads(await ws.read_message())["type"], "boards")
        await self.http_client.fetch(url + "/ignore", headers=headers, method="POST",
                                     body=json.dumps(dict(key="123", ignored=True)))
        self.assertTrue(json.loads(await ws.read_message())["data"]["items"][0]["ignored"])
        ws.close()

    def bus(self, nodes, up=True, speed=1000000):
        """A simulated can0 whose tools answer from the file `nodes`."""
        net = self.root / "sys/class/net/can0"
        net.mkdir(parents=True, exist_ok=True)
        for name, value in dict(type="280", flags="0x40081" if up else "0x40080", tx_queue_len="128").items():
            (net / name).write_text(value + "\n")
        (self.root / "nodes").write_text("".join("%s %s\n" % n for n in nodes.items()))
        folder = self.root / "bin"
        folder.mkdir(exist_ok=True)
        for name, script in {
            "ip": """echo '[{"ifname": "can0", "linkinfo": {"info_data": {"bittiming": {"bitrate": %d}}}}]'""" % speed,
            "canbus_query": """
while read uuid app; do echo "Found canbus_uuid=$uuid, Application: $app"; done < "$HOME/nodes"
echo "Total $(wc -l < "$HOME/nodes") uuids found"
""",
            "flashtool": """
echo "flashtool $@" >> "$HOME/commands"
case "$5" in
    -r) sed -i.bak "s/^$4 Klipper/$4 $(cat "$HOME/after" 2>/dev/null || echo CanBoot)/" "$HOME/nodes" ;;
    -s) cat "$HOME/status" ;;
    -f) sed -i.bak "s/^$4 .*/$4 Klipper/" "$HOME/nodes" ;;
esac""",
        }.items():
            (folder / name).write_text("#!/bin/sh\nset -e\nHOME='%s'\n" % self.root + script + "\n")
            (folder / name).chmod(0o755)
        (self.root / "status").write_text("Application Start: 0x8002000\nMCU type: stm32g0b1xx\n")

    @gen_test
    async def test_can_bus(self):
        await self.connect()
        boards = self.kp.boards
        self.assertEqual((await boards.refresh())["can"], [])
        self.tools()
        self.bus({"0e0d81e4210c": "CanBoot", "1a2b3c4d5e6f": "Klipper"}, up=False)
        data = await boards.refresh()
        self.assertEqual(data["can"], [dict(name="can0", up=False, port="", queue="128", bridge=None, speed=1000000,
                                            state="")])
        with self.assertRaisesRegex(UserError, "can_down"):
            await boards.search(self.a, dict(interface="can0"))
        self.bus({"0e0d81e4210c": "CanBoot", "1a2b3c4d5e6f": "Klipper"})
        for bad in (None, "eth0", "can0; reboot", "can1"):
            with self.assertRaisesRegex(UserError, "can_down"):
                await boards.search(self.a, dict(interface=bad))
        self.machines[1].printing = "printing"
        with self.assertRaisesRegex(UserError, "printer_busy"):
            await boards.search(self.a, dict(interface="can0"))
        self.machines[1].printing = "standby"
        items = (await boards.search(self.a, dict(interface="can0")))["items"]
        self.assertEqual([(b["key"], b["state"], b["interface"], b["prompt"]) for b in items],
                         [("can-0e0d81e4210c", "katapult", "can0", False),
                          ("can-1a2b3c4d5e6f", "klipper", "can0", False)])
        (self.root / "bin/canbus_query").write_text("#!/bin/sh\necho 'OSError: [Errno 100] Network is down'\nexit 1\n")
        with self.assertRaisesRegex(UserError, "can_query") as error:
            await boards.search(self.a, dict(interface="can0"))
        self.assertIn("Network is down", error.exception.info["detail"])
        self.bus({}, up=False)              # nobody is known on a bus that is down
        self.assertEqual((await boards.refresh())["items"], [])

    @gen_test
    async def test_can_config(self):
        await self.connect()
        boards = self.kp.boards
        self.bus({"0e0d81e4210c": "CanBoot", "1a2b3c4d5e6f": "Klipper"})
        await boards.search(self.a, dict(interface="can0"))
        main = self.a.configs.dir / "printer.cfg"
        body = dict(key="can-0e0d81e4210c", name="tool", type="ebb12", sections=["adxl345"])
        with self.assertRaisesRegex(UserError, "board_mode"):     # still in Katapult
            await boards.config(self.a, body)
        body["key"] = "can-1a2b3c4d5e6f"
        await self.finish(await boards.config(self.a, body))
        cfg = self.a.configs.folder / "board-tool.cfg"
        self.assertIn("[mcu tool]\ncanbus_uuid: 1a2b3c4d5e6f\n\n[adxl345]\ncs_pin: tool:PB12", cfg.read_text())
        self.assertNotIn("canbus_interface", cfg.read_text())
        data = await boards.refresh()
        self.assertEqual(next(b for b in data["items"] if b["key"] == body["key"])["used_by"], ["A"])
        self.assertEqual([m["name"] for m in data["managed"]], ["tool"])
        self.assertEqual((data["missing"], [m["path"] for m in data["used"]]), ([], ["1a2b3c4d5e6f"]))
        with self.assertRaisesRegex(UserError, "board_taken"):
            await boards.config(self.a, dict(body, name="another"))
        await self.finish(await boards.config(self.a, body, True))
        self.assertFalse(cfg.exists())
        # From USB to CAN: only the lines about the cable change.
        old = "/dev/serial/by-id/usb-Klipper_stm32g0b1xx_OLD-if00"
        main.write_text("[mcu]\nserial: /dev/x\n[mcu ebb]\nserial: %s\nrestart_method: command\n"
                        "max_stepper_error: 0.00003\n[fan]\npin: ebb:PA0\n[printer]\n" % old)
        await boards.refresh()              # missing counts from the second look
        gone, = (m for m in (await boards.refresh())["missing"] if m["name"] == "ebb")
        for bad, code in ((dict(key="can-0e0d81e4210c"), "board_mode"), (dict(key="can-0"), "board_gone"),
                          (dict(line=1), "board_changed")):
            with self.assertRaisesRegex(UserError, code):
                await boards.edit(self.a, dict(dict(gone, action="connect", key=body["key"]), **bad))
        await self.finish(await boards.edit(self.a, dict(gone, action="connect", key=body["key"])))
        self.assertIn("\n[mcu ebb]\ncanbus_uuid: 1a2b3c4d5e6f\nmax_stepper_error: 0.00003\n[fan]\npin: ebb:PA0",
                      main.read_text())
        # And back, over the same entry.
        path = self.serial("Klipper_stm32g0b1xx_NEW")
        used, = (m for m in (await boards.refresh(force=True))["used"] if m["name"] == "ebb")
        key, = (b["key"] for b in (await boards.refresh())["items"] if b["path"] == str(path))
        await self.finish(await boards.edit(self.a, dict(used, action="connect", key=key)))
        self.assertIn("\n[mcu ebb]\nserial: %s\nmax_stepper_error" % path, main.read_text())
        path.unlink()
        # Written by hand, upper case; switched off and on again without a search.
        main.write_text("[mcu]\ncanbus_uuid: AABBCCDDEEFF\n[mcu ebb]\ncanbus_uuid: 1A2B3C4D5E6F\n"
                        "[fan]\npin: ebb:PA0\n[printer]\n")
        device, = (await boards.refresh())["used"]
        self.assertEqual((device["name"], device["path"]), ("ebb", "1a2b3c4d5e6f"))
        plan = await boards.preview(self.a, device)
        self.assertEqual([r["section"] for r in plan["refs"]], ["fan"])
        await self.finish(await boards.edit(self.a, dict(device, action="off", refs=[0], revision=plan["revision"])))
        self.assertNotIn("\n[mcu ebb]", main.read_text())
        off, = (await boards.refresh())["off"]
        plan = await boards.preview(self.a, off)
        await self.finish(await boards.edit(self.a, dict(off, action="on", revision=plan["revision"])))
        self.assertIn("\n[mcu ebb]\ncanbus_uuid: 1A2B3C4D5E6F\n[fan]", main.read_text())

    @gen_test(timeout=30)
    async def test_can_flash(self):
        await self.connect()
        boards = self.kp.boards
        self.tools()
        self.bus({"0e0d81e4210c": "CanBoot", "1a2b3c4d5e6f": "Klipper"})
        await boards.search(self.a, dict(interface="can0"))
        can = dict(connection="can", speed=1000000)
        body = dict(key="can-0e0d81e4210c", name="tool", type="ebb12", settings=can)
        for code, bad in (("board_mode", dict(settings={})), ("board_mode", dict(settings=dict(connection="bridge"))),
                          ("can_speed", dict(settings=dict(can, speed=500000))), ("board_mode", dict(action="update")),
                          ("board_settings", dict(settings=dict(can, speed=9600))),
                          ("board_settings", dict(settings=dict(can, connection="x"))),
                          ("can_offset", dict(type="other", mcu="rp2040", settings=dict(
                              can, bootloader=0, can_rx=4, can_tx=5)))):
            with self.assertRaisesRegex(UserError, code):
                await boards.firmware(self.a, dict(body, **bad))
        commands = self.root / "commands"
        with patch.object(Jobs, "_exec", REAL_EXEC), patch("klippantry.boards.PAUSE", 0):
            job = await boards.firmware(self.a, body)
            await self.finish(job)
            self.assertEqual(job.result, "0e0d81e4210c")
            text = commands.read_text()
            for line in ("CONFIG_STM32_FLASH_START_2000=y", "CONFIG_STM32_MMENU_CANBUS_PB0_PB1=y",
                         "CONFIG_CANBUS_FREQUENCY=1000000"):
                self.assertIn(line, text)
            self.assertNotIn("USB", text)
            tool = [line.split()[1:6] for line in text.splitlines() if line.startswith("flashtool")]
            self.assertEqual(tool, [["-i", "can0", "-u", "0e0d81e4210c", o] for o in ("-s", "-f")])
            self.assertRegex(text, "-s -f \\S+/klipper.bin")      # else it would check any older build
            self.assertEqual({b["state"] for b in (await boards.refresh())["items"]}, {"klipper"})

            # Klipper is running there: Katapult first, and nothing is written if it differs.
            body["key"] = "can-1a2b3c4d5e6f"
            for status, reason in (("Application Start: 0x8002000\nMCU type: rp2040\n", "The chip is rp2040"),
                                   ("Application Start: 0x8004000\nMCU type: stm32g0b1xx\n", "matching bootloader"),
                                   ("Status Request Complete\n", "did not name")):
                self.bus({"1a2b3c4d5e6f": "Klipper"})
                await boards.search(self.a, dict(interface="can0"))
                (self.root / "status").write_text(status)
                commands.write_text("")
                job = await boards.firmware(self.a, body)
                await self.finish(job, "failed")
                self.assertIn(reason, job.message)
                self.assertNotIn("1a2b3c4d5e6f -f ", commands.read_text())
            self.bus({"1a2b3c4d5e6f": "Klipper"})
            await boards.search(self.a, dict(interface="can0"))
            (self.root / "status").write_text("exit")
            tool = self.root / "bin/flashtool"
            tool.write_text(tool.read_text().replace("-s) cat", "-s) exit 1; cat"))
            commands.write_text("")
            job = await boards.firmware(self.a, body)
            await self.finish(job, "failed")
            self.assertIn("Without Katapult", job.message)
            self.assertNotIn("1a2b3c4d5e6f -f ", commands.read_text())

    @gen_test
    async def test_can_bridge(self):
        """A mainboard with Klipper's bridge: own speed, own way to flash."""
        self.assertEqual(canbus.bridge_uuid("3b0041001850425539393020"), BRIDGE)
        self.assertIsNone(canbus.bridge_uuid("no hex"))
        await self.connect()
        boards = self.kp.boards
        self.tools()
        usb = self.usb("1d50:606f")
        (usb / "manufacturer").write_text("Klipper\n")
        (usb / "serial").write_text("3b0041001850425539393020\n")
        (usb / "1-1:1.0/net/can0").mkdir(parents=True)
        self.bus({BRIDGE: "Klipper", "1a2b3c4d5e6f": "CanBoot"})
        (self.root / "sys/class/net/can0/device").symlink_to(usb / "1-1:1.0")
        data = await boards.search(self.a, dict(interface="can0"))
        self.assertEqual([(i["speed"], i["bridge"]) for i in data["can"]], [(None, BRIDGE)])
        self.assertIn("can", [b["state"] for b in data["items"]])       # its network does not hide it
        body = dict(key="can-" + BRIDGE, name="tool", type="ebb12", settings=dict(connection="can", speed=500000))
        with self.assertRaisesRegex(UserError, "can_bridge"):
            await boards.firmware(self.a, body)
        with patch.object(Jobs, "_exec", REAL_EXEC), patch("klippantry.boards.PAUSE", 0):
            await self.finish(await boards.firmware(self.a, dict(body, key="can-1a2b3c4d5e6f")))

    @gen_test
    async def test_katapult_offset_over_usb(self):
        await self.connect()
        boards = self.kp.boards
        self.usb("1d50:6177")
        self.tools()
        path = self.serial("katapult_stm32g0b1xx_123")
        key, = (b["key"] for b in (await boards.refresh(force=True))["items"] if b["path"] == str(path))
        said = []

        async def read(jobs, job, argv, cwd=None):
            said.append(argv)
            return "Application Start: 0x8001000\nMCU type: stm32g0b1xx\n"
        tool = self.root / "flashtool.py"
        tool.write_text("")
        with patch.object(Jobs, "_exec", REAL_EXEC), patch.object(Jobs, "_read", read), \
                patch("klippantry.boards.flashtool", return_value=tool):
            job = await boards.firmware(self.a, dict(key=key, name="tool", type="ebb12", settings={}))
            await self.finish(job, "failed")
        self.assertIn("matching bootloader offset", job.message)
        self.assertEqual(said[0][:5], ["python3", str(tool), "-d", str(path), "-s"])

    @gen_test
    async def test_can_firmware_over_usb(self):
        await self.connect()
        boards = self.kp.boards
        self.usb("0483:df11")
        dfu = self.tools() / "dfu-util"
        dfu.write_text('#!/bin/sh\nrm "$HOME/sys/bus/usb/devices/1-1/idVendor"\n')
        body = dict(key="dfu-123", name="tool", type="ebb12", settings=dict(connection="can"))
        with patch.object(Jobs, "_exec", REAL_EXEC):
            await self.finish(await boards.firmware(self.a, body))
        self.assertIn("CONFIG_STM32_MMENU_CANBUS_PB0_PB1=y", (self.root / "commands").read_text())

    @gen_test
    async def test_probe_setup(self):
        await self.connect()
        (self.extras / "beacon.py").touch()
        main = self.a.configs.dir / "printer.cfg"
        own = self.a.configs.managed_path("probe-setup", ".cfg")
        text = "[printer]\nkinematics: corexy\n" + "".join("[stepper_%s]\nposition_max: 200\n" % a for a in "xyz")
        main.write_text(text)
        api = self.get_url("/klippantry/api/")
        reply = await self.http_client.fetch(api + "session", method="POST", headers={"X-Klippantry": "1"},
            body=json.dumps(dict(action="setup", code=self.kp.auth.data["setup_code"], password="test-1234")))
        headers = {"Cookie": reply.headers["Set-Cookie"].split(";")[0], "X-Klippantry": "1"}

        async def ask(action, **more):
            body = dict(action=action, sensor="beacon", solution="beacon", **more, values=dict(
                serial="/dev/serial/by-id/usb-Beacon_1-if00", x_offset=0, y_offset=20))
            reply = await self.http_client.fetch(api + "p/a/probe", headers=headers, method="POST",
                                                 body=json.dumps(body), raise_error=False)
            return reply.code, json.loads(reply.body)

        self.assertEqual((await self.http_client.fetch(api + "p/a/probe", raise_error=False)).code, 401)
        _, seen = await ask("preview")
        self.assertEqual((seen["problems"], own.exists(), main.read_text()), ([], False, text))
        self.assertEqual((await ask("apply", revision="old"))[0], 409)
        # The owner saves a file between our look and the write: it stays as it is.
        backup = Configs.backup

        def late(configs, *args, **kwargs):
            result = backup(configs, *args, **kwargs)
            main.write_text(text + "# newer\n")
            return result
        with patch.object(Configs, "backup", late):
            _, job = await ask("apply", revision=seen["revision"])
            job = self.a.jobs.get(job["id"])
            await self.finish(job, "failed")
        self.assertEqual((main.read_text(), own.exists()), (text + "# newer\n", False))
        # Klipper refuses it: everything back.
        _, seen = await ask("preview")
        self.machines[0].fail = True
        _, job = await ask("apply", revision=seen["revision"])
        await self.finish(self.a.jobs.get(job["id"]), "rolled_back")
        self.assertEqual((main.read_text(), own.exists()), (text + "# newer\n", False))
        self.machines[0].fail = False
        _, job = await ask("apply", revision=seen["revision"])
        await self.finish(self.a.jobs.get(job["id"]))
        self.assertIn("[beacon]", own.read_text())
        _, seen = await ask("preview_undo")
        _, job = await ask("undo", revision=seen["revision"])
        await self.finish(self.a.jobs.get(job["id"]))
        self.assertFalse(own.exists())
        self.assertIn("position_max: 200\n# newer\n", main.read_text())

    @gen_test
    async def test_stopped_while_saving(self):
        """Killed after the files were written: the next start says so and offers the backup."""
        await self.connect()
        self.usb("1d50:614e")
        path = self.serial()
        key, = (b["key"] for b in (await self.kp.boards.refresh(force=True))["items"] if b["path"] == str(path))
        left = []

        async def killed(*args):
            left.append((self.kp.unfinished.read_bytes(), (self.a.configs.folder / "board-tool.cfg").exists()))
            raise JobFailed("stop")
        with patch.object(Jobs, "_restart", killed):
            await self.finish(await self.kp.boards.config(self.a, dict(key=key, name="tool")), "failed")
        self.assertTrue(left[0][1])
        self.assertFalse(self.kp.unfinished.exists())       # ended in order, whatever the result
        self.assertFalse((self.a.configs.folder / "board-tool.cfg").exists())
        self.kp.unfinished.write_bytes(left[0][0])
        again = Klippantry(self.args)
        job, = again.jobs.items
        self.assertEqual((job.state, job.printer, job.interrupted, job.title), ("failed", "a", True, "tool"))
        self.assertIn(job.backup, job.message)
        self.assertIn(job.backup, [b["name"] for b in self.a.configs.list_backups()])
        self.assertIsNone(again.jobs.running)
        again = Klippantry(self.args)                       # kept until somebody has seen it
        self.assertEqual([j.id for j in again.jobs.items], [job.id])
        Jobs.forget(again, job.id)
        self.assertFalse(Klippantry(self.args).jobs.items)
        for broken in ("{broken", '{"printer": "a"}', '[{"printer": "a", "id": "1"}, 5]'):
            self.kp.unfinished.write_text(broken)
            self.assertFalse(Klippantry(self.args).jobs.items)

    @gen_test
    async def test_service_stopped_while_saving(self):
        """SIGTERM cancels the job: no undo runs, so the record must stay."""
        await self.connect()
        self.usb("1d50:614e")
        path = self.serial()
        key, = (b["key"] for b in (await self.kp.boards.refresh(force=True))["items"] if b["path"] == str(path))

        async def stopped(*args):
            raise asyncio.CancelledError
        with patch.object(Jobs, "_restart", stopped):
            await self.kp.boards.config(self.a, dict(key=key, name="tool"))
            await asyncio.sleep(.5)
        self.assertEqual([j.title for j in Klippantry(self.args).jobs.items], ["tool"])

    @gen_test
    async def test_connected_board_must_answer(self):
        """After a change of the cable another board may still be missing, but not this one."""
        jobs = self.a.jobs
        for state, message, accepted in (
                ("error", "mcu 'beacon': Unable to connect", True), ("error", "mcu 'ebb': Unable to connect", False),
                ("startup", "Printer is not ready", False), ("error", "Option 'baud' is not valid", False)):
            job = Job("board_config", "ebb")
            job.recovery, job.connects, job.before = True, "ebb", {self.a: (state, message)}

            async def settled(*args):
                return state, message
            with patch.object(Jobs, "_restart_klipper", return_value=None), \
                    patch.object(Jobs, "_klipper_state", settled), patch("klippantry.jobs.SETTLE", 0):
                if accepted:
                    await jobs._restart(job, self.a, "klipper")
                    self.assertIn("beacon", job.message)
                else:
                    with self.assertRaises(JobFailed):
                        await jobs._restart(job, self.a, "klipper")

    @gen_test
    async def test_connect_keeps_the_section(self):
        """Values over several lines, remarks and indentation survive a change of the cable."""
        before = ("[mcu tool]\n  # front\n  serial: /dev/x # tool A\n  baud:\n      250000\n"
                  "  restart_method: command\n  max_stepper_error: 0.00003\n[fan]\npin: tool:PA0\n")
        for text in (before, before.replace("\n", "\r\n")):
            files = {Path("a"): text.splitlines(True)}
            main = dict(file="a", line=1, end=7, protected=False)
            (_, new), = boardedit.connect(main, files, [("canbus_uuid", "aabbccddeeff")]).values()
            self.assertEqual(new.replace("\r\n", "\n"), "[mcu tool]\n  # front\n  canbus_uuid: aabbccddeeff\n  # tool A\n"
                             "  max_stepper_error: 0.00003\n[fan]\npin: tool:PA0\n")
            self.assertEqual("\r" in text, "\r" in new)
        self.assertEqual({canbus.uuid(v) for v in ("abc", "0xABC", "0000000000000abc")}, {"000000000abc"})
        await self.connect()
        self.tools()
        self.bus({"aabbccddeeff": "CanBoot"})
        (self.a.configs.dir / "printer.cfg").write_text("[mcu aux]\ncanbus_uuid:\n    AABBCCDDEEFF\n[beacon]\nserial: /dev/serial/by-id/usb-Beacon_1\n[printer]\n")
        await self.kp.boards.search(self.a, dict(interface="can0"))
        board, = ((await self.kp.boards.refresh())["items"])
        self.assertEqual(board["used_by"], [self.a.name])

    @gen_test
    async def test_katapult(self):
        await self.connect()
        boards = self.kp.boards
        self.usb("0483:df11")
        dfu = self.tools() / "dfu-util"
        dfu.write_text('#!/bin/sh\necho "dfu $@" >> "$HOME/commands"\nrm "$HOME/sys/bus/usb/devices/1-1/idVendor"\n')
        body = dict(key="dfu-123", name="tool", type="ebb12", action="katapult",
                    settings=dict(connection="can", speed=500000))
        source = self.root / "katapult"
        self.kp.catalog.items["katapult"] = {}
        with patch.object(Jobs, "_exec", REAL_EXEC), patch.object(Jobs, "_clone", return_value=(source, True)):
            source.mkdir()
            await self.finish(await boards.firmware(self.a, body))
        text = (self.root / "commands").read_text()
        for line in ("CONFIG_STM32_APP_START_2000=y", "CONFIG_STM32_MMENU_CANBUS_PB0_PB1=y",
                     "CONFIG_CANBUS_FREQUENCY=500000", "0x8000000:mass-erase:force:leave", "/katapult.bin"):
            self.assertIn(line, text)
        self.assertNotIn("FLASH_START", text)
        path = self.serial("Klipper_stm32g0b1xx_1")
        key, = (b["key"] for b in (await boards.refresh(force=True))["items"] if b["path"] == str(path))
        with self.assertRaisesRegex(UserError, "board_mode"):       # only an empty chip in flash mode
            await boards.firmware(self.a, dict(body, key=key))

    @gen_test
    async def test_before_flash(self):
        await self.connect()
        boards = self.kp.boards
        self.tools()
        body = dict(key="dfu-123", name="tool", type="ebb12")
        for change in ("print", "gone", "two"):
            folder = self.usb("0483:df11")
            calls = []

            async def build(jobs, job, argv, cwd):
                calls.append(argv[0])
                if len(calls) == 2:
                    if change == "print":
                        self.machines[1].printing = "printing"
                    elif change == "gone":
                        (folder / "idVendor").unlink()
                    else:
                        self.usb("0483:df11", "567", "1-2")
                return 0

            with patch.object(Jobs, "_exec", build):
                await self.finish(await boards.firmware(self.a, body), "failed")
            self.assertEqual(calls, ["make", "make"])
            self.machines[1].printing = "standby"

    @gen_test
    async def test_shared_lifetime(self):
        await self.connect()
        a, b = self.a, self.b
        link = self.extras / "demo.py"
        job = await a.jobs.install(["test"], {}, set())
        with self.assertRaisesRegex(UserError, "job_running"):
            await b.jobs.install(["test"], {}, set())
        await self.finish(job)
        self.assertTrue(link.is_symlink())
        self.assertFalse(b.host.installed(b.catalog, b.configs))
        self.assertEqual(self.machines[1].restarts, ["klipper-b"])
        self.machines[0].printing = "printing"
        await self.finish(await b.jobs.install(["test"], {}, set()))
        self.assertEqual(self.machines[0].restarts, ["klipper-a"])
        for printer in (a, b):
            self.assertTrue((printer.configs.folder / "test.cfg").exists())
            self.assertTrue((printer.configs.dir / "demo.cfg").is_symlink())
        self.machines[0].printing = "standby"
        await self.finish(await a.jobs.remove("test"))
        self.assertFalse((a.configs.dir / "demo.cfg").is_symlink())
        self.assertTrue((b.configs.dir / "demo.cfg").exists())
        self.assertTrue(link.exists())
        self.machines[0].printing = "paused"
        with self.assertRaisesRegex(UserError, "printer_busy"):
            await b.jobs.remove("test")
        self.machines[0].printing = "standby"
        await self.finish(await b.jobs.remove("test"))
        self.assertFalse(link.is_symlink())
        self.assertFalse(self.clone.exists())
        self.assertEqual(json.loads(self.kp.shared_path.read_text()), {})
        self.assertEqual(self.machines[0].restarts, ["klipper-a"] * 3)

    @gen_test
    async def test_track_updates(self):
        await self.connect()
        a, entry, m = self.a, self.kp.catalog.items["test"], self.machines[0]
        path, main = a.configs.folder / "test.conf", a.configs.dir / "moonraker.conf"
        main.write_text("[server]\n" + "# long\n" * 400000)              # too large for a backup
        long = main.read_text()
        with self.assertRaisesRegex(UserError, "cannot_track"):
            await a.jobs.track("test")
        entry["update_manager"] = "[update_manager Test]\ntype: git_repo\norigin: https://github.com/example/test.git"
        subprocess.run(["git", "init", "-q", "-b", "dev", str(self.clone)], check=True)
        git = ["git", "-C", str(self.clone), "-c", "user.name=t", "-c", "user.email=t@t"]
        subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", "x"], check=True)
        subprocess.run([*git, "remote", "add", "origin", "https://github.com/me/test"], check=True)
        self.assertEqual(a.untracked(), {"test": self.clone})
        m.warnings = ["[update_manager]: Failed to load extension Test: <b>no such path</b>"]
        job = await a.jobs.track("test")
        await self.finish(job, "rolled_back")
        self.assertIn("no such path", job.message)
        self.assertFalse(path.exists())
        self.assertEqual(main.read_text(), long)
        self.assertEqual(m.restarts, ["moonraker", "moonraker"])
        m.warnings, m.watched = [], ["Test"]
        a.configs.put_moonraker("test", "[demo]\nkept: yes")
        await self.finish(await a.jobs.track("test"))
        self.assertIn("[demo]\nkept: yes\n\n[update_manager Test]", path.read_text())
        self.assertIn("origin: https://github.com/me/test\nprimary_branch: dev", path.read_text())
        self.assertEqual(a.untracked(), {})
        with self.assertRaisesRegex(UserError, "cannot_track"):
            await a.jobs.track("test")

    async def updatable(self, name="test", managed=()):
        """An add-on linked into Klipper, one commit behind its project, and a Moonraker that can update it."""
        await self.connect()
        m, project, folder = self.machines[0], self.root / "project", self.clone
        git = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-C"]
        run = lambda *args: subprocess.run([*git, *map(str, args)], check=True, stdout=subprocess.PIPE).stdout.decode().strip()
        head = lambda: run(folder, "rev-parse", "HEAD")
        project.mkdir()
        run(project, "init", "-q", "-b", "main")

        def commit(text):
            (project / "demo.py").write_text(text)
            run(project, "add", "-A")
            run(project, "commit", "-q", "-m", text)
        commit("good 1")
        subprocess.run(["git", "clone", "-q", str(project), str(folder)], check=True)
        (self.extras / "demo.py").symlink_to(folder / "demo.py")
        m.pid, m.words = 1, "bad module"

        def restart():
            m.pid += 1
            m.state, m.message = ("error", m.words) if "bad" in (folder / "demo.py").read_text() else ("ready", "")

        def client(handler, params):
            before = head()
            run(folder, "pull", "-q", "--ff-only")
            handler.write_message({"method": "notify_update_response", "params": [{"message": "Updating Repo..."}]})
            if m.break_after:
                return RuntimeError("pip failed")
            m.back = before
            if "klipper" in managed:
                restart()
            return "ok"

        def rollback(handler, params):
            if not m.back:
                return RuntimeError("Rollback not performed")
            run(folder, "reset", "-q", "--hard", m.back)
            if "klipper" in managed:
                restart()
            return "ok"

        def service(handler, params):
            m.restarts.append(params["service"])
            restart()
            return "ok"
        m.break_after, m.back = False, None
        m.updates = {
            "machine.update.status": lambda *_: {"version_info": {name: {
                "version": head(), "remote_version": run(project, "rev-parse", "HEAD")}, "idle": {"version": "1", "remote_version": "1"}}},
            "server.config": lambda *_: {"config": {"update_manager " + name: {
                "path": str(folder), "managed_services": list(managed)}}},
            "machine.update.client": client, "machine.update.rollback": rollback, "machine.update.refresh": lambda *_: {},
            "machine.services.restart": service}
        for mock in (patch("klippantry.updating.WATCH", .02), patch("klippantry.updating.RETURN", .5)):
            mock.start()
            self.addCleanup(mock.stop)
        return m, commit, head

    @gen_test
    async def test_updates(self):
        """A good update stays; one that Klipper does not start with goes back, code and settings."""
        m, commit, head = await self.updatable()
        other, start = self.machines[1], lambda **how: updating.start(self.a, **how)
        config = self.a.configs.dir / "printer.cfg"
        with self.assertRaisesRegex(UserError, "bad_request"):
            await start()                       # nothing waits
        first = head()
        commit("good 2")
        job = await start()
        await self.finish(job)
        good = head()
        self.assertNotEqual(first, good)
        self.assertEqual((job.title, job.advice, job.message), ("test", [], None))
        self.assertIn(b"Updating Repo...", bytes(job.stream.buffer))
        # The add-on's section names no service, yet Klipper has to load the new code. The
        # second printer shares it.
        self.assertEqual((m.restarts, other.restarts), (["klipper-a"], ["klipper-b"]))
        self.assertTrue(any("before-update" in b["name"] for b in self.a.configs.list_backups()))
        self.assertEqual(unfinished(self.kp), [])
        commit("bad 3")
        text = config.read_text()
        job = await start(names=["test"])
        await self.finish(job, "rolled_back")
        self.assertEqual((head(), m.state, config.read_text()), (good, "ready", text))
        self.assertIn("test: A: bad module", job.message)
        self.assertEqual((job.advice, job.undone, unfinished(self.kp)), ([], True, []))
        # Moonraker stopped half-way and does not know where it was.
        m.break_after, m.back = True, None
        job = await start(names=["test"])
        await self.finish(job, "rolled_back")
        self.assertIn("pip failed", job.message)
        self.assertEqual((head(), m.state), (good, "ready"))
        # Files changed by hand in the meantime are not thrown away.
        client = m.updates["machine.update.client"]

        def edited(*args):
            answer = client(*args)
            (self.clone / "demo.py").write_text("good, mine")
            return answer
        m.updates["machine.update.client"] = edited
        job = await start(names=["test"])
        await self.finish(job, "failed")
        self.assertEqual((self.clone / "demo.py").read_text(), "good, mine")
        ours = [r["id"] for r in unfinished(self.kp)]
        self.assertEqual(ours, [job.id])

    @gen_test
    async def test_update_needs_firmware(self):
        m, commit, head = await self.updatable(managed=["klipper"])
        self.machines[1].pid, self.b.host.klipper = 1, self.root / "other"
        first = head()
        commit("bad 2")
        m.words = "MCU Protocol error\nThis is frequently caused by running an older version of the\nfirmware on the MCU(s)."
        job = await updating.start(self.a, ["test"])
        await self.finish(job, "rolled_back")
        self.assertEqual((job.advice, job.part, head(), m.state), (["flash"], "test", first, "ready"))
        self.assertEqual(self.machines[1].restarts, [])
        m.restarts.clear()
        job = await updating.start(self.a, ["test"], keep=True)
        await self.finish(job)
        self.assertEqual(job.advice, ["flash"])
        self.assertIn("Protocol error", job.message)
        self.assertNotEqual(head(), first)
        self.assertEqual(m.restarts, [])        # Moonraker had restarted it already
        # Moonraker did not wait for a slow restart: the update is good all the same.
        m.back, m.words = first, "bad module"
        rollback = m.updates["machine.update.rollback"]
        m.updates["machine.update.rollback"] = lambda *args: rollback(*args) and RuntimeError(
            "Error running shell command: 'sudo systemctl restart klipper'")
        job = await updating.start(self.a, ["test"], back=True)
        await self.finish(job)
        self.assertEqual((head(), m.state), (first, "ready"))
        m.updates["machine.update.rollback"] = rollback
        m.words = "MCU Protocol error"
        await self.finish(await updating.start(self.a, ["test"], keep=True))
        # The way back is an update like any other.
        m.back = first
        job = await updating.start(self.a, ["test"], back=True)
        await self.finish(job)
        self.assertEqual((head(), m.state), (first, "ready"))

    @gen_test
    async def test_update_services(self):
        """A program that ends again and again after its update is no success."""
        m, commit, head = await self.updatable(managed=["Screen"])
        first, count = head(), iter(range(100))
        commit("good 2")
        with patch.object(updating, "service", lambda unit: ("active", "0" if head() == first else next(count))):
            job = await updating.start(self.a, ["test"])
            await self.finish(job, "rolled_back")
        self.assertIn("Screen does not keep running", job.message)
        self.assertEqual(head(), first)
        # Put back by us and not by Moonraker, it has to be started again, too.
        m.break_after, m.back, m.restarts = True, None, []
        with patch.object(updating, "service", lambda unit: ("active", "0")):
            await self.finish(await updating.start(self.a, ["test"]), "rolled_back")
            self.assertIn("Screen", m.restarts)
            m.break_after = False
            await self.finish(await updating.start(self.a, ["test"]))
        self.assertNotEqual(head(), first)

    @gen_test
    async def test_update_adapts_the_settings(self):
        """A new version renames an option: ours changes with it, and changes back with it."""
        m, commit, head = await self.updatable()
        books, step = self.kp.books, {
            "id": "test-1", "when": {"file": "demo.py", "has": "new_name"}, "what": "It has a new name.",
            "section": "demo", "option": "old_name", "to": ["new_name"]}
        books.items = [{"part": "test", "repos": [], "migrations": [step], "notes": {"file": "NEWS", "entry": "^\\d+:"},
                        "before": [{"text": "Look.", "since": {"file": "demo.py", "has": "new_name"}}],
                        "after": [{"text": "Always."}, {"text": "Flash.", "changed": ["demo.py"]},
                                  {"text": "Never.", "changed": ["firmware"]}, {"text": "Link.", "added": ["extra"]}],
                        "trouble": [{"match": "bad module", "text": "Try this."}]}]
        ours, theirs = (p.configs.dir / "printer.cfg" for p in (self.a, self.b))
        text = "[demo]\nold_name: 5  # mine\n" + ours.read_text()
        ours.write_text(text)
        first = head()
        (self.root / "project/NEWS").write_text("1: Old.\n")
        commit("good 2")
        subprocess.run(["git", "-C", str(self.clone), "pull", "-q"], check=True)
        first = head()
        (self.root / "project/extra").touch()
        (self.root / "project/NEWS").write_text("1: Old.\n\n2: `old_name` is\n[now](x.md) `new_name`.\n\n3: Else.\n")
        commit("good new_name")
        subprocess.run(["git", "-C", str(self.clone), "fetch", "-q"], check=True)
        status = m.updates["machine.update.status"]

        def full(*args):
            answer = status(*args)
            answer["version_info"]["test"].update(current_hash=head(), remote_hash=answer["version_info"]["test"]["remote_version"])
            return answer
        m.updates["machine.update.status"] = full
        seen = (await updating.preview(self.a, ["test"]))["parts"][0]
        self.assertEqual([(c["printer"], c["file"], c["line"], c["old"], c["new"]) for c in seen["changes"]],
                         [("A", "printer.cfg", 2, "old_name: 5  # mine", "new_name: 5  # mine")])
        self.assertEqual(seen["before"], [{"text": "Look."}])
        self.assertEqual([(n["ours"], n["text"][:2]) for n in seen["notes"]], [(True, "2:"), (False, "3:")])
        self.assertEqual(seen["notes"][0]["text"], "2: old_name is now new_name.")
        self.assertEqual(ours.read_text(), text)
        other = theirs.read_text()
        # What the other printer reads as well is left to a person.
        shared = self.root / "shared.cfg"
        shared.write_text("[demo two]\nold_name: 1\n")
        step["section"] = "demo.*"
        for file in (ours, theirs):
            file.write_text("[include %s]\n" % shared + file.read_text())
        seen = (await updating.preview(self.a, ["test"]))["parts"][0]
        self.assertEqual([[c["section"] for c in seen[k]] for k in ("changes", "by_hand")], [["demo"], ["demo two"] * 2])
        ours.write_text(text)
        theirs.write_text(other)
        # Git that fails does not look like an old version.
        with patch("klippantry.migrations.git", return_value=None):
            seen = (await updating.preview(self.a, ["test"]))["parts"][0]
            self.assertIn("cannot read", seen["unknown"])
            job = await updating.start(self.a, ["test"])
            await self.finish(job, "rolled_back")
        self.assertEqual((head(), ours.read_text()), (first, text))
        job = await updating.start(self.a, ["test"])
        await self.finish(job)
        self.assertEqual((ours.read_text(), theirs.read_text()), (text.replace("old_name", "new_name"), other))
        self.assertIn("+ new_name: 5", job.result)
        self.assertEqual([s["text"] for s in job.after], ["Always.", "Flash.", "Link."])
        self.assertEqual((job.after[0]["part"], job.help), ("test", []))
        self.assertEqual((await updating.preview(self.a, ["test"]))["parts"], [])
        # A value set in the meantime stays when the version goes back.
        ours.write_text(ours.read_text().replace("5  #", "6  #"))
        job = await updating.start(self.a, ["test"], back=True)
        await self.finish(job)
        self.assertEqual((head(), ours.read_text()), (first, text.replace("5  #", "6  #")))
        self.assertEqual([s["text"] for s in job.after], ["Always.", "Flash."])
        self.assertEqual(json.loads((self.a.data / "migrations.json").read_text()), [])
        # What does not work goes back as a whole.
        text = ours.read_text()
        commit("bad new_name")
        job = await updating.start(self.a, ["test"])
        await self.finish(job, "rolled_back")
        self.assertEqual((job.after, job.help), ([], [{"text": "Try this."}]))
        self.assertEqual((head(), ours.read_text()), (first, text))
        self.assertEqual(json.loads((self.a.data / "migrations.json").read_text()), [])

    @gen_test
    async def test_update_leaves_alone(self):
        """Own files, waiting results, a stop, and a Klipper that packages have broken."""
        m, commit, head = await self.updatable()
        first = head()
        commit("good 2")
        job = await updating.start(self.a, ["test"])
        self.a.jobs.cancel(job)
        await self.finish(job, "failed")
        self.assertEqual((job.message, head(), m.restarts), ("test: Cancelled.", first, []))
        await self.finish(await updating.start(self.a, ["test"]))
        self.assertEqual(len(self.b.configs.list_backups()), 1)
        second = head()
        (self.clone / "demo.py").write_text("good, mine")
        job = await updating.start(self.a, ["test"], back=True)
        await self.finish(job, "rolled_back")
        self.assertIn("changed by hand, so it is left alone: demo.py", job.message)
        self.assertEqual((head(), (self.clone / "demo.py").read_text()), (second, "good, mine"))
        self.assertEqual(updating.edits(self.clone), ["demo.py"])
        (self.clone / "own.txt").touch()
        self.assertEqual(updating.edits(self.clone, first), ["demo.py"])

        def system(*_):
            m.state, m.message = "shutdown", "Timer too close"
            return "ok"
        status = m.updates["machine.update.status"]
        m.updates.update({"machine.update.system": system, "machine.update.status": lambda *a: {
            "version_info": dict(status(*a)["version_info"], system={"package_count": 1})}})
        m.fail, m.message = False, ""
        job = await updating.start(self.a, ["system"])
        await self.finish(job, "failed")
        self.assertIn("Timer too close", job.message)
        self.b.moonraker.status["configfile"] = {"save_config_pending": True}
        self.assertEqual(updating.pending(self.a), ["B"])

    @gen_test
    async def test_update_of_several(self):
        """In order, and it stops at the first that fails; packages are not called undone."""
        m, commit, head = await self.updatable()
        commit("good 2")
        status = m.updates["machine.update.status"]
        m.packages = 3

        def more(*args):
            known = status(*args)["version_info"]
            return {"version_info": dict(known, system={"package_count": m.packages}, Klippantry={"version": "1", "remote_version": "2"})}

        def system(*_):
            m.packages = 0
            return RuntimeError("apt failed") if m.bad else "ok"
        m.updates.update({"machine.update.status": more, "machine.update.system": system})
        m.bad = True
        job = await updating.start(self.a)
        await self.finish(job, "failed")
        self.assertEqual(job.title, "system, test, Klippantry")
        self.assertIn("system: apt failed\nNot started: test, Klippantry", job.message)
        self.assertEqual(unfinished(self.kp), [])
        m.bad, m.packages = False, 3
        client = m.updates["machine.update.client"]
        m.updates["machine.update.client"] = lambda h, p: client(h, p) if p["name"] == "test" else RuntimeError("no line")
        job = await updating.start(self.a)
        await self.finish(job, "rolled_back")
        self.assertIn("Klippantry: no line\nUpdated before it: system, test", job.message)
        m.updates["machine.update.status"] = lambda *_: {"busy": True, "version_info": {}}
        with self.assertRaisesRegex(UserError, "update_running"):
            await updating.start(self.a)

    @gen_test
    async def test_own_update(self):
        """Moonraker restarts us in the middle. The next start finds out how it went."""
        m, commit, head = await self.updatable()
        first = head()
        commit("good 2")
        with patch.object(updating, "ROOT", self.clone), patch("klippantry.jobs.ROOT", self.clone):
            wait = asyncio.Event()
            with patch.object(updating, "_call", lambda *_: wait.wait()):
                job = await updating.start(self.a, ["test"])
                while not (unfinished(self.kp) and unfinished(self.kp)[0].get("replaces")):
                    await asyncio.sleep(.005)
            self.assertEqual(unfinished(self.kp)[0]["replaces"], first)
            record = self.kp.unfinished.read_text()
            half = json.loads(record)
            half[0]["undoing"] = True
            for moved, state in ((False, "rolled_back"), (True, "done")):
                if moved:
                    subprocess.run(["git", "-C", str(self.clone), "pull", "-q"], check=True)
                self.kp.unfinished.write_text(record)
                self.kp.jobs.items.clear()
                Jobs.interrupted(self.kp)
                now = self.kp.jobs.items[0]
                self.assertEqual((now.id, now.state, now.advice), (job.id, state, ["reload"]))
                self.assertEqual(unfinished(self.kp), [])
            # The undo did not get through: no success, however often we start.
            self.kp.unfinished.write_text(json.dumps(half))
            self.kp.jobs.items.clear()
            Jobs.interrupted(self.kp)
            self.assertEqual((self.kp.jobs.items[0].state, self.kp.jobs.items[0].interrupted), ("failed", True))
            self.assertEqual(len(unfinished(self.kp)), 1)

    @gen_test
    async def test_settings_job(self):
        """A setting that Klipper refuses comes back; waiting results are named; the paper test locks the rest."""
        await self.connect()
        a, m = self.a, self.machines[0]
        main = a.configs.dir / "printer.cfg"
        main.write_text("[extruder]\npressure_advance: 0.04\n")
        api = self.get_url("/klippantry/api/")
        reply = await self.http_client.fetch(api + "session", method="POST", headers={"X-Klippantry": "1"}, body=json.dumps(
            dict(action="setup", code=self.kp.auth.data["setup_code"], password="test-1234")))
        headers = {"Cookie": reply.headers["Set-Cookie"].split(";")[0], "X-Klippantry": "1"}

        async def post(path, **body):
            reply = await self.http_client.fetch(api + "p/a/" + path, method="POST", headers=headers,
                                                 body=json.dumps(body), raise_error=False)
            return reply.code, json.loads(reply.body)
        change = dict(section="extruder", values={"pressure_advance": 0.05}, restart=True)
        m.pending = {"probe": {"z_offset": "1.2"}, "extruder": {"pressure_advance": "0.05"}}
        seen = (await post("tune", **change))[1]
        self.assertEqual(seen["lost"], ["probe"])
        self.assertEqual((await post("tune", **change, action="apply", mark=seen["mark"], lost=[]))[0], 409)
        self.assertIn("0.04", main.read_text())
        for fail, state, value in (("Option 'x' is not valid", "rolled_back", "0.04"), (False, "done", "0.05")):
            m.fail, m.restarts = fail, []
            job = (await post("tune", **change, action="apply", mark=seen["mark"], lost=["probe"]))[1]["job"]
            await self.finish(a.jobs.get(job["id"]), state)
            self.assertEqual(main.read_text(), "[extruder]\npressure_advance: %s\n" % value)
            self.assertEqual(m.restarts, ["klipper-a"] * (2 if fail else 1))
        m.probing = True
        self.assertEqual((await post("gcode", script="G28"))[1]["error"], "manual_probe")
        self.assertEqual((await post("gcode", script="testz Z=-0.1"))[0], 200)
        m.probing = False
        self.assertEqual((await post("gcode", script="G28"))[0], 200)

    @gen_test
    async def test_busy_and_rollback(self):
        await self.connect()
        self.machines[1].printing = "printing"
        with self.assertRaises(UserError) as caught:
            await self.a.jobs.install(["test"], {}, set())
        self.assertEqual(caught.exception.code, "printer_busy")
        self.assertEqual(caught.exception.info, {"name": "B"})
        self.assertFalse(self.clone.exists())
        self.machines[1].printing = "standby"
        self.machines[1].fail = True
        await self.finish(await self.a.jobs.install(["test"], {}, set()), "rolled_back")
        self.assertFalse(self.clone.exists())
        self.assertFalse((self.extras / "demo.py").is_symlink())
        self.assertFalse(self.a.installed_state)
        self.assertFalse(self.kp.shared)
        self.assertEqual((self.a.configs.dir / "printer.cfg").read_text(), "[printer]\n")
        for m in self.machines:
            self.assertEqual(m.state, "ready")
            self.assertEqual(len(m.restarts), 2)

    @gen_test
    async def test_not_ready_before(self):
        await self.connect()
        off = self.machines[1]
        off.state, off.stuck = "error", True
        off.message = off.usual = "no mcu\nmore"
        # A new problem is still a reason to undo everything.
        off.fail = True
        await self.finish(await self.a.jobs.install(["test"], {}, set()), "rolled_back")
        self.assertFalse(self.clone.exists())
        # The old problem is reported, not blamed on the add-on.
        job = await self.a.jobs.install(["test"], {}, set())
        await self.finish(job)
        self.assertIn("no mcu", job.message)
        self.assertIn("klipper-b", off.restarts)

    @gen_test
    async def test_lost_klipper_is_not_idle(self):
        await self.connect()
        self.machines[0].state = "disconnected"
        with self.assertRaisesRegex(UserError, "printer_unknown"):
            await self.a.need_idle()
        self.machines[0].service = "inactive"
        await self.a.need_idle()

    @gen_test
    async def test_changed_error_is_new(self):
        await self.connect()
        a = self.machines[0]
        a.state, a.stuck, a.message, a.usual = "error", True, "in printer.cfg\nold", "in printer.cfg\nnew"
        job = await self.a.jobs.install(["test"], {}, set())
        await self.finish(job, "failed")    # the undo cannot heal this fake
        self.assertFalse(self.clone.exists())

    @gen_test
    async def test_foreign_files_stay(self):
        await self.connect()
        path = self.a.configs.folder / "test.cfg"
        path.parent.mkdir()
        path.write_text("[mine]\n")
        await self.finish(await self.a.jobs.install(["test"], {}, set()), "rolled_back")
        self.assertEqual(path.read_text(), "[mine]\n")
        await self.finish(await self.a.jobs.install(["test"], {}, {"test"}))
        await self.finish(await self.a.jobs.remove("test"))
        self.assertEqual(path.read_text(), "[mine]\n")

    @gen_test
    async def test_blanks_do_not_block_configured(self):
        await self.connect()
        self.kp.catalog["test"]["printer_cfg"] = "[demo]\npin: <pin>"
        with self.assertRaisesRegex(UserError, "config_has_blanks"):
            await self.a.jobs.install(["test"], {}, set())
        (self.a.configs.dir / "printer.cfg").write_text("[printer]\n[demo]\npin: PA1\n")
        await self.finish(await self.a.jobs.install(["test"], {}, set()))
        self.assertFalse((self.a.configs.folder / "test.cfg").exists())

    def test_unknown_folder_runs_nothing(self):
        self.kp.catalog["test"]["install"]["uninstall"] = "uninstall.sh"
        self.clone.mkdir()
        (self.clone / "uninstall.sh").touch()
        self.assertFalse(self.a.jobs.removal_plan("test")["automatic"])

    def test_restore_brings_links_back(self):
        configs = self.a.configs
        target = self.root / "timelapse.cfg"
        target.write_text("[demo]\n")
        link, dead = configs.dir / "addons/timelapse.cfg", configs.dir / "dead.cfg"
        link.parent.mkdir()
        link.symlink_to(target)
        dead.symlink_to(self.root / "gone.cfg")
        name = configs.backup("test")
        link.unlink(), link.parent.rmdir(), dead.unlink()
        self.assertEqual(configs.restore(name), ["addons/timelapse.cfg"])
        self.assertEqual(link.resolve(), target.resolve())
        self.assertFalse(dead.is_symlink())

    @gen_test
    async def test_delete_backups(self):
        await self.connect()
        api = self.get_url("/klippantry/api/")
        reply = await self.http_client.fetch(api + "session", method="POST",
            headers={"X-Klippantry": "1"}, body=json.dumps(dict(
                action="setup", code=self.kp.auth.data["setup_code"], password="test-1234")))
        headers = {"X-Klippantry": "1", "Cookie": reply.headers["Set-Cookie"].split(";")[0]}

        async def delete(names):
            reply = await self.http_client.fetch(
                api + "p/a/backups", method="POST", headers=headers, raise_error=False,
                body=json.dumps(dict(action="delete", names=names)))
            return reply.code, json.loads(reply.body)
        configs = self.a.configs
        kept, gone, needed = (configs.backup("before-install", title=t) for t in ("Demo", "", "Other"))
        self.assertEqual({b["name"]: b["title"] for b in configs.list_backups()},
                         {kept: "Demo", gone: "", needed: "Other"})
        self.assertNotIn(".klippantry-about.json", configs.restore(kept))
        self.kp.unfinished.write_text(json.dumps([dict(
            id="1", printer="a", kind="install", title="x", date=1, backup=needed, others=[])]))
        status, reply = await delete([gone, needed, "../a"])
        self.assertEqual((status, reply["deleted"]), (200, [gone]))
        self.assertEqual({b["name"] for b in configs.list_backups()}, {kept, needed})
        for names, wanted in (([needed], 409), ([gone], 404), (["..", ""], 404), ("x", 400), ([[]], 400)):
            self.assertEqual((await delete(names))[0], wanted)
        self.assertTrue((configs.dir / "printer.cfg").exists())

    def test_automatic_backup(self):
        configs = self.a.configs
        cfg = configs.dir / "printer.cfg"
        first = configs.backup_changed()
        self.assertRegex(first, "-auto$")
        cfg.write_text(cfg.read_text() + "# x\n")
        self.assertIsNone(configs.backup_changed(), "not twice a day")
        day = patch("klippantry.configs.time.time", return_value=time.time() + 90000)
        with day:
            second = configs.backup_changed()
        self.assertRegex(second, "-auto(-2)?$")
        (configs.dir / "printer-20261224_174215.cfg").write_text("[x]\n")
        with day:
            self.assertIsNone(configs.backup_changed(), "nothing new")
        # Automatic ones never push out those before a change.
        kept = configs.backup("before-install")
        with patch("klippantry.configs.KEEP_BACKUPS", 2):
            for _ in range(3):
                configs.backup("auto")
        names = [b["name"] for b in configs.list_backups()]
        self.assertIn(kept, names)
        self.assertEqual(len(names), 3)

    def test_restore_stays_inside(self):
        configs = self.a.configs
        outside = configs.dir.parent / "outside"
        (configs.dir / "parts").mkdir()
        outside.mkdir()
        (configs.dir / "parts/hot.cfg").write_text("[a]\n")
        name = configs.backup("manual")
        (configs.dir / "parts/hot.cfg").unlink()
        (configs.dir / "parts").rmdir()
        (configs.dir / "parts").symlink_to(outside)
        (outside / "hot.cfg").write_text("[other]\n")
        self.assertEqual(configs.differences(name), [])
        self.assertEqual(configs.restore(name, "parts/hot.cfg"), [])
        self.assertEqual((outside / "hot.cfg").read_text(), "[other]\n")

    def test_restore_shows_outside_files(self):
        """An include that comes back brings its old contents, and the page says so before."""
        configs = self.a.configs
        heat, main = configs.dir.parent / "heat.cfg", configs.dir / "printer.cfg"
        plain = main.read_text()
        heat.write_text("[h]\nx: 1\n")
        main.write_text("[include %s]\n" % heat + plain)
        name = configs.backup("manual")
        configs.keep_includes(name, [heat])
        main.write_text(plain)
        heat.write_text("[h]\nx: 2\n")
        self.assertEqual([d["file"] for d in configs.differences(name)], sorted(["printer.cfg", str(heat)]))
        plan = configs.restore_plan(name)
        heat.write_text("[h]\nx: 3\n")
        with self.assertRaises(UserError):
            configs.carry_out(plan)
        self.assertEqual(main.read_text(), plain, "all or nothing")
        configs.restore(name)
        self.assertEqual(heat.read_text(), "[h]\nx: 1\n")

    def test_restore_main_link(self):
        """The link comes back, and what it shows counts as changed, not as new."""
        configs = self.a.configs
        main, real = configs.dir / "printer.cfg", configs.dir.parent / "real.cfg"
        main.replace(real)
        main.symlink_to(real)
        name, text = configs.backup("manual"), real.read_text()
        main.unlink()
        real.write_text("[other]\n")
        plan = configs.restore_plan(name)
        self.assertEqual([(i["path"].resolve(), i["old"]) for i in plan if i["new"] is not None], [(real.resolve(), b"[other]\n")])
        configs.carry_out(plan)
        self.assertTrue(main.is_symlink())
        self.assertEqual(real.read_text(), text)
        # The link leads to another one, and that to somebody else's file.
        other = configs.dir.parent / "other.cfg"
        other.write_text("[other]\n")
        real.unlink()
        real.symlink_to(other)
        self.assertEqual(configs.restore(name), [])
        self.assertEqual(configs.unrestored(name), ["printer.cfg"])
        self.assertEqual(other.read_text(), "[other]\n")

    def test_restore_missing_parts(self):
        configs = self.a.configs
        heat, tool, main = configs.dir.parent / "heat.cfg", configs.dir / "parts/tool.cfg", configs.dir / "printer.cfg"
        tool.parent.mkdir()
        heat.write_text("[h]\nx: 1\n")
        tool.write_text("[include %s]\n" % heat)
        tool.chmod(0o600)
        main.write_text("[include parts/*.cfg]\n" + main.read_text())
        name = configs.backup("manual")
        configs.keep_includes(name, [heat])
        tool.unlink()
        heat.write_text("[h]\nx: 2\n")
        self.assertEqual(sorted(configs.restore(name)), sorted([str(heat), "parts/tool.cfg"]))
        self.assertEqual(heat.read_text(), "[h]\nx: 1\n")
        self.assertEqual(tool.stat().st_mode & 0o777, 0o600)
        self.assertEqual(configs.unrestored(name), [])

    def test_compare_is_quick(self):
        old = ["# same"] * 30000
        start = time.time()
        self.assertEqual([x[0] + x[3] for x in difference(old, old[:9] + ["y"] + old[10:]) if x and x[0] != " "],
                         ["+y", "-# same"])
        self.assertLess(time.time() - start, 2)

    @gen_test
    async def test_restore_with_two_printers(self):
        await self.connect()
        api = self.get_url("/klippantry/api/")
        reply = await self.http_client.fetch(api + "session", method="POST",
            headers={"X-Klippantry": "1"}, body=json.dumps(dict(
                action="setup", code=self.kp.auth.data["setup_code"], password="test-1234")))
        headers = {"X-Klippantry": "1", "Cookie": reply.headers["Set-Cookie"].split(";")[0]}
        configs = self.a.configs
        (configs.dir / "extra.cfg").write_text("[x]\n")
        name = configs.backup("manual")
        (configs.dir / "extra.cfg").write_text("[y]\n")
        for body, status in (({"file": ""}, 400), ({"file": "nothing.cfg"}, 400), ({"file": "extra.cfg"}, 200)):
            reply = await self.http_client.fetch(
                api + "p/a/backups", method="POST", headers=headers, raise_error=False,
                body=json.dumps({"action": "restore", "name": name, **body}))
            self.assertEqual(reply.code, status, reply.body)
            answer = json.loads(reply.body)
        self.assertEqual(answer["changed"], ["extra.cfg"])
        self.assertEqual((configs.backup_dir / answer["safety"] / "extra.cfg").read_text(), "[y]\n")

    def test_compare_backup(self):
        configs = self.a.configs
        cfg, other = configs.dir / "printer.cfg", configs.dir / "macros.cfg"
        cfg.write_text("[printer]\n" + "".join("a%d: 1\n" % i for i in range(20)))
        other.write_text("[gcode_macro A]\n")
        name = configs.backup("manual")
        self.assertEqual(configs.differences(name), [])
        before = cfg.read_text()
        cfg.write_text(before.replace("a3: 1", "a3: 2").replace("a17: 1\n", ""))
        other.unlink()
        for new in ("mine.cfg", "printer-20261224_174215.cfg"):
            (configs.dir / new).write_text("[mine]\n")
        configs.put_klipper("demo", "[demo]")
        found = {d["file"]: d for d in configs.differences(name)}
        self.assertEqual({k: d["state"] for k, d in found.items()}, {
            "printer.cfg": "changed", "macros.cfg": "gone", "mine.cfg": "new",
            "klippantry/demo.cfg": "ours"})
        lines = found["printer.cfg"]["lines"]
        self.assertEqual([x[3] for x in lines if x and x[0] == "-"], ["a3: 1", "a17: 1"])
        self.assertEqual([x[3] for x in lines if x and x[0] == "+"], ["[include klippantry/*.cfg]", "a3: 2"])
        self.assertIn(None, lines)
        self.assertEqual(configs.restore(name, "macros.cfg"), ["macros.cfg"])
        self.assertNotEqual(cfg.read_text(), before)
        self.assertTrue((configs.dir / "klippantry/demo.cfg").exists())
        self.assertEqual(configs.restore(name, "klippantry/demo.cfg"), ["klippantry/demo.cfg"])
        self.assertEqual(configs.restore(name, "printer.cfg"), ["printer.cfg"])
        self.assertEqual(cfg.read_text(), before)
        self.assertEqual([d["file"] for d in configs.differences(name)], ["mine.cfg"])
        with self.assertRaises(UserError):
            configs.restore(name, "../printer.cfg")
        with self.assertRaisesRegex(UserError, "no_such_backup"):
            configs.differences("../x")

    @gen_test
    async def test_own_section_stays(self):
        await self.connect()
        cfg = self.a.configs.dir / "printer.cfg"
        cfg.write_text("[printer]\n[demo]\n")
        await self.finish(await self.a.jobs.install(["test"], {}, set()))
        await self.finish(await self.a.jobs.remove("test"))
        self.assertIn("[demo]", cfg.read_text())
        # Written after the installation: it needs the add-on.
        cfg.write_text("[printer]\n")
        await self.finish(await self.a.jobs.install(["test"], {}, {"test"}))
        cfg.write_text("[printer]\n[demo]\n")
        with self.assertRaisesRegex(UserError, "removal_blocked"):
            await self.a.jobs.remove("test")

    @gen_test
    async def test_dead_update_entry(self):
        await self.connect()
        await self.finish(await self.a.jobs.install(["test"], {}, set()))
        conf = self.b.configs.dir / "moonraker.conf"
        rest = "[server]\nport: 7126\n\n%s# About other\n[update_manager other]\npath: ~/other\n"
        entry = "[update_manager test]\ntype: git_repo\npath: %s\n\n" % self.clone
        conf.write_text(rest % entry)
        self.machines[1].fail = True
        await self.finish(await self.a.jobs.remove("test"), "rolled_back")
        self.assertEqual(conf.read_text(), rest % entry)
        await self.finish(await self.a.jobs.remove("test"))
        self.assertEqual(conf.read_text(), rest % "")
        self.assertIn("moonraker", self.machines[1].restarts)

    @gen_test
    async def test_removal_rollback(self):
        await self.connect()
        await self.finish(await self.a.jobs.install(["test"], {}, set()))
        self.machines[1].fail = True
        await self.finish(await self.a.jobs.remove("test"), "rolled_back")
        self.assertTrue((self.extras / "demo.py").exists())
        self.assertTrue((self.a.configs.folder / "test.cfg").exists())
        self.assertTrue((self.a.configs.dir / "demo.cfg").exists())
        loaded = Klippantry(self.args)
        self.assertIn("test", loaded.printers["a"].installed_state)
        self.assertIn("a", loaded.shared["test"]["users"])

    @gen_test
    async def test_shared_moonraker_only(self):
        await self.connect()
        self.b.host.klipper = self.root / "other"
        components = self.root / "moonraker/moonraker/components"
        components.mkdir(parents=True)
        self.kp.catalog["test"]["install"]["links"] = [
            dict(src="demo.py", dst="moonraker/moonraker/components/test.py")]
        self.machines[1].printing = "printing"
        with self.assertRaisesRegex(UserError, "printer_busy"):
            await self.a.jobs.install(["test"], {}, set())
        self.machines[1].printing = "standby"
        await self.finish(await self.a.jobs.install(["test"], {}, set()))
        self.assertTrue((components / "test.py").exists())
        self.assertEqual(self.machines[1].restarts, ["moonraker", "klipper-b"])

    @gen_test
    async def test_separate_checkouts(self):
        await self.connect()
        self.b.host.klipper = self.root / "other"
        other = self.b.host.klipper / "klippy/extras/demo.py"
        other.parent.mkdir(parents=True)
        self.machines[1].printing = "printing"
        await self.finish(await self.a.jobs.install(["test"], {}, set()))
        self.machines[1].printing = "standby"
        await self.finish(await self.b.jobs.install(["test"], {}, set()))
        await self.finish(await self.a.jobs.remove("test"))
        self.assertTrue(other.exists())
        self.assertFalse((self.extras / "demo.py").is_symlink())
        await self.finish(await self.b.jobs.remove("test"))
        self.assertFalse(other.is_symlink())

    @gen_test
    async def test_script(self):
        await self.connect()
        install = self.kp.catalog["test"]["install"]
        install.update(method="script", script="install.sh --opt 'two words'",
                       uninstall="install.sh -u")
        calls = []

        def fake_pty(argv, stream, cwd, env, size):
            if argv[1] == "clone":
                self.clone.mkdir()
                for name in ("install.sh", "demo.py", "demo.cfg"):
                    (self.clone / name).touch()
            else:
                calls.append((argv, cwd, env))
                if "-u" not in argv:
                    (self.extras / "demo.py").symlink_to(self.clone / "demo.py")
            future = asyncio.get_running_loop().create_future()
            future.set_result(0)
            return SimpleNamespace(exited=future)

        with patch.object(Jobs, "_exec", REAL_EXEC), patch("klippantry.jobs.Pty", fake_pty):
            for printer in (self.b, self.a):
                await self.finish(await printer.jobs.install(["test"], {}, set()))
            for printer in (self.b, self.a):
                await self.finish(await printer.jobs.remove("test"))
        self.assertEqual(len(calls), 2)
        argv, cwd, env = calls[0]
        self.assertEqual(argv[2:], ["--opt", "two words"])
        self.assertEqual(cwd, str(self.clone))
        self.assertEqual(env["KLIPPER_SERVICE"], "klipper-b")
        self.assertEqual(env["PRINTER_DATA"], str(self.root / "b"))
        self.assertEqual(env["MOONRAKER_SERVICE"], "moonraker_b")
        self.assertEqual(calls[1][2]["KLIPPER_SERVICE"], "klipper-a")

    @gen_test
    async def test_script_rollback(self):
        await self.connect()
        install = self.kp.catalog["test"]["install"]
        install.update(method="script", script="install.sh")
        module = self.extras / "module.py"
        module.write_text("before")
        link = self.extras / "demo.py"

        async def run(*args):
            module.write_text("after")
            link.symlink_to(self.clone / "demo.py")
            (self.a.configs.dir / "new.cfg").write_text("[extra]")
            return 0

        self.machines[1].fail = True
        with patch.object(Jobs, "_script", run):
            await self.finish(await self.a.jobs.install(["test"], {}, set()), "rolled_back")
        self.assertEqual(module.read_text(), "before")
        self.assertFalse(link.is_symlink())
        self.assertFalse((self.a.configs.dir / "new.cfg").exists())

    @gen_test
    async def test_per_printer_config_only(self):
        await self.connect()
        self.machines[1].printing = "printing"
        self.kp.catalog["test"].update(install=dict(method="config-only"),
                                       moonraker_cfg="[component]")
        await self.finish(await self.a.jobs.install(["test"], {}, set()))
        self.assertTrue((self.a.configs.folder / "test.conf").exists())
        self.assertFalse(self.b.configs.folder.exists())
        self.assertFalse(self.kp.shared)
        self.assertFalse(self.machines[1].restarts)

    @gen_test
    async def test_travel(self):
        await self.connect()
        travel = self.a.travel
        with patch("klippantry.motion.RETRY", .005):
            task = asyncio.create_task(travel.run())
            while not travel.data["total"].get("e"):
                await asyncio.sleep(.005)
            self.a.settings_path.write_text('{"travel": false}')
            travel.stop()
            await asyncio.sleep(.05)
            self.assertFalse(travel.running)
            task.cancel()
        total = json.loads((self.a.data / "travel.json").read_text())["total"]
        for axis, way in dict(x=9.071, y=7.071, z=0, a=16.142, b=2, path=12, e=2).items():
            self.assertAlmostEqual(total[axis], way, 2, axis)

    @gen_test
    async def test_usage(self):
        await self.connect()
        start = 1766000000
        one = dict(status="completed", start_time=start, filament_used=1000, print_duration=3600)
        meta = dict(filament_total=2000, filament_weight_total=6)
        self.machines[0].history = [
            dict(one, metadata=dict(meta, filament_type="PLA"))] * 101 + [
            dict(one, status="cancelled", metadata=dict(
                meta, filament_type='["PETG", "PLA", "TPU"]', filament_weights=[4, 2, 0])),
            dict(one, metadata=dict(filament_type="ABS-CF")), dict(one, metadata={}),
            dict(one, status="in_progress", metadata={})]
        months = await self.a.usage.get()
        rows, = months.values()
        self.assertEqual(set(rows), {"PLA", "PETG", "ABS-CF", ""})
        self.assertEqual(rows["PLA"]["prints"], 102)
        self.assertAlmostEqual(rows["PLA"]["g"], 304)
        self.assertAlmostEqual(rows["PETG"]["lost"], 2)
        self.assertAlmostEqual(rows["ABS-CF"]["g"], 2.5, 1)
        self.assertTrue(rows["ABS-CF"]["about"])
        self.assertFalse(rows["PLA"]["about"])
        self.machines[0].history = []
        self.assertIs(await self.a.usage.get(), months)
        self.a.moonraker.emit("history_changed", {})
        self.assertEqual(await self.a.usage.get(), {})

    @gen_test
    async def test_contents(self):
        await self.connect()
        before = await contents(self.a, "test")
        self.assertFalse(before["here"] or before["files"][0]["here"])
        await self.finish(await self.a.jobs.install(["test"], {}, set()))
        found = await contents(self.a, "test")
        self.assertTrue(found["here"])
        self.assertEqual([(f["path"].split("/")[-1], f["here"]) for f in found["files"]],
                         [("demo.py", True), ("demo.cfg", True)])
        self.assertEqual(found["sections"][0]["places"][0]["file"].split("/")[-1], "test.cfg")

    @gen_test
    async def test_live(self):
        await self.connect()
        FakeKlippy.seen = []
        self.kp.auth.setup("127.0.0.1", self.kp.auth.data["setup_code"], "long enough")
        login = await self.http_client.fetch(
            self.get_url("/klippantry/api/session"), method="POST",
            headers={"X-Klippantry": "1"},
            body=json.dumps(dict(action="login", password="long enough")))
        cookie = login.headers["Set-Cookie"].split(";")[0]

        def view(sensor):
            return websocket_connect(HTTPRequest(
                "ws://127.0.0.1:7178/klippantry/api/p/a/live?sensor=" + sensor,
                headers={"Cookie": cookie, "Origin": "http://127.0.0.1:7178"}))
        refused = await view("printer")
        self.assertIsNone(await refused.read_message())
        self.assertEqual(refused.close_code, 4004)
        page = await view("adxl345")
        marks = set()
        while len(marks) < 2:
            marks.add(json.loads(await page.read_message()).get("q"))
            marks.discard(None)
        self.assertEqual(marks, {"toolhead", "accel"})
        self.assertEqual(FakeKlippy.seen[-1]["params"]["sensor"], "adxl345")
        page.close()
        FakeKlippy.seen = []
        page = await view("load_cell%20tool")
        while json.loads(await page.read_message()).get("q") != "force":
            pass
        self.assertEqual([(r["method"], r["params"]["load_cell"]) for r in FakeKlippy.seen],
                         [("load_cell/dump_force", "tool")])
        page.close()
        while self.a.live:
            await asyncio.sleep(.005)

    def test_cli_and_invalid_id(self):
        path = self.data / "printers.json"
        path.unlink()
        self.args.moonraker = "ws://localhost:7125/websocket"
        self.args.klipper = self.root / "klipper"
        self.args.config = self.root / "a/config"
        p = Klippantry(self.args).printers["printer"]
        self.assertEqual(p.moonraker.url, self.args.moonraker)
        self.assertEqual(p.configs.dir, self.args.config)
        self.entries[0]["id"] = "../bad"
        write_json(path, self.entries)
        with self.assertRaises(ValueError):
            Klippantry(self.args)

    def test_migration(self):
        write_json(self.data / "installed.json", {"test": dict(
            folder=str(self.clone), links=["klipper/klippy/extras/demo.py"], installed=123)})
        write_json(self.data / "settings.json", {"color": "blue"})
        for d in ("backups", "measurements"):
            write_json(self.data / d / "old.json", [1])
        for _ in range(2):
            server = Klippantry(self.args)
            a, b = server.printers.values()
            self.assertEqual(a.settings(), {"color": "blue"})
            self.assertEqual(b.settings(), {})
            self.assertEqual(a.installed_state["test"]["installed"], 123)
            self.assertFalse(b.installed_state)
            self.assertEqual(server.shared["test"]["folder"], str(self.clone))
            for d in ("backups", "measurements"):
                self.assertTrue((a.data / d / "old.json").exists())

    def test_public_config(self):
        url = "/klippantry/config.json"
        reply = json.loads(self.fetch(url, headers={
            "X-Forwarded-Host": "pi.local:7177"}).body)
        self.assertEqual(reply["instancesDB"], "json")
        self.assertEqual(reply["instances"][1], dict(hostname="pi.local", port=7177,
                                                    path="/printers/b", name="B"))
        self.kp.printers.pop("b")
        self.assertEqual(json.loads(self.fetch(url).body), dict(
            defaultMode="dark", defaultLocale="en", defaultTheme="klippantry",
            instancesDB="moonraker", instances=[], hostname=None, port=None, path=None))

    def test_login(self):
        api = "/klippantry/api/"
        self.assertEqual(self.fetch(api + "printers").code, 401)
        self.assertEqual(self.fetch(api + "session", method="POST", body="{}").code, 403)
        headers = {"X-Klippantry": "1", "X-Forwarded-Proto": "https", "X-Real-IP": "10.0.0.7"}
        def post(data):
            return self.fetch(api + "session", headers=headers, method="POST",
                              body=json.dumps(data))
        self.assertEqual(post(dict(action="setup", code="bad")).code, 403)
        self.assertIn("10.0.0.7", self.kp.auth.fails)
        self.remote_ip = "192.168.0.2"
        self.assertEqual(post(dict(action="setup", code="bad")).code, 403)
        self.assertIn(self.remote_ip, self.kp.auth.fails)
        self.remote_ip = "127.0.0.1"
        reply = post(dict(action="setup", code=self.kp.auth.data["setup_code"],
                          password="test-pass"))
        cookie = reply.headers["Set-Cookie"]
        self.assertIn("Path=/klippantry", cookie)
        self.assertIn("Secure", cookie)
        headers["Cookie"] = cookie.split(";")[0]
        self.assertEqual(self.fetch(api + "printers", headers=headers).code, 200)
        wrong = self.fetch(api + "p/missing/state", headers=headers)
        self.assertEqual(wrong.code, 404)
        self.assertEqual(json.loads(wrong.body), dict(error="no_such_printer", info={}))
        self.assertEqual(self.fetch(api + "p/a/state", headers=headers).code, 200)
        self.assertEqual(self.fetch(api + "p/a/ask", headers=headers, method="POST",
                                    body='{"method":"server.files.list"}').code, 403)

    @gen_test
    async def test_origin(self):
        api = self.get_url("/klippantry/api/")
        reply = await self.http_client.fetch(api + "session", method="POST",
            headers={"X-Klippantry": "1"}, body=json.dumps(dict(
                action="setup", code=self.kp.auth.data["setup_code"], password="test-1234")))
        headers = {"Origin": "https://pi:7177", "X-Forwarded-Host": "pi:7177", "X-Klippantry": "1",
                   "Cookie": reply.headers["Set-Cookie"].split(";")[0]}
        url = api.replace("http:", "ws:") + "p/a/ws"
        ws = await websocket_connect(HTTPRequest(url, headers=headers))
        self.assertEqual(len(self.kp.sockets), 1)
        self.a.broadcast("ok", 1)
        self.assertEqual(json.loads(await ws.read_message())["data"], 1)
        # A calibration confirmed after somebody else started a print.
        await self.connect()
        self.machines[0].printing = "printing"
        for script, code in (("SAVE_CONFIG", 409), ("DUMP_TMC STEPPER=stepper_x", 200),
                             ("DUMP_TMC STEPPER=x\nRESTART", 409)):
            answer = await self.http_client.fetch(
                api + "p/a/gcode", method="POST", headers=headers, raise_error=False,
                body=json.dumps({"script": script}))
            self.assertEqual(answer.code, code, script)
        # Logging out ends open connections and copied cookies.
        await self.http_client.fetch(api + "session", method="POST", headers=headers,
                                     body='{"action":"logout"}')
        while await ws.read_message() is not None:
            pass
        self.assertEqual(ws.close_code, 4001)
        answer = await self.http_client.fetch(api + "printers", headers=headers, raise_error=False)
        self.assertEqual(answer.code, 401)
        reply = await self.http_client.fetch(
            api + "session", method="POST", headers={"X-Klippantry": "1"},
            body=json.dumps({"action": "login", "password": "test-1234"}))
        headers["Cookie"] = reply.headers["Set-Cookie"].split(";")[0]
        headers["Origin"] = "https://other"
        with self.assertRaises(HTTPClientError):
            await websocket_connect(HTTPRequest(url, headers=headers))

    def test_nginx(self):
        site = render(self.entries, "/srv/kp", cert="/cert", key="/key")
        for text in ("listen [::]:7177 ssl;", "root /srv/kp/web;", "location /printers/b/",
                     "location /websocket", "X-Real-IP $remote_addr", "X-Forwarded-For $remote_addr",
                     "127.0.0.1:8083/", "127.0.0.1:7178/klippantry/config.json",
                     "try_files $uri $uri/ /index.html", "proxy_request_buffering off;",
                     "proxy_pass " + self.entries[1]["moonraker"] + "/;"):
            self.assertIn(text, site)
        self.assertNotIn("@", site)

    def test_addon_pages(self):
        root = Path(__file__).resolve().parents[1]
        catalog = Catalog(root / "catalog")
        found = dict(page_rules(catalog, 7178))
        self.assertEqual(found["/server/phase-correction/"],
                         "http://127.0.0.1:7178/klippantry/page/klipper-phase-correction/")
        with tempfile.TemporaryDirectory() as folder:
            config = Path(folder)
            path = config / ".theme/navi.json"
            page = {"title": "Phase correction", "path": "/server/phase-correction/"}
            undo = menu(config, page, True)
            self.assertEqual(json.loads(path.read_text())[0]["href"], page["path"])
            self.assertIsNone(menu(config, page, True))
            undo()
            self.assertFalse(path.exists())
            foreign = [{"title": "Phase correction", "href": "/x"}]
            path.write_text(json.dumps(foreign))
            self.assertIsNone(menu(config, page, False))
            path.write_text("{broken")
            self.assertIsNone(menu(config, page, True))
            self.assertEqual(path.read_text(), "{broken")

    def test_known_boards(self):
        root = Path(__file__).resolve().parents[1]
        boards = json.loads((root / "catalog/data/boards.json").read_text())
        pictures = (root / "ui/src/klippantry/boardpic.js").read_text()
        self.assertEqual(len(boards), len({b["id"] for b in boards}))
        for board in boards:
            for state in ("dfu", "katapult") if board["mcu"].startswith("stm32") else ("rp2040", "katapult"):
                offset = board.get(state, board.get("bootloader", 0))
                settings(board["mcu"], dict(board, bootloader=offset), {})
                if "can" in board:
                    for connection in ("can", "bridge"):
                        settings(board["mcu"], dict(board, bootloader=offset), dict(connection=connection))
            if "picture" in board:
                self.assertRegex(pictures, r"\b%s: " % board["picture"])
            for chip, text in board.get("config", {}).items():
                self.assertTrue(text.startswith("[%s]\n" % chip))
                self.assertIn(":", text.format(name="x"))

    def test_flows_name_known_steps(self):
        data = Path(__file__).resolve().parents[1] / "catalog/data"
        flows = json.loads((data / "flows.json").read_text())
        guides = {g["id"]: g for g in json.loads((data / "guides.json").read_text())}
        catalog = Catalog(data.parent)
        steps = [i for f in flows["flows"] for s in f["steps"]
                 for i in (sum(s["either"], []) if isinstance(s, dict) else [s])]
        for name in steps + [r[k] for r in flows["rules"] for k in ("first", "then")]:
            self.assertIn(name, guides)
        for guide in guides.values():
            if "addon" in guide:
                self.assertIn(guide["addon"], catalog.items)


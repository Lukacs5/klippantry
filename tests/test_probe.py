"""The bed scanner set-up on files alone: what it writes and that it can be undone."""
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from klippantry import boardedit, probesetup    # noqa: E402
from klippantry.configs import Configs          # noqa: E402
from klippantry.util import UserError           # noqa: E402

DATA = json.loads((ROOT / "catalog/data/probes.json").read_text())
SERIAL = "/dev/serial/by-id/usb-Klipper_rp2040_504434-if00"
CFG = """[include macros.cfg]
[stepper_x]
position_min: -5
position_max: 235
[stepper_y]
position_max: 235

[stepper_z]
step_pin: PB4
endstop_pin: !PC6   # the switch
position_endstop: 5.8
position_max: 250

[extruder]
sensor_pin: PF4
[bltouch]
sensor_pin: ^PA1
control_pin: PA2
#z_offset: 1.2
activate_gcode:
  G4 P1

  G4 P2
# my remark about the next one

[safe_z_home]
home_xy_position: 100, 100
[bed_mesh]
mesh_min: 1, 1
mesh_max: 200, 200
probe_count: 5,5

#*# <---------------------- SAVE_CONFIG ---------------------->
#*# DO NOT EDIT THIS BLOCK OR BELOW. The contents are auto-generated.
#*#
#*# [bltouch]
#*# z_offset = 1.234
#*#
#*# [stepper_z]
#*# position_endstop = 5.9
#*#
#*# [bed_mesh default]
#*# version = 1
#*# points =
#*# \t0.1, 0.2
#*#
#*# [heater_bed]
#*# control = pid
"""


class Probe(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name).resolve() / "config"
        self.dir.mkdir()
        self.klipper = Path(tmp.name).resolve() / "klipper"
        extras = self.klipper / "klippy/extras"
        extras.mkdir(parents=True)
        for solution in DATA["solutions"].values():
            (extras / solution["module"]).write_text("config.getfloat('descend_z') # " + solution.get("module_has", ""))
        self.cfg = self.dir / "printer.cfg"
        self.write(CFG.replace("\\t", "\t"))
        (self.dir / "macros.cfg").write_text("[printer]\nkinematics: cartesian\n")
        self.printer = SimpleNamespace(configs=Configs(self.dir, self.dir.parent / "backups"),
                                       host=SimpleNamespace(klipper=self.klipper), id="a")
        self.printer.server = SimpleNamespace(printers={"a": self.printer})

    def write(self, text):
        self.cfg.write_bytes(text.encode())

    def plan(self, sensor, solution, **values):
        values = dict(dict(x_offset=-20, y_offset=10.5, serial=SERIAL), **values)
        return probesetup.plan(self.printer, DATA, dict(sensor=sensor, solution=solution, values=values))

    def commit(self, edits):
        job = SimpleNamespace(say=lambda text: None)
        boardedit.apply(self.printer, job, self.printer.configs.backup("test"), edits)

    def active(self):
        return probesetup.Draft(self.printer)

    def own(self):
        return (self.dir / "klippantry/probe-setup.cfg").read_text()

    def options(self, section):
        """All files as Klipper merges them, our own included."""
        draft = self.active()
        found = {}
        for text in [draft.own or ""] + ["".join(lines) for lines in draft.files.values()]:
            lines = text.splitlines(True)
            for name, marker, start, end in boardedit.blocks(lines):
                if name.lower() == section and not marker:
                    found.update({o["name"]: o["value"] for o in boardedit.options_of(lines, start + 1, end)})
        return found

    def test_every_solution_and_back(self):
        before = self.cfg.read_bytes()
        for sensor in DATA["sensors"]:
            for solution in sensor["solutions"]:
                with self.subTest(sensor=sensor["id"], solution=solution):
                    more = dict(i2c_mcu="mcu", i2c_bus="i2c1_PB6_PB7") if sensor.get("ask") else {}
                    result, edits = self.plan(sensor["id"], solution, **more)
                    self.assertEqual(result["problems"], [])
                    self.assertEqual(result["removed"], ["[bltouch]"])
                    self.commit(edits)
                    section = DATA["solutions"][solution]["section"]
                    names = [s for s in self.printer.configs.active("printer.cfg") if probesetup.kind(s) in probesetup.KINDS]
                    self.assertIn(section, {probesetup.kind(n) for n in names})
                    self.assertNotIn("bltouch", names)
                    z = self.options("stepper_z")
                    self.assertEqual(z["endstop_pin"], "probe:z_virtual_endstop")
                    self.assertNotIn("position_endstop", z)
                    self.assertEqual(z["position_min"], "-1")
                    self.assertEqual(z.get("homing_retract_dist"), "0" if solution in ("beacon", "cartographer") else None)
                    text = self.own()
                    self.assertNotRegex(re.sub(r"(?m)^#.*$", "", text), r"[{}<>]")
                    self.assertEqual("force_move" in text, solution == "eddy")
                    self.assertEqual(self.options("safe_z_home")["home_xy_position"], "100, 100")
                    self.assertEqual(self.options("bed_mesh")["mesh_max"], "200, 200")
                    self.assertEqual(self.options("bed_mesh")["zero_reference_position"], "100, 100")
                    saved = [n for n, _ in probesetup.split_saved(self.cfg.read_text().splitlines(True))[1]]
                    self.assertEqual(saved, ["heater_bed"])
                    # The calibration of the new probe, then back.
                    self.cfg.write_text(self.cfg.read_text() + "#*#\n#*# [%s default]\n#*# x = 1\n#*#\n#*# [bed_mesh default]\n#*# version = 2\n" % section)
                    # Same solution again: nothing measured is lost.
                    result, edits = self.plan(sensor["id"], solution, x_offset=-21, **more)
                    self.commit(edits)
                    self.assertIn("version = 2", self.cfg.read_text())
                    self.assertIn("z_offset = 1.234", self.own())
                    result, edits = probesetup.plan_undo(self.printer)
                    self.commit(edits)
                    self.assertFalse((self.dir / "klippantry/probe-setup.cfg").exists())
                    now = self.cfg.read_text()
                    self.assertEqual(now.split("#*#")[0], "[include klippantry/*.cfg]\n" + before.decode().split("#*#")[0])
                    self.assertNotIn("version = 2", now)
                    self.assertNotIn("default]\n#*# x", now)
                    for wanted in ("z_offset = 1.234", "position_endstop = 5.9", "version = 1", "\t0.1, 0.2", "control = pid"):
                        self.assertEqual(now.count(wanted), 1, wanted)
                    self.write(before.decode())

    def test_the_answer_can_be_sent_back(self):
        """The page applies what it previewed: the same request gives the same revision."""
        first, _ = self.plan("beacon", "beacon", home=[110, 100])
        again, _ = self.plan("beacon", "beacon", home=[110, 100])
        self.assertEqual(first["revision"], again["revision"])
        first, _ = self.plan("beacon", "beacon")
        self.commit(self.plan("beacon", "beacon", home=[110, 100])[1])
        state = probesetup.status(self.printer, DATA)
        self.assertEqual(state["setup"]["given"], ["home"])
        self.assertEqual(state["setup"]["values"]["home"], [110, 100])
        again, _ = self.plan("beacon", "beacon", home=[110, 100])
        self.assertEqual(again["files"], [])

    def test_switch_solution(self):
        self.commit(self.plan("eddy-usb", "eddy")[1])
        self.commit(self.plan("eddy-usb", "eddy-ng")[1])
        names = self.printer.configs.active("printer.cfg")
        self.assertIn("probe_eddy_ng btt_eddy", names)
        self.assertFalse([n for n in names if n.startswith("probe_eddy_current") or n == "force_move"])
        self.assertEqual(self.cfg.read_text().count(probesetup.OFF + probesetup.OFF), 0)
        self.assertEqual(self.own().count("z_offset = 1.234"), 1)
        self.commit(probesetup.plan_undo(self.printer)[1])
        self.assertIn("\n[bltouch]\n", self.cfg.read_text())

    def test_offsets_keep_the_probe_on_the_bed(self):
        self.write(CFG.replace("mesh_min: 1, 1\n", "").replace("mesh_max: 200, 200\n", ""))
        result, _ = self.plan("beacon", "beacon", serial="/dev/serial/by-id/usb-Beacon_Beacon_RevH_1-if00",
                              x_offset=0, y_offset=40)
        self.assertEqual(result["values"]["mesh_min"], [10, 40])
        self.assertEqual(result["values"]["mesh_max"], [225, 225])
        result, _ = self.plan("beacon", "beacon", home=[5, 100])
        self.assertEqual([p["code"] for p in result["problems"]], ["home"])
        result, _ = self.plan("beacon", "beacon", mesh_min=[10, 5], mesh_max=[230, 200])
        self.assertEqual([p["code"] for p in result["problems"]], ["mesh"])
        for bad in (dict(x_offset=0, y_offset=0), dict(x_offset="1"), dict(x_offset=True), dict(serial="/dev/ttyACM0"),
                    dict(serial=SERIAL + "\n[x]"), dict(home=[1]), dict(canbus_uuid="0123456789ab")):
            with self.subTest(bad=bad), self.assertRaises(UserError):
                self.plan("beacon", "beacon", **bad)

    def test_can_and_a_taken_plug(self):
        result, edits = self.plan("cartographer", "cartographer", serial=None, canbus_uuid="0123456789ab", canbus_interface="can1")
        text = edits[self.printer.configs.managed_path("probe-setup", ".cfg")][1]
        self.assertIn("canbus_uuid: 0123456789ab\ncanbus_interface: can1\n", text)
        self.assertNotIn("restart_method", text)
        self.write(CFG + "")
        (self.dir / "macros.cfg").write_text("[printer]\nkinematics: cartesian\n[mcu other]\nserial: %s\n" % SERIAL)
        result, _ = self.plan("eddy-usb", "eddy")
        self.assertEqual(result["problems"], [{"code": "taken", "name": "[mcu other]"}])
        # The board page may have written the controller's section already.
        (self.dir / "macros.cfg").write_text("[printer]\nkinematics: cartesian\n[mcu eddy]\nserial: %s\n" % SERIAL)
        result, edits = self.plan("eddy-usb", "eddy")
        self.assertEqual(result["problems"], [])
        self.commit(edits)
        self.assertEqual(len(self.printer.configs.active("printer.cfg")["mcu eddy"]), 1)

    def test_other_printers(self):
        (self.dir / "macros.cfg").write_text("[printer]\nkinematics: delta\n")
        self.write("[include macros.cfg]\n[stepper_a]\nposition_endstop: 200\n")
        with self.assertRaises(UserError) as error:
            self.plan("beacon", "beacon")
        self.assertEqual(error.exception.code, "probe_kinematics")
        self.assertIsNone(probesetup.status(self.printer, DATA)["limits"])

    def test_homing_override_older_klipper_and_line_ends(self):
        (self.klipper / "klippy/extras/probe_eddy_current.py").write_text("config.getfloat('z_offset')")
        self.write(CFG.replace("[safe_z_home]\nhome_xy_position: 100, 100", "[homing_override]\ngcode: G28").replace("\n", "\r\n"))
        result, edits = self.plan("eddy-usb", "eddy")
        self.assertEqual([w["code"] for w in result["warnings"]], ["homing_override"])
        self.assertNotIn("[safe_z_home]", "".join(t for _, t in edits.values()))
        self.assertIn("z_offset: 0.5", edits[self.printer.configs.managed_path("probe-setup", ".cfg")][1])
        self.commit(edits)
        self.assertNotRegex(self.cfg.read_bytes().split(b"#*#")[0].split(b"\r\n", 1)[1].decode(), r"[^\r]\n")

    def test_another_sensor_starts_anew(self):
        coil = dict(i2c_mcu="mcu", i2c_bus="i2c1_PB6_PB7")
        for first, second in ((("eddy-usb", {}), ("eddy-coil", coil)), (("eddy-usb", {}), ("eddy-usb", dict(serial=SERIAL.replace("504434", "77"))))):
            with self.subTest(second=second):
                self.write(CFG)
                self.commit(self.plan(first[0], "eddy-ng", **first[1])[1])
                self.write(self.cfg.read_text() + "#*#\n#*# [probe_eddy_ng btt_eddy]\n#*# calibration_version = 5\n#*#\n#*# [probe_eddy_ng_plate default]\n#*# x = 1\n")
                self.commit(self.plan(second[0], "eddy-ng", **second[1])[1])
                self.assertNotIn("calibration_version", self.cfg.read_text())
                self.assertNotIn("probe_eddy_ng_plate", self.cfg.read_text())
                self.commit(probesetup.plan_undo(self.printer)[1])

    def test_edits_by_hand(self):
        self.commit(self.plan("beacon", "beacon")[1])
        self.assertFalse(probesetup.status(self.printer, DATA)["stale"])
        own = self.dir / "klippantry/probe-setup.cfg"
        text = own.read_text()
        own.write_text(text.replace("x_offset: -20", "x_offset: 50"))
        self.assertTrue(probesetup.status(self.printer, DATA)["stale"])
        own.write_text(text.replace("serial: " + SERIAL, "serial: " + SERIAL.replace("504434", "77")))
        self.assertTrue(probesetup.status(self.printer, DATA)["stale"])
        own.write_text(text)
        macros = self.dir / "macros.cfg"
        plain = macros.read_text()
        macros.write_text(plain + "[beacon]\nx_offset: 50\n")
        self.assertTrue(probesetup.status(self.printer, DATA)["stale"])
        macros.write_text(plain + "[mcu eddy]\nserial: /dev/ttyS9\n")
        self.assertEqual(self.plan("eddy-usb", "eddy")[0]["problems"], [{"code": "name", "name": "[mcu eddy]"}])
        macros.write_text(plain)
        # An option written anew by hand must not be there twice after the undo.
        self.write(self.cfg.read_text().replace("endstop_pin: probe:z_virtual_endstop  # kp-probe", "endstop_pin: PC9"))
        self.assertTrue(probesetup.status(self.printer, DATA)["stale"])
        self.commit(probesetup.plan_undo(self.printer)[1])
        self.assertIn("\nendstop_pin: PC9\n", self.cfg.read_text())
        self.assertNotIn("\nendstop_pin: !PC6", self.cfg.read_text())
        self.assertIn("\nposition_endstop: 5.8\n", self.cfg.read_text())

    def test_safe_places(self):
        # Existing mesh areas shrink only where the probe cannot go, a deep Z is limited, the hop is one.
        self.write(CFG.replace("position_max: 250", "position_max: 250\nposition_min: -10").replace(
            "home_xy_position: 100, 100", "  home_xy_position: 100, 100\n  z_hop: 0\n  move_to_previous: True"))
        result, edits = self.plan("beacon", "beacon", x_offset=0, y_offset=-60)
        self.assertEqual(result["values"]["mesh_max"], [200, 175])
        self.commit(edits)
        self.assertEqual(self.options("stepper_z")["position_min"], "-2")
        safe = self.options("safe_z_home")
        self.assertEqual((safe["z_hop"], safe["move_to_previous"], safe["home_xy_position"]), ("10", "False", "100, 100"))
        # The nozzle itself has to be over the bed as well.
        result, _ = self.plan("beacon", "beacon", x_offset=20, home=[-5, 100])
        self.assertEqual([p["code"] for p in result["problems"]], ["home"])
        self.commit(probesetup.plan_undo(self.printer)[1])
        self.write(self.cfg.read_text().replace("mesh_max: 200, 200", "mesh_max: 40, 200"))
        result, _ = self.plan("beacon", "beacon", x_offset=50)
        self.assertEqual([p["code"] for p in result["problems"]], ["mesh"])
        result, _ = self.plan("cartographer", "cartographer", home=[60, 100], mesh_min=[50, 50], mesh_max=[200, 200])
        self.assertEqual([p["code"] for p in result["problems"]], ["home_mesh"])

    def test_include_order_and_odd_saved_blocks(self):
        (self.dir / "macros.cfg").write_text("[printer]\nkinematics: cartesian\n[stepper_x]\nposition_max: 330\n")
        self.assertEqual(probesetup.status(self.printer, DATA)["limits"]["x"], (-5, 235))
        # Klipper ignores a block like this, so it is no place to take anything from.
        text = "#*# [probe]\n#*# z_offset = 1.2\n\n[heater_bed]\nheater_pin: PA1\n"
        self.write(CFG.split("#*#")[0] + text)
        self.assertEqual(probesetup.split_saved(self.cfg.read_text().splitlines(True))[1], [])
        with self.assertRaises(UserError) as error:
            self.plan("beacon", "beacon")
        self.assertEqual(error.exception.code, "probe_saved")

    def test_two_printers(self):
        other = self.dir.parent / "other"
        other.mkdir()
        (other / "printer.cfg").write_text("[include ../config/klippantry/*.cfg]\n[mcu x]\nserial: %s\n" % SERIAL)
        second = SimpleNamespace(configs=Configs(other, other.parent / "b2"), host=self.printer.host, id="b", name="Second")
        second.server = self.printer.server
        self.printer.server.printers["b"] = second
        self.printer = SimpleNamespace(**vars(self.printer))
        result, edits = self.plan("eddy-usb", "eddy")
        self.assertEqual(result["problems"], [{"code": "taken", "name": "Second"}])
        new = self.printer.configs.managed_path("probe-setup", ".cfg")
        self.assertTrue(boardedit.will_load(second, new))
        (other / "shared").symlink_to(self.dir / "klippantry")
        (other / "printer.cfg").write_text("[include shared/*.cfg]\n")
        (self.dir / "klippantry").mkdir(exist_ok=True)
        self.assertTrue(boardedit.will_load(second, new))
        (other / "printer.cfg").write_text("[include shared/board-*.cfg]\n")
        self.assertFalse(boardedit.will_load(second, new))

    def test_missing_module(self):
        (self.klipper / "klippy/extras/beacon.py").unlink()
        with self.assertRaises(UserError) as error:
            self.plan("beacon", "beacon")
        self.assertEqual(error.exception.code, "probe_module")
        self.assertFalse(probesetup.status(self.printer, DATA)["modules"]["beacon"])

    def test_steps(self):
        addons = {e["id"]: e for f in (ROOT / "catalog").glob("*.json") for e in json.loads(f.read_text())}
        for key, solution in DATA["solutions"].items():
            self.assertEqual(len({s["id"] for s in solution["steps"]}), len(solution["steps"]))
            for step in solution["steps"]:
                step["gcode"].format(home_x=1, home_y=2, free_z=3)
                self.assertEqual(step["gcode"] == "SAVE_CONFIG", bool(step.get("save")))
            if solution["addon"]:
                self.assertIn(addons[solution["addon"]]["install"]["method"], ("script", "link"), key)
        boards = {b["id"] for b in json.loads((ROOT / "catalog/data/boards.json").read_text())}
        for sensor in DATA["sensors"]:
            self.assertIn(sensor.get("profile", "rp2040"), boards)
            self.assertEqual(sum(DATA["solutions"][s]["recommended"] for s in sensor["solutions"]), 1)


if __name__ == "__main__":
    unittest.main()

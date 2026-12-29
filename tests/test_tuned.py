"""Saving one measured number must change one line and nothing else."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from klippantry import tuned
from klippantry.configs import Configs
from klippantry.util import UserError

MAIN = ("[include more.cfg]\r\n[printer]\r\nmax_velocity: 300\r\n\r\n[extruder]\r\n"
        "rotation_distance = 22.67   # BMG\r\nnozzle_diameter: 0.4\r\n\r\n"
        "[tmc2209 stepper_x]\r\nrun_current: 0.8\r\n\r\n[heater_bed]\r\ncontrol: watermark\r\n\r\n"
        "#*# <---------------------- SAVE_CONFIG ---------------------->\r\n"
        "#*# DO NOT EDIT THIS BLOCK OR BELOW. The contents are auto-generated.\r\n#*#\r\n"
        "#*# [extruder]\r\n#*# control = pid\r\n#*# pid_kp = 20\r\n#*# pid_ki = 1\r\n#*# pid_kd = 90\r\n")
MORE = "[heater_generic Chamber]\ncontrol: pid\npid_Kp: 1\npid_Ki: 2\npid_Kd: 3\n"


class TunedTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name) / "config"
        self.dir.mkdir()
        (self.dir / "printer.cfg").write_bytes(MAIN.encode())
        (self.dir / "more.cfg").write_text(MORE)
        self.printer = SimpleNamespace(configs=Configs(self.dir, Path(tmp.name) / "backups"))

    def plan(self, section, **values):
        edits, lines, _ = tuned.plan(self.printer, section, values)
        return {p.name: new for p, (_, new) in edits.items()}, [x["line"] for x in lines]

    def test_one_line(self):
        new, lines = self.plan("extruder", rotation_distance=22.9431)
        self.assertEqual(new, {"printer.cfg": MAIN.replace("22.67 ", "22.9431 ")})
        self.assertEqual(lines, ["-rotation_distance = 22.67   # BMG", "+rotation_distance = 22.9431   # BMG"])
        self.assertEqual(self.plan("extruder", rotation_distance=22.67), ({}, []))

    def test_new_option(self):
        new, lines = self.plan("extruder", pressure_advance=0.045)
        self.assertEqual(new, {"printer.cfg": MAIN.replace("[extruder]\r\nrot", "[extruder]\r\npressure_advance: 0.045\r\nrot")})
        self.assertEqual(lines, ["+pressure_advance: 0.045"])

    def test_included_heater(self):
        new, _ = self.plan("heater_generic chamber", control="pid", pid_kp=10.5, pid_ki=0.3, pid_kd=80)
        self.assertEqual(new, {"more.cfg": "[heater_generic Chamber]\ncontrol: pid\npid_Kp: 10.5\npid_Ki: 0.3\npid_Kd: 80\n"})
        names = ["pid_kp", "control"]
        self.assertEqual(tuned.where(self.printer, "heater_generic Chamber", names), {"outside": ["more.cfg"], "saved": [], "write": True})
        self.assertEqual(tuned.where(self.printer, "extruder", names), {"outside": [], "saved": ["control", "pid_kp"], "write": False})
        self.assertEqual(tuned.where(self.printer, "heater_bed", names), {"outside": [], "saved": [], "write": False})

    def test_indented_neighbours(self):
        (self.dir / "more.cfg").write_text("[extruder1]\n  # a remark\n  rotation_distance: 22\n  nozzle_diameter: 0.4\n")
        new, _ = self.plan("extruder1", pressure_advance=0.04)
        self.assertEqual(new["more.cfg"], "[extruder1]\n  pressure_advance: 0.04\n  # a remark\n  rotation_distance: 22\n  nozzle_diameter: 0.4\n")

    def test_remark_that_looks_like_saved(self):
        (self.dir / "more.cfg").write_text("[extruder1]\n#*# mine\nrotation_distance: 22\n")
        new, _ = self.plan("extruder1", rotation_distance=23)
        self.assertEqual(new["more.cfg"], "[extruder1]\n#*# mine\nrotation_distance: 23\n")

    def test_from_on_off_to_pid(self):
        (self.dir / "more.cfg").write_text("[heater_generic Dry]\ncontrol: watermark\nmax_delta: 1.5\n")
        self.assertTrue(tuned.where(self.printer, "heater_generic Dry", ["control"])["write"])
        new, lines = self.plan("heater_generic Dry", control="pid", pid_kp=1, pid_ki=2, pid_kd=3)
        self.assertEqual(new["more.cfg"], "[heater_generic Dry]\npid_kp: 1\npid_ki: 2\npid_kd: 3\ncontrol: pid\n#max_delta: 1.5\n")
        self.assertIn("+#max_delta: 1.5", lines)

    def test_include_names_as_klipper_reads_them(self):
        (self.dir / "printer.cfg").write_text("[include a  b.cfg]\n[include *x.cfg]\n")
        (self.dir / "a b.cfg").write_text("[extruder]\nrotation_distance: 1\n")
        (self.dir / "a  b.cfg").write_text("[extruder]\nrotation_distance: 2\n")
        (self.dir / ".x.cfg").write_text("[extruder]\nrotation_distance: 3\n")
        new, _ = self.plan("extruder", rotation_distance=9)
        self.assertEqual(list(new), ["a  b.cfg"])

    def test_mark_names_the_file(self):
        for folder in "ab":
            (self.dir / folder).mkdir()
            (self.dir / folder / "tool.cfg").write_text("[extruder1]\nrotation_distance: 22\n")
        marks = []
        for folder in "ab":
            (self.dir / "printer.cfg").write_text("[include %s/tool.cfg]\n" % folder)
            _, lines, mark = tuned.plan(self.printer, "extruder1", {"rotation_distance": 23})
            self.assertEqual(lines[0]["file"], folder + "/tool.cfg")
            marks.append(mark)
        self.assertNotEqual(*marks)

    def test_load_cell(self):
        (self.dir / "more.cfg").write_text("[load_cell_probe]\nsensor_type: hx711\ncounts_per_gram: 54.0  # scale\n")
        new, lines = self.plan("load_cell_probe", counts_per_gram=53.98765, reference_tare_counts=-13544)
        self.assertEqual(new, {"more.cfg": "[load_cell_probe]\nreference_tare_counts: -13544\nsensor_type: hx711\n"
                                           "counts_per_gram: 53.9877  # scale\n"})
        self.assertEqual(len(lines), 3)
        with self.assertRaisesRegex(UserError, "tune_value"):
            self.plan("load_cell_probe", reference_tare_counts=1.5)

    def test_load_cell_saved_by_klipper(self):
        block = ("#*# [load_cell tool]\r\n#*# counts_per_gram = 50.00000\r\n#*# reference_tare_counts = 85515\r\n#*#\r\n"
                 "#*# [load_cell_probe]\r\n#*# reference_tare_counts = 7\r\n")
        text = MAIN.replace("[printer]", "[load_cell tool]\r\nsensor_type: hx711\r\n\r\n[printer]") + block
        (self.dir / "printer.cfg").write_bytes(text.encode())
        new, lines = self.plan("load_cell tool", reference_tare_counts=-20, counts_per_gram=54)
        self.assertEqual(new, {"printer.cfg": text.replace("50.00000", "54").replace("85515", "-20")})
        self.assertEqual(lines, ["-#*# counts_per_gram = 50.00000", "-#*# reference_tare_counts = 85515",
                                 "+#*# counts_per_gram = 54", "+#*# reference_tare_counts = -20"])
        self.assertEqual(self.plan("load_cell tool", reference_tare_counts=85515), ({}, []))

    def test_load_cell_in_both_places(self):
        """Klipper ignores the block for what the files say themselves, so their line has to change."""
        block = "#*# [load_cell_probe]\r\n#*# counts_per_gram = 50\r\n#*# reference_tare_counts = 86000\r\n"
        (self.dir / "printer.cfg").write_bytes((MAIN + block).encode())
        (self.dir / "more.cfg").write_text("[load_cell_probe]\nreference_tare_counts: 81000\n")
        new, _ = self.plan("load_cell_probe", reference_tare_counts=90000, counts_per_gram=54)
        self.assertEqual(new, {"more.cfg": "[load_cell_probe]\nreference_tare_counts: 90000\n",
                               "printer.cfg": MAIN + block.replace("= 50\r", "= 54\r")})
        # What only the block says already is not in use.
        new, _ = self.plan("load_cell_probe", reference_tare_counts=86000)
        self.assertEqual(new, {"more.cfg": "[load_cell_probe]\nreference_tare_counts: 86000\n"})

    def test_block_of_an_included_file(self):
        """Klipper reads the block of the main file only, also when another one has the same name."""
        (self.dir / "sub").mkdir()
        other = "[load_cell_probe]\r\nsensor_type: hx711\r\n" + MAIN[MAIN.index("#*#"):] + "#*# [load_cell_probe]\r\n#*# counts_per_gram = 50\r\n"
        (self.dir / "sub/printer.cfg").write_bytes(other.encode())
        (self.dir / "printer.cfg").write_text("[include sub/printer.cfg]\n")
        self.assertEqual(tuned.where(self.printer, "load_cell_probe", ["counts_per_gram"])["saved"], [])
        new, _ = self.plan("load_cell_probe", counts_per_gram=54)
        self.assertEqual(new, {"printer.cfg": other.replace("[load_cell_probe]\r\ns", "[load_cell_probe]\r\ncounts_per_gram: 54\r\ns")})

    def test_refused(self):
        (self.dir / "more.cfg").write_text("[tmc2209 stepper_x]\nrun_current: 1\n")
        for code, section, values in (
                ("tune_twice", "tmc2209 stepper_x", {"run_current": 0.9}),
                ("tune_saved", "extruder", {"pid_kp": 21}),
                ("tune_no_section", "extruder1", {"rotation_distance": 20}),
                ("tune_value", "extruder", {"rotation_distance": float("nan")}),
                ("tune_value", "extruder", {"rotation_distance": "20"}),
                ("tune_value", "tmc2209 stepper_x", {"run_current": 50}),
                ("bad_request", "printer", {"max_velocity": 1}),
                ("bad_request", "extruder", {"heater_pin": 1}),
                ("bad_request", "extruder", {}), ("bad_request", None, {"a": 1})):
            with self.subTest(code=code, section=section), self.assertRaisesRegex(UserError, code):
                tuned.plan(self.printer, section, values)


if __name__ == "__main__":
    unittest.main()

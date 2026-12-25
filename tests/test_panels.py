"""Panels of add-ons: every shipped one is sound, and nothing outside them can be set or read."""
import tempfile
import unittest
from pathlib import Path

from klippantry import tuned
from klippantry.catalog import Catalog
from klippantry.panels import Panels, check
from klippantry.util import UserError

ROOT = Path(__file__).resolve().parent.parent
CATALOG = Catalog(ROOT / "catalog")


class PanelsTest(unittest.TestCase):
    def setUp(self):
        self.panels = Panels(ROOT / "catalog/panels", CATALOG)

    def test_shipped(self):
        files = sorted((ROOT / "catalog/panels").glob("*.json"))
        self.assertEqual([f.stem for f in files], sorted(self.panels.items))
        for addon, panel in self.panels.items.items():
            if "view" in panel:
                self.assertTrue((ROOT / "ui/src/klippantry/panels" / (panel["view"] + ".js")).is_file(), addon)

    def test_mistakes(self):
        run = {"type": "run", "label": "Go", "gcode": "GO"}
        files = {"type": "files", "folder": "a", "match": "*.png"}
        for block in (
                {"type": "nothing"}, "run", {"type": "run", "label": "Go"}, {**run, "gcod": "x"},
                {**run, "gcode": "GO A={a}"}, {**run, "gcode": "GO {name}"}, {**run, "moves": "yes"}, {**run, "each": "led"},
                {**run, "params": [{"name": "a", "label": "A", "default": 1}]},
                {**run, "params": [{"name": "a", "label": "A", "default": 1, "min": 3, "max": 2}]},
                {**run, "params": [{"name": "a", "label": "A", "default": "x", "choices": ["a\nM112"]}]},
                {**files, "folder": "../x"}, {**files, "folder": "/etc"}, {**files, "folder": ""}, {**files, "folder": "."},
                {**files, "match": "*"}, {**files, "match": "../*.png"}, {**files, "match": "*.svg"}, {**files, "each": "x "},
                {"type": "settings", "section": "x", "options": [{"name": "a: 1\nb", "label": "A", "switch": True}]},
                {"type": "readout", "label": "R", "gcode": "R", "match": "(a)", "columns": {"2": "B"}},
                {"type": "steps", "steps": [{"title": "One", "blocks": [{"type": "nothing"}]}]}):
            with self.subTest(block=block), self.assertRaises(ValueError):
                check({"blocks": [block]}, "x")
        with self.assertRaises(ValueError):
            check({"blocks": [], "places": ["machine"]}, "x")
        with self.assertRaises(ValueError):
            check({"blocks": [], "source": "javascript:x"}, "x")
        check({"blocks": [run, files]}, "x")

    def test_a_bad_panel_is_left_out(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name, text in {"spoolman": '{"blocks": []}', "chordata": "{", "nobody": '{"blocks": []}', "ttyd": "[]"}.items():
                (Path(tmp) / (name + ".json")).write_text(text)
            with self.assertLogs("klippantry", "ERROR") as logs:
                self.assertEqual(list(Panels(tmp, CATALOG).items), ["spoolman"])
            self.assertEqual(len(logs.output), 3)

    def test_options(self):
        more = self.panels.options
        self.assertEqual(tuned.check("autotune_tmc stepper_x", {"tuning_goal": "silent", "extra_hysteresis": 3}, more),
                         {"tuning_goal": "silent", "extra_hysteresis": "3"})
        for section, values in (("autotune_tmc stepper_x", {"tuning_goal": "silent\n[x]"}), ("autotune_tmc stepper_x", {"motor": "x"}),
                                ("autotune_tmc stepper_x", {"extra_hysteresis": 3.5}), ("autotune_tmc stepper_x", {"voltage": 100}),
                                ("autotune_tmc x\n[y]", {"voltage": 24}), ("printer", {"speed": 10})):
            with self.subTest(section=section, values=values), self.assertRaises(UserError):
                tuned.check(section, values, more)
        with self.assertRaises(UserError):
            tuned.check("autotune_tmc stepper_x", {"tuning_goal": "silent"})
        self.assertEqual(tuned.check("extruder", {"pressure_advance": 0.04}, more), {"pressure_advance": "0.04"})

    def test_live_values(self):
        for name, wanted in (("led_effect glow", True), ("screws_tilt_adjust", True), ("z_thermal_adjust", True), ("gcode_macro A", False)):
            self.assertEqual(self.panels.shows(name), wanted, name)

    def test_pictures(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "config"
            folder = config / "ShakeTune_results/belts"
            folder.mkdir(parents=True)
            (folder / "one.png").write_bytes(b"1")
            (folder / "data.csv").write_text("x")
            (config / "secret.png").write_text("x")
            (folder / "out.png").symlink_to(config / "secret.png")
            addon = "klippain-shaketune"
            self.assertEqual([f["name"] for f in self.panels.files(config, addon, 0)], ["belts/one.png"])
            self.assertEqual(self.panels.file(config, addon, 0, "belts/one.png"), (b"1", "image/png"))
            for args in ((addon, 0, "../secret.png"), (addon, 0, "belts/out.png"), (addon, 0, "belts/data.csv"), (addon, 1, "belts/one.png"), ("spoolman", 0, "x")):
                with self.subTest(args=args), self.assertRaises(UserError):
                    self.panels.file(config, *args)
            self.assertEqual(self.panels.files(Path(tmp) / "none", addon, 0), [])
            # The folder itself may not lead elsewhere either.
            (Path(tmp) / "away").mkdir()
            (config / "ShakeTune_results").rename(Path(tmp) / "away/results")
            (config / "ShakeTune_results").symlink_to(Path(tmp) / "away/results")
            with self.assertRaises(UserError):
                self.panels.files(config, addon, 0)


if __name__ == "__main__":
    unittest.main()

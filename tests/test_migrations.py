"""What an update changes in the configuration."""
import json
import re
import unittest
from pathlib import Path

from klippantry.migrations import COMPUTE, Books, carry_out, entries, turn_back

BOOKS = Books(Path(__file__).resolve().parents[1] / "catalog/updates")
KLIPPER = BOOKS.of("klipper", None)["migrations"]
CFG = """[include other.cfg]
[printer]
max_accel: 3000
max_accel_to_decel: 1500   # half
max_stepper_error: 0.1
#max_accel_to_decel: 1

[output_pin light]
pin: PA1
static_value: 1

[pca9632 leds]
scl_pin = PB1
sda_pin = PB2

[temperature_sensor pi]
sensor_type: rpi_temperature

[thermistor x]
z_offset: 3

[gcode_macro FAST]
gcode:
  SET_VELOCITY_LIMIT ACCEL=1 accel_to_decel=2
  # max_accel_to_decel: 5

#*# <---------------------- SAVE_CONFIG ---------------------->
#*# DO NOT EDIT THIS BLOCK OR BELOW. The contents are auto-generated.
#*#
#*# [probe_eddy_current fly]
#*# reg_drive_current = 15
#*# z_offset = 2.5
#*# calibrate =
#*# \t1:2,3:4
"""


class MigrationsTest(unittest.TestCase):
    def test_klipper(self):
        texts = {"a": CFG}
        new, changes, by_hand = carry_out(texts, KLIPPER)
        text = new["a"]
        for line in ("minimum_cruise_ratio: 0.5   # half\n", "# max_stepper_error: 0.1\n", "#max_accel_to_decel: 1\n",
                     "value: 1\nshutdown_value: 1\n", "i2c_software_scl_pin = PB1\ni2c_software_sda_pin = PB2\n",
                     "sensor_type: temperature_host\n", "[thermistor x]\nz_offset: 3\n", "#*# descend_z = 2.5\n#*# calibrate ="):
            self.assertIn(line, text)
        self.assertEqual([(p["id"], p["line"], p["old"]) for p in by_hand],
                         [("klipper-20250811-macros", 25, ["  SET_VELOCITY_LIMIT ACCEL=1 accel_to_decel=2\n"])])
        self.assertEqual(texts, {"a": CFG})
        self.assertEqual(carry_out(new, KLIPPER)[1], [])        # once is enough
        records = [{k: c[k] for k in ("id", "section", "option", "saved", "old", "new")} for c in changes]
        records = json.loads(json.dumps(records))
        self.assertEqual(turn_back(new, records, KLIPPER)[0]["a"], CFG)
        # A number that was measured again stays as it is.
        again = {"a": text.replace("descend_z = 2.5", "descend_z = 2.7")}
        self.assertEqual(turn_back(again, records, KLIPPER)[0]["a"], CFG.replace("z_offset = 2.5", "z_offset = 2.7"))

    def test_leaves_alone(self):
        both = "[printer]\nmax_accel: 1\nmax_accel_to_decel: 1\n", "[printer]\nminimum_cruise_ratio: 0.2\n"
        new = carry_out(dict(enumerate(both)), KLIPPER)[0]
        self.assertEqual(new, {0: "[printer]\nmax_accel: 1\n# max_accel_to_decel: 1\n", 1: both[1]})
        # Of no use without max_accel, or in a file of another project.
        for texts, more in (({0: "[printer]\nmax_accel_to_decel: 1\n"}, {}), ({0: both[0]}, {"writable": lambda p: False})):
            new, changes, by_hand = carry_out(texts, KLIPPER, **more)
            self.assertEqual((new, changes, len(by_hand)), (texts, [], 1))
        crlf = "[pca9632 x]\r\nscl_pin: a\r\n"
        self.assertEqual(carry_out({0: crlf}, KLIPPER)[0][0], crlf.replace("scl", "i2c_software_scl"))

    def test_books(self):
        ids = [s["id"] for b in BOOKS.items for s in b.get("migrations", [])]
        self.assertEqual(len(ids), len(set(ids)))
        for book in BOOKS.items:
            self.assertTrue(book.get("part") or book["repos"])
            if "notes" in book:
                re.compile(book["notes"]["entry"], re.M)
            for step in book.get("migrations", []):
                self.assertRegex(step["id"], r"^[a-z0-9]+(-[a-z0-9]+)*-\d{8}-[a-z0-9-]+$")
                self.assertTrue(step["when"]["file"] and step["when"]["has"] and step["what"])
                self.assertEqual(1, ("option" in step) + ("text" in step))
                self.assertTrue("text" not in step or step.get("by_hand"))
                self.assertIn(step.get("compute", "cruise_ratio"), COMPUTE)
                re.compile(step.get("section", "") + step.get("text", ""))

    def test_entries(self):
        self.assertEqual(entries("intro\n2: b\n c\n\n1: a\n", r"^\d:"), ["2: b\n c", "1: a"])

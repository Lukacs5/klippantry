"""COVERAGE.md is kept by hand. This finds what no longer fits."""
import re
import unittest
from collections import Counter
from pathlib import Path

TESTS = Path(__file__).resolve().parent


class Coverage(unittest.TestCase):
    def setUp(self):
        self.text = (TESTS / "COVERAGE.md").read_text(encoding="utf-8")
        self.rows = [[c.strip() for c in line.strip("| ").split(" | ")] for line in self.text.splitlines()
                     if re.match(r"\| [A-Z]\d+ \|", line)]

    def test_totals(self):
        self.assertEqual(len({r[0] for r in self.rows}), len(self.rows), "An ID is used twice.")
        found = Counter()
        for row in self.rows:
            found["Tests today: " + row[2]] += 1
            found["End-to-end: " + row[3]] += 1
        typed = {k: int(n) for k, n in re.findall(r"^\| ((?:Tests today|End-to-end): [^|]+) \| (\d+) \|$",
                                                  self.text, re.M)}
        self.assertEqual(typed, found)

    def test_named_tests_exist(self):
        files = [p for p in TESTS.rglob("*") if p.suffix in (".py", ".js", ".mjs") and "node_modules" not in p.parts]
        names = {p.name for p in files}
        for p in files:
            if p.suffix == ".py":
                names.update(re.findall(r"def (test_\w+)", p.read_text(encoding="utf-8")))
        for row in self.rows:
            for name in re.findall(r"`(test_\w+(?:\.py)?|[\w.]+\.(?:js|mjs|py))`", row[4]):
                self.assertTrue(name in names, "%s names %s, which is gone." % (row[0], name))

    def test_browser_tests_are_listed(self):
        """Every tag is a feature here, and one with a test of its own is Automated."""
        status = {r[0]: r[3] for r in self.rows}
        for p in (TESTS / "browser").glob("*/*.spec.js"):
            for title, tags in re.findall(r"test\('([^']+)', \{ tag: ([^}]+)\}", p.read_text(encoding="utf-8")):
                for tag in re.findall(r"@([A-Z]\d+)", tags):
                    self.assertIn(tag, status, title)
                    if tag in title.split():
                        self.assertEqual(status[tag], "Automated", title)


if __name__ == "__main__":
    unittest.main()

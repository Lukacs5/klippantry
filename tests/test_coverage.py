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

    def test_end_to_end(self):
        """Automated is what has a test of its own: its ID starts the title in the browser, or ends a step
        of the installer test. Other tags name pages that a test only opens."""
        status = {r[0]: r[3] for r in self.rows}
        own, opened = set(re.findall(r"step\(.*\(([A-Z]\d+)\)", (TESTS / "real_install.py").read_text(encoding="utf-8"))), set()
        for p in (TESTS / "browser").glob("*/*.spec.js"):
            for title, tags in re.findall(r"\btest\('([^']+)', \{ tag: ([^}]+)\}", p.read_text(encoding="utf-8")):
                ids = set(re.findall(r"@([A-Z]\d+)", tags))
                named = set(re.match(r"(?:[A-Z]\d+ )*", title)[0].split())
                self.assertLessEqual(named, ids, "The title and the tags differ: " + title)
                own |= named
                opened |= ids - named
        self.assertLessEqual(opened, status.keys(), "Tags without a feature here")
        self.assertEqual({i for i, s in status.items() if s == "Automated"}, own)


if __name__ == "__main__":
    unittest.main()

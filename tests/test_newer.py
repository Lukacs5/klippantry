"""Newer versions of add-ons that Moonraker does not watch."""
import re
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from klippantry import newer
from klippantry.catalog import Catalog, Host

ADDRESS = newer.ADDRESS.pattern


def git(folder, *args):
    subprocess.run(["git", "-C", str(folder), "-c", "user.name=t", "-c", "user.email=t@t", *args],
                   check=True, capture_output=True)


class NewerTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.theirs, self.mine = Path(tmp.name) / "theirs", Path(tmp.name) / "mine"
        self.theirs.mkdir()
        git(self.theirs, "init", "-b", "main")
        git(self.theirs, "commit", "--allow-empty", "-m", "one")
        subprocess.run(["git", "clone", str(self.theirs), str(self.mine)], check=True, capture_output=True)
        allowed = mock.patch.dict(newer.ENV, GIT_ALLOW_PROTOCOL="file")
        local = mock.patch.object(newer, "ADDRESS", re.compile(r"/[^\n]+"))
        for patch in (allowed, local):
            patch.start()
            self.addCleanup(patch.stop)
        self.look = newer.Newer()

    def test_same_name_in_the_list(self):
        """KlipperScreen and its Happy Hare edition share the folder and the name in Moonraker's list."""
        catalog, configs = Catalog(Path(__file__).parent.parent / "catalog"), mock.Mock()
        configs.active = lambda name: ["update_manager KlipperScreen"] if name == "moonraker.conf" else []
        host = mock.Mock(state={}, shared={})
        host._link_present = lambda *args: False
        host.detect = lambda *args: Host.detect(host, *args)
        for mine, found in (("KlipperScreen/KlipperScreen", ["klipperscreen"]),
                            ("moggieuk/KlipperScreen-Happy-Hare-Edition", ["klipperscreen-happy-hare-edition"])):
            host._is_repo_of = lambda folder, repo: repo.endswith("/" + mine)
            self.assertEqual(list(Host.installed(host, catalog, configs)), found)

    def test_answers(self):
        self.assertIs(self.look.look(self.mine)["newer"], False)
        git(self.theirs, "commit", "--allow-empty", "-m", "two")
        self.assertIs(self.look.look(self.mine)["newer"], False)             # remembered
        before = sorted(self.mine.rglob("*"))
        self.assertIs(self.look.look(self.mine, again=True)["newer"], True)
        self.assertEqual(sorted(self.mine.rglob("*")), before)
        git(self.mine, "pull")
        self.assertIs(self.look.look(self.mine)["newer"], False)             # another head: looked at again
        git(self.mine, "commit", "--allow-empty", "-m", "own")
        self.assertIs(self.look.look(self.mine)["newer"], False)

    def test_no_answer(self):
        git(self.mine, "remote", "set-url", "origin", str(self.theirs / "gone"))
        self.assertIsNone(self.look.look(self.mine)["newer"])
        self.assertIsNone(self.look.look(self.theirs))                       # no origin
        self.assertIsNone(self.look.look(self.theirs / "nothing"))

    def test_odd_origins(self):
        mock.patch.stopall()
        wrong = ("ext::sh -c touch% x", "--upload-pack=x", "/tmp/x", "file:///tmp/x", "https://me:secret@github.com/a/x",
                 "https://token@github.com/a/x", "https://github.com/a/x\n[server]\nhost: 0.0.0.0")
        good = ("https://github.com/a/x.git", "http://git.local:3000/a/x", "git@github.com:a/x.git", "ssh://git@host:22/a/x")
        address = re.compile(ADDRESS)
        self.assertEqual([o for o in wrong + good if address.fullmatch(o)], list(good))

    def test_helpers_stay_out(self):
        """Neither a credential helper nor anything else from the folder's settings runs, and nothing waits for long."""
        mark = self.mine / "ran"
        git(self.mine, "config", "credential.helper", "!touch %s" % mark)
        git(self.mine, "config", "core.sshCommand", "touch %s" % mark)
        self.assertIs(self.look.look(self.mine)["newer"], False)
        self.assertFalse(mark.exists())
        start = time.monotonic()
        with mock.patch.dict(newer.ENV, GIT_ALLOW_PROTOCOL="ssh", GIT_SSH_COMMAND="sleep 30;"):
            self.assertIsNone(newer.git("/", "ls-remote", "ssh://host/x", timeout=1))
        self.assertLess(time.monotonic() - start, 5)

    def test_entry(self):
        text = "[update_manager X]\ntype: git_repo\norigin: https://github.com/a/x.git\npath: ~/x"
        self.assertEqual(newer.update_entry(text, {"origin": "https://github.com/me/x.git", "branch": "dev"}),
                         "[update_manager X]\ntype: git_repo\norigin: https://github.com/me/x.git\npath: ~/x\nprimary_branch: dev")
        for origin in ("https://github.com/a/x.git", "git@github.com:a/x", "https://github.com/a/x"):
            self.assertEqual(newer.GITHUB.match(origin).group(1), "a/x")


if __name__ == "__main__":
    unittest.main()

"""Printer and Moonraker config files: scanning, managed includes, backups.

What Klippantry adds lives in its own folder, <config>/klippantry/, one file
per add-on, pulled in by one [include] line. Removing an add-on is deleting
its file. A user can also switch off individual controller sections.
"""
import difflib
import fnmatch
import glob
import os
import re
import shutil
import time
from pathlib import Path

from .util import UserError, expand, read_json, write_json, write_text

SECTION = re.compile(r"^\[([^\]]+)\]", re.M)
SAVED = re.compile(r"^#\*# \[([^\]]+)\]")     # Klipper's SAVE_CONFIG block
SENSOR_OFF = re.compile(r"^(?:#kp-off# [0-9a-f]{16} |[ \t]*#[# \t]*)\[((?:adxl345|lis2dw|lis3dh|mpu9250|icm20948|"
                        r"resonance_tester)(?:[ \t][^\]\n]*)?)\]", re.M)
BACKUP_NAME = re.compile(r"^\d{8}-\d{6}-[a-z0-9-]*$")
SAVED_COPY = re.compile(r"^.+-\d{8}_\d{6}\.cfg$")     # what Klipper leaves at every SAVE_CONFIG
AUTO = re.compile(r"^\d{8}-\d{6}-auto(-\d+)?$")
MAIN = ("printer.cfg", "moonraker.conf")
FOLDER = "klippantry"
MOST_VISITS = 500
LARGEST = 2_000_000          # bytes; no configuration is that long
KEEP_BACKUPS = 30           # of those before a change, and as many automatic ones
MANIFEST = ".klippantry.json"
EXTRA = ".klippantry-includes.json"
ABOUT = ".klippantry-about.json"
MARK = "# Managed by Klippantry"
HEADER = (MARK + " (add-on: %s). You can edit the values;\n"
          "# the file is deleted when the add-on is removed.\n\n")


def sections(text):
    """Section names in a config text, comments ignored."""
    return [" ".join(m.group(1).split()) for m in SECTION.finditer(text or "")]


def from_subfolder(text):
    """Snippets are written for the config folder; ours sit one level below."""
    return re.sub(r"^\[include\s+(?![/~.])", "[include ../", text, flags=re.M)


def difference(old, new, around=2):
    """The changed lines with a few unchanged ones around them."""
    # The same start and end are left out first: long files take very long otherwise.
    least, head, tail = min(len(old), len(new)), 0, 0
    while head < least and old[head] == new[head]:
        head += 1
    while tail < least - head and old[-1 - tail] == new[-1 - tail]:
        tail += 1
    head, tail = max(0, head - around), max(0, tail - around)
    parts = old[head:len(old) - tail], new[head:len(new) - tail]
    result = []
    length = sum(map(len, parts))
    if length > 8000:               # nobody reads that line by line
        groups = [[("replace", 0, len(parts[0]), 0, len(parts[1]))]]
    else:
        groups = difflib.SequenceMatcher(None, *parts, autojunk=length > 3000).get_grouped_opcodes(around)
    for group in groups:
        if result:
            result.append(None)
        for kind, a, b, c, d in group:
            a, b, c, d = a + head, b + head, c + head, d + head
            if kind == "equal":
                result += [[" ", a + i + 1, c + i + 1, old[a + i]] for i in range(b - a)]
                continue
            result += [["-", i + 1, None, old[i]] for i in range(a, b)]
            result += [["+", None, i + 1, new[i]] for i in range(c, d)]
    return result


def expected(pattern, files):
    """Files known by their text only, because a restore is still to write them, that an include would find."""
    parts = Path(os.path.normpath(pattern)).parts
    result = set()
    for path in files:
        have = Path(os.path.normpath(path)).parts
        if (len(have) == len(parts) and not path.is_file()
                and all(fnmatch.fnmatchcase(h, p) and (h[0] != "." or p[0] == ".") for h, p in zip(have, parts))):
            result.add(path)
    return result


class Configs:
    def __init__(self, config_dir, backup_dir, needed=set):
        self.dir = Path(config_dir)
        self.backup_dir = Path(backup_dir)
        self.needed = needed        # names of backups that must stay

    @property
    def folder(self):
        folder = self.dir / FOLDER
        if folder.is_symlink():
            raise UserError("folder_is_link", 409, path=str(folder))
        return folder

    # ---- reading ----------------------------------------------------------
    def _walk(self, start, seen, includes=None, visit=None, files=None):
        """Files reachable from `start` through [include] lines."""
        path = Path(start)
        real = path.resolve()
        known = files is not None and path in files
        if real in seen or not known and not path.is_file():
            return
        if files is not None:       # the same files again and again, or huge ones: enough is enough
            size = len(files[path]) if known else path.stat().st_size
            seen[None] = seen.get(None, 0) + 1 + size // 20_000
            if seen[None] > MOST_VISITS:
                return
        seen[real] = path
        if known:
            text = files[path]
        else:
            text = path.read_text(encoding="utf-8", errors="replace")
            if files is not None:
                files[path] = text
        for number, line in enumerate(text.splitlines(), 1):
            match = SECTION.match(line) or SAVED.match(line)
            name = " ".join(match.group(1).split()) if match else None
            if visit:
                visit(path, number, name, line)
            if name and name.startswith("include ") and not line.startswith("#"):
                # As in Klipper's configfile.py: two spaces in a name are two spaces, "*" skips hidden files.
                pattern = match.group(1).strip().split(None, 1)[1]
                base = Path("/") if pattern.startswith("/") else path.parent
                found = [Path(p) for p in sorted(glob.glob(os.path.join(str(path.parent), pattern)))]
                if files is not None:
                    found = sorted(set(found) | expected(os.path.join(str(path.parent), pattern), files))
                if includes is not None:
                    includes[base, pattern.lstrip("/")] = found
                for sub in found:
                    self._walk(sub, seen, includes, visit, files)
        # Klipper expands repeated includes in place. Only cycles are skipped.
        if files is not None:
            del seen[real]

    def active(self, main, visit=None, files=None):
        """{section name: [(file, line)]} of everything Klipper/Moonraker loads."""
        result = {}

        def record(path, number, name, line):
            if name:
                result.setdefault(name, []).append((str(path), number))
            if visit:
                visit(path, number, name, line)

        self._walk(self.dir / main, {}, visit=record, files=files)
        return result

    def places(self):
        """Where every section stands, for opening it in the editor."""
        result = []
        for main in MAIN:
            for name, found in self.active(main).items():
                for file, line in found:
                    path = Path(os.path.normpath(file))
                    if self.dir in path.parents and not name.startswith("include "):
                        result.append({"name": name, "file": str(path.relative_to(self.dir)), "line": line})
        return result

    def sensor_off(self):
        """An accelerometer the user has commented out between measurements:
        {"file": ..., "sections": [...]}, or None."""
        seen = {}
        self._walk(self.dir / "printer.cfg", seen)
        for path in seen.values():
            text = path.read_text(encoding="utf-8", errors="replace")
            names = [" ".join(m.split()) for m in SENSOR_OFF.findall(text)]
            if any(not n.startswith("resonance") for n in names):
                return {"file": path.name, "sections": list(dict.fromkeys(names))}
        return None

    def shaper_file(self):
        """The included file that sets the input shaper, or None. Klipper's
        SAVE_CONFIG refuses to replace values outside printer.cfg."""
        for file, number in self.active("printer.cfg").get("input_shaper", []):
            path = Path(file)
            if path.name == "printer.cfg" and path.parent == self.dir:
                continue
            for line in path.read_text(encoding="utf-8", errors="replace").splitlines()[number:]:
                if line.startswith("["):
                    break
                if line.startswith("shaper_"):
                    return path.name
        return None

    # ---- managed files ----------------------------------------------------
    def _include(self, main, line):
        path = self.dir / main
        text = path.read_text(encoding="utf-8") if path.exists() else ""
        if line.strip("[]") in sections(text):
            return
        # First in the file: the user's own later sections then always win.
        write_text(path, line + "\n" + text)

    def managed_path(self, addon, suffix):
        return self.folder / (addon + suffix)

    def _free_path(self, addon, suffix):
        path = self.managed_path(addon, suffix)
        if os.path.lexists(path) and not self._is_ours(path):
            raise RuntimeError("%s exists and is not Klippantry's. Move it "
                               "away first." % path)
        return path

    def put_klipper(self, addon, text):
        path = self._free_path(addon, ".cfg")
        write_text(path, HEADER % addon + from_subfolder(text).strip() + "\n")
        self._include("printer.cfg", "[include %s/*.cfg]" % FOLDER)
        return path

    def put_moonraker(self, addon, text):
        # Moonraker, unlike Klipper, refuses a pattern without any match.
        base = self.folder / "_base.conf"
        if not base.exists():
            write_text(base, "# Keeps Klippantry's include line valid.\n")
        path = self._free_path(addon, ".conf")
        old = path.read_text(encoding="utf-8", errors="surrogateescape") if path.exists() else ""
        # Settings of the add-on that are there already stay.
        keep = old.strip() and not set(sections(old)) & set(sections(text))
        write_text(path, (old.rstrip() + "\n\n" if keep else HEADER % addon) + text.strip() + "\n",
                   errors="surrogateescape")
        self._include("moonraker.conf", "[include %s/*.conf]" % FOLDER)
        return path

    def drop(self, addon):
        gone = []
        for suffix in (".cfg", ".conf"):
            path = self.managed_path(addon, suffix)
            if self._is_ours(path):
                path.unlink()
                gone.append(path)
        return gone

    def dead_updaters(self, folder):
        """Update entries for a folder that is gone make Moonraker complain.
        A project's own installer may have written them.
        Returns [(path, text now, text without them)]."""
        seen, result = {}, []
        self._walk(self.dir / "moonraker.conf", seen)
        for path in seen.values():
            text = path.read_text(encoding="utf-8", errors="surrogateescape")
            heads = [m.start() for m in SECTION.finditer(text)] + [len(text)]
            new = text[:heads[0]]
            for start, end in zip(heads, heads[1:]):
                part = text[start:end]
                target = re.search(r"^path\s*[:=]\s*(.+?)\s*$", part, re.M)
                if (part.startswith("[update_manager ") and target
                        and expand(target[1]) == Path(folder)):
                    # Comments may already belong to the next section.
                    part = "".join(line for line in part.splitlines(True)
                                   if line.startswith("#"))
                new += part
            if new != text:
                result.append((path, text, new))
        return result

    @staticmethod
    def _is_ours(path):
        return (path.suffix in (".cfg", ".conf") and path.is_file()
                and not path.is_symlink() and path.read_text(
                    encoding="utf-8", errors="replace").startswith(MARK))

    # ---- backups ----------------------------------------------------------
    def _files(self):
        for path in sorted(self.dir.rglob("*")):
            rel = path.relative_to(self.dir)
            if any(part.startswith(".") for part in rel.parts):
                continue
            if (path.suffix in (".cfg", ".conf") and path.is_file()
                    and (not path.is_symlink() or str(rel) in MAIN)
                    and path.stat().st_size < LARGEST):
                yield rel

    def backup(self, reason, keep=None, title=""):
        stamp = time.strftime("%Y%m%d-%H%M%S")
        name = "%s-%s" % (stamp, re.sub(r"[^a-z0-9-]+", "-", reason.lower()))
        target, extra = self.backup_dir / name, 1
        while target.exists():
            extra += 1
            target = self.backup_dir / ("%s-%d" % (name, extra))
        target.mkdir(parents=True)
        for rel in self._files():
            (target / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(self.dir / rel, target / rel)
        # Of linked files only the link is kept; what it shows is not ours.
        write_json(target / MANIFEST, {
            str(p.relative_to(self.dir)): os.readlink(p)
            for p in self.dir.rglob("*") if p.is_symlink()})
        write_json(target / ABOUT, {"title": title, "real": {
            m: str((self.dir / m).resolve()) for m in MAIN if (self.dir / m).is_symlink()}})
        auto = lambda path: AUTO.search(path.name) is not None
        same = [p for p in sorted(self._backups()) if auto(p) == auto(target)]
        needed = self.needed()
        for old in same[:-KEEP_BACKUPS]:
            if old.name != keep and old.name not in needed:
                shutil.rmtree(old, ignore_errors=True)
        return target.name

    def keep_includes(self, name, paths):
        """A board job can also touch includes outside the usual .cfg files."""
        folder = self.backup_dir / name
        extra = {}
        for path in paths:
            real = path.resolve()
            if self.dir.resolve() in real.parents:
                saved = folder / real.relative_to(self.dir.resolve())
                if saved.is_file():
                    if saved.read_bytes() != real.read_bytes():
                        raise UserError("board_changed", 409)
                    continue
            extra[str(real)] = real.read_bytes().decode("utf-8", "surrogateescape")
        if extra:
            write_json(folder / EXTRA, extra)

    def backup_changed(self):
        """Once a day, when something else edited the files: the owner, SAVE_CONFIG, an installer."""
        newest = max(self._backups(), default=None)
        if newest is None:
            return self.backup("auto")
        if time.time() - newest.stat().st_ctime < 86400:
            return None
        saved = {p.relative_to(newest) for p in newest.rglob("*")
                 if p.is_file() and p.name not in (MANIFEST, EXTRA, ABOUT)}
        now = set(self._files())
        # Klipper's own copies come with every SAVE_CONFIG and change nothing.
        if ({p for p in saved ^ now if not SAVED_COPY.match(p.name)}
                or any((newest / p).read_bytes() != (self.dir / p).read_bytes() for p in saved & now)):
            return self.backup("auto")
        return None

    def backup_sometimes(self, reason):
        """For the editor: one copy per hour of editing is enough."""
        newest = max(self._backups(), default=None)
        if newest is None or time.time() - newest.stat().st_ctime > 3600:
            self.backup(reason)

    def _backups(self):
        if not self.backup_dir.is_dir():
            return []
        return [p for p in self.backup_dir.iterdir()
                if BACKUP_NAME.match(p.name) and p.is_dir()
                and not p.is_symlink()]

    def list_backups(self):
        return [{"name": p.name, "title": read_json(p / ABOUT, {}).get("title", ""),
                 "files": sum(1 for f in p.rglob("*")
                              if f.is_file() and f.name not in (MANIFEST, ABOUT))}
                for p in sorted(self._backups(), reverse=True)]

    def delete_backups(self, names):
        """Returns the names that are gone. Those of a change that is not settled stay."""
        needed = self.needed()
        found = [p for p in self._backups() if p.name in names]
        if not found:
            raise UserError("no_such_backup", 404)
        free = [p for p in found if p.name not in needed]
        if not free:
            raise UserError("backup_needed", 409)
        for path in free:
            shutil.rmtree(path)
        return sorted(p.name for p in free)

    def restore_plan(self, name, only=None):
        """What putting back this backup would do, or `only` one file of it, before anything is written:
        [{"file", "state", "path", "old", "new"}] with the bytes now and then; None: no such file."""
        source = self.backup_dir / name
        if source not in self._backups():
            raise UserError("no_such_backup", 404)
        links = read_json(source / MANIFEST, {})
        real = read_json(source / ABOUT, {}).get("real", {})
        saved = {p.relative_to(source): p for p in source.rglob("*")
                 if p.is_file() and p.name not in (MANIFEST, EXTRA, ABOUT)}
        root, plan = self.dir.resolve(), []

        def plain(rel):
            """Nothing on the way to the file may lead out of the folder."""
            return ".." not in rel.parts and not rel.is_absolute() and (self.dir / rel).parent.resolve() == root / rel.parent

        def put(file, path, new, state=None, link=None, mode=None):
            old = path.read_bytes() if path.is_file() else None
            if old != new or link:
                plan.append({"file": str(file), "path": path, "old": old, "new": new, "link": link, "mode": mode,
                             "state": state or ("gone" if old is None else "changed")})

        relinked, texts = {}, {}
        for rel, goal in sorted(links.items()):
            path = self.dir / rel
            if plain(Path(rel)) and not os.path.lexists(path) and (path.parent / goal).exists():
                put(rel, path, None, "gone", link=goal)
                relinked[rel] = (path.parent / goal).resolve()
        for rel, copy in sorted(saved.items()):
            path = self.dir / rel
            # Klipper's own copies change nothing.
            if SAVED_COPY.match(rel.name) or not plain(rel):
                continue
            if str(rel) in relinked:
                path = relinked[str(rel)]
                texts[self.dir / rel] = copy.read_text(encoding="utf-8", errors="replace")
            elif path.is_symlink():
                # Through a link only if it still points where it did.
                if links.get(str(rel)) != os.readlink(path):
                    continue
                path = path.resolve()
            # One link may lead to another, and that one somewhere else by now.
            if str(path) != real.get(str(rel), str(path)):
                continue
            # What the backup before this one would not hold is left alone.
            if path.is_dir() or path.is_file() and path.stat().st_size >= LARGEST:
                continue
            put(rel, path, copy.read_bytes(), mode=copy.stat().st_mode & 0o777)
        if self.folder.is_dir():
            for path in sorted(self.folder.iterdir()):
                rel = path.relative_to(self.dir)
                if rel not in saved and self._is_ours(path):
                    put(rel, path, None, "ours")
        # Files outside the folder: those in use now, and those in use again afterwards.
        extra = read_json(source / EXTRA, {})
        if extra:
            texts.update({i["path"]: i["new"].decode("utf-8", "replace") for i in plan if i["new"] is not None})
            used = {}
            self._walk(self.dir / "printer.cfg", used)
            self._walk(self.dir / "printer.cfg", {}, files=dict(texts),
                       visit=lambda path, *_: used.setdefault(path.resolve(), path))
            done = {i["path"] for i in plan}
            for path in used:
                if str(path) in extra and path not in done:
                    put(path, path, extra[str(path)].encode("utf-8", "surrogateescape"))
        if only is not None:
            known = {i["file"] for i in plan}.union(map(str, saved), links, extra)
            if only not in known:
                raise UserError("bad_request")
            plan = [i for i in plan if i["file"] == only]
        return plan

    def unrestored(self, name):
        """Files of the backup that a restore has left alone: too large now, or behind another link."""
        source = self.backup_dir / name
        return [str(rel) for rel in sorted(p.relative_to(source) for p in source.rglob("*") if p.is_file())
                if rel.name not in (MANIFEST, EXTRA, ABOUT) and not SAVED_COPY.match(rel.name)
                and not ((self.dir / rel).is_file() and (self.dir / rel).read_bytes() == (source / rel).read_bytes())]

    def differences(self, name):
        """`restore_plan` for the page, and the files that are new since: [{"file", "state", "lines"}].
        A line is [kind, old number, new number, text]; None parts two places."""
        read = lambda data: (data or b"").decode("utf-8", "replace").splitlines()
        result = [{"file": i["file"], "state": i["state"],
                   "lines": [["-", 1, None, "-> " + i["link"]]] if i["link"] else difference(read(i["new"]), read(i["old"]))}
                  for i in self.restore_plan(name)]
        source = self.backup_dir / name
        for rel in self._files():
            path = self.dir / rel
            if ((source / rel).is_file() or SAVED_COPY.match(rel.name) or path.is_symlink()
                    or any(r["file"] == str(rel) for r in result)):
                continue
            result.append({"file": str(rel), "state": "new", "lines": difference([], read(path.read_bytes()))})
        return sorted(result, key=lambda r: r["file"])

    def carry_out(self, plan):
        for item in plan:
            now = item["path"].read_bytes() if item["path"].is_file() else None
            if now != item["old"]:
                raise UserError("board_changed", 409)
        for item in plan:
            path = item["path"]
            path.parent.mkdir(parents=True, exist_ok=True)
            if item["link"]:
                os.symlink(item["link"], path)
            elif item["new"] is None:
                path.unlink()
            else:
                write_text(path, item["new"].decode("utf-8", "surrogateescape"), errors="surrogateescape",
                           mode=None if path.exists() else item["mode"])
        return [item["file"] for item in plan]

    def restore(self, name, only=None):
        """Put back every file of a backup; also undo our later additions."""
        return self.carry_out(self.restore_plan(name, only))

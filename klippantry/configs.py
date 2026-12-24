"""Printer and Moonraker config files: scanning, managed includes, backups.

What Klippantry adds lives in its own folder, <config>/klippantry/, one file
per add-on, pulled in by one [include] line. Removing an add-on is deleting
its file. A user can also switch off individual controller sections.
"""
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
MAIN = ("printer.cfg", "moonraker.conf")
FOLDER = "klippantry"
KEEP_BACKUPS = 30
MANIFEST = ".klippantry.json"
EXTRA = ".klippantry-includes.json"
MARK = "# Managed by Klippantry"
HEADER = (MARK + " (add-on: %s). You can edit the values;\n"
          "# the file is deleted when the add-on is removed.\n\n")


def sections(text):
    """Section names in a config text, comments ignored."""
    return [" ".join(m.group(1).split()) for m in SECTION.finditer(text or "")]


def from_subfolder(text):
    """Snippets are written for the config folder; ours sit one level below."""
    return re.sub(r"^\[include\s+(?![/~.])", "[include ../", text, flags=re.M)


class Configs:
    def __init__(self, config_dir, backup_dir):
        self.dir = Path(config_dir)
        self.backup_dir = Path(backup_dir)

    @property
    def folder(self):
        folder = self.dir / FOLDER
        if folder.is_symlink():
            raise UserError("folder_is_link", 409, path=str(folder))
        return folder

    # ---- reading ----------------------------------------------------------
    def _walk(self, start, seen, includes=None):
        """Files reachable from `start` through [include] lines."""
        path = Path(start)
        real = path.resolve()
        if real in seen or not path.is_file():
            return
        seen[real] = path
        text = path.read_text(encoding="utf-8", errors="replace")
        for name in sections(text):
            if name.startswith("include "):
                pattern = name[8:].strip()
                base = Path("/") if pattern.startswith("/") else path.parent
                try:
                    found = sorted(base.glob(pattern.lstrip("/")))
                except (ValueError, NotImplementedError):
                    continue
                if includes is not None:
                    includes[base, pattern.lstrip("/")] = found
                for sub in found:
                    self._walk(sub, seen, includes)

    def active(self, main):
        """{section name: [(file, line)]} of everything Klipper/Moonraker loads."""
        seen, result = {}, {}
        self._walk(self.dir / main, seen)
        for path in seen.values():
            lines = path.read_text(encoding="utf-8",
                                   errors="replace").splitlines()
            for number, line in enumerate(lines, 1):
                # Saved values count too: Klipper lets an included section
                # silently win over them.
                match = SECTION.match(line) or SAVED.match(line)
                if match:
                    name = " ".join(match.group(1).split())
                    result.setdefault(name, []).append((str(path), number))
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
        write_text(path, HEADER % addon + text.strip() + "\n")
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
                    and path.stat().st_size < 2_000_000):
                yield rel

    def backup(self, reason, keep=None):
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
        for old in sorted(self._backups())[:-KEEP_BACKUPS]:
            if old.name != keep:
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

    def extra_includes(self, name):
        folder = self.backup_dir / name
        if folder not in self._backups():
            raise UserError("no_such_backup", 404)
        extra = read_json(folder / EXTRA, {})
        if not extra:
            return {}
        # A link may have changed since the backup. Only restore files
        # that are still part of this printer's active include tree.
        active = {}
        self._walk(self.dir / "printer.cfg", active)
        return {p: extra[str(p)] for p in active if str(p) in extra}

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
        return [{"name": p.name, "files": sum(
                    1 for f in p.rglob("*")
                    if f.is_file() and f.name != MANIFEST)}
                for p in sorted(self._backups(), reverse=True)]

    def restore(self, name):
        """Put back every file of a backup; also undo our later additions."""
        source = self.backup_dir / name
        if source not in self._backups():
            raise UserError("no_such_backup", 404)
        links = read_json(source / MANIFEST, {})
        changed = []
        for rel, goal in sorted(links.items()):
            path = self.dir / rel
            if not os.path.lexists(path) and (path.parent / goal).exists():
                path.parent.mkdir(parents=True, exist_ok=True)
                os.symlink(goal, path)
                changed.append(rel)
        saved = {p.relative_to(source) for p in source.rglob("*")
                 if p.is_file() and p.name not in (MANIFEST, EXTRA)}
        for rel in sorted(saved):
            target = self.dir / rel
            if target.is_symlink():
                # Write through a link only if it still points where it did.
                if links.get(str(rel)) != os.readlink(target):
                    continue
                target = target.resolve()
            if (not target.exists()
                    or target.read_bytes() != (source / rel).read_bytes()):
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source / rel, target)
                changed.append(str(rel))
        if self.folder.is_dir():
            for path in self.folder.iterdir():
                rel = path.relative_to(self.dir)
                if rel not in saved and self._is_ours(path):
                    path.unlink()
                    changed.append(str(rel))
        for path, text in self.extra_includes(name).items():
            if path.read_bytes() != text.encode("utf-8", "surrogateescape"):
                write_text(path, text, errors="surrogateescape")
                changed.append(str(path))
        return changed

"""Reversible edits to the active printer.cfg include tree."""
import hashlib
import re
import secrets
from pathlib import Path

from .configs import SECTION
from .util import UserError, write_text

OFF = re.compile(r"^#kp-off# [0-9a-f]{16} ")
PROTECTED = ("printer", "mcu")


def blocks(lines):
    """Section, marker and half-open line range. Never cross SAVE_CONFIG."""
    name, marker, start = "", "", 0
    for i, line in enumerate(lines):
        if line.startswith("#*#"):
            yield name, marker, start, i
            return
        match = OFF.match(line)
        prefix = match[0] if match else ""
        head = SECTION.match(line[len(prefix):].lstrip())
        if head or prefix != marker:
            yield name, marker, start, i
            name = " ".join(head[1].split()) if head else ""
            start, marker = i, prefix
    yield name, marker, start, len(lines)


def active_files(printer):
    files = {}
    printer.configs._walk(printer.configs.dir / "printer.cfg", files)
    return files


def plan(printer, device):
    """Read paths from the include tree only. A preview is valid for one revision."""
    path = Path(device["file"])
    marker = device.get("marker", "")
    pin = re.compile(r"(?<!\w)" + re.escape(device["name"]) + r":\w+")
    files, refs, main = {}, [], None
    for file in active_files(printer).values():
        lines = file.read_bytes().decode("utf-8", "surrogateescape").splitlines(True)
        for section, prefix, start, end in blocks(lines):
            if not section or prefix != marker:
                continue
            reference = None
            protected = section.lower() in PROTECTED
            target = file == path and start < device["line"] <= end
            if target:
                if protected or section != device["section"]:
                    raise UserError("board_protected", 409)
                if device["managed"]:
                    if any(s.lower() in PROTECTED or m != marker and a < b
                           for s, m, a, b in blocks(lines)):
                        raise UserError("board_protected", 409)
                    start = 0
                    end = next((i for i, line in enumerate(lines) if line.startswith("#*#")), len(lines))
            elif file == path and device["managed"]:
                continue
            elif not marker:
                for i in range(start + 1, end):
                    line = lines[i].split("#")[0].split(";")[0]
                    if pin.search(line):
                        reference = i + 1
                        break
                if not reference:
                    continue
            part = dict(section=section, file=str(file), line=start + 1, end=end,
                        text="".join(lines[start:end]), protected=protected, reference=reference)
            files[file] = lines
            if target:
                main = part
            else:
                refs.append(part)
    if not main:
        raise UserError("board_changed", 409)
    revision = hashlib.sha256(repr((device, main, refs)).encode()).hexdigest()
    return dict(main=main, refs=refs, revision=revision), files


def changes(printer, device, body):
    preview, files = plan(printer, device)
    if body.get("revision") != preview["revision"]:
        raise UserError("board_changed", 409)
    action = body.get("action")
    marker = device.get("marker")
    if marker and not device["connected"]:
        raise UserError("board_gone", 409)
    if action not in ("on", "off", "remove") or bool(marker) != (action == "on"):
        raise UserError("bad_request")
    refs = preview["refs"]
    selected = list(range(len(refs))) if marker else body.get("refs", [])
    if not isinstance(selected, list) or not all(type(i) is int and 0 <= i < len(refs) for i in selected):
        raise UserError("bad_request")
    # The same tag links the controller to just the sections switched off with it.
    prefix = marker or "#kp-off# " + secrets.token_hex(8) + " "
    edits = {}
    for part in [preview["main"]] + [refs[i] for i in sorted(set(selected))]:
        if part["protected"]:
            raise UserError("board_protected", 409)
        path = Path(part["file"])
        lines = files[path]
        if path not in edits:
            edits[path] = lines.copy()
        if action == "remove" and device["managed"] and part is preview["main"]:
            if part["end"] != len(lines):
                raise UserError("board_protected", 409)
            edits[path] = None
            continue
        for i in range(part["line"] - 1, part["end"]):
            edits[path][i] = lines[i].removeprefix(prefix) if marker else prefix + lines[i]
    return {p: ("".join(files[p]), None if lines is None else "".join(lines))
            for p, lines in edits.items()}


def targets(printer, edits):
    paths = {p.resolve() for p in edits}
    return {p: {"klipper"} for p in printer.server.printers.values()
            if p == printer or paths.intersection(active_files(p))}


def apply(printer, job, backup, edits):
    for path, (old, _) in edits.items():
        if path.read_bytes() != old.encode("utf-8", "surrogateescape"):
            raise UserError("board_changed", 409)
    printer.configs.keep_includes(backup, edits)
    job.backup = backup
    for path, (_, new) in edits.items():
        if new is None:
            path.unlink()
        else:
            write_text(path, new, errors="surrogateescape")
        job.say(str(path))

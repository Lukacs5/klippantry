"""Reversible edits to the active printer.cfg include tree."""
import hashlib
import os
import re
import secrets
from fnmatch import fnmatch
from pathlib import Path

from .configs import SECTION, sections
from .util import UserError, write_text

OFF = re.compile(r"^#kp-off# [0-9a-f]{16} ")
PROTECTED = ("printer", "mcu")
# Options of an [mcu] that belong to its cable. Klipper refuses the serial ones on CAN.
LINK = ("serial", "baud", "restart_method", "canbus_uuid", "canbus_interface")
# A section the user has commented out by hand, not with our marker.
COMMENTED = "#"
HEAD = re.compile(r"([ \t]*#[# \t]*)\[([^\]\n]+)\][ \t]*(?:[#;].*)?$")
OPTION = re.compile(r"(\w+)[ \t]*[:=][ \t]*([^#;\r\n]*)")


def blocks(lines):
    """Section, marker and half-open line range. Never cross SAVE_CONFIG."""
    name, marker, start = "", "", 0
    for i, line in enumerate(lines):
        if line.startswith("#*# <------"):       # any other "#*#" line is a remark to Klipper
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


def options_of(lines, start, end):
    """Active options of one section with all their lines, as configparser reads them."""
    found, indent = [], 0
    for i in range(start, end):
        text = re.split("[#;]", lines[i], maxsplit=1)[0].rstrip()
        if not text.strip():
            continue
        depth = len(text) - len(text.lstrip())
        if found and depth > indent:
            found[-1]["rows"].append(i)
            found[-1]["value"] = (found[-1]["value"] + " " + text.strip()).strip()
            continue
        option = OPTION.match(text.strip())
        if option:
            indent = depth
            found.append(dict(name=option[1].lower(), value=option[2].strip(), rows=[i]))
    return found


def commented(lines):
    """Sections commented out by hand: name, comment prefix and the lines that
    belong to them. Remarks in between stay remarks."""
    for start, line in enumerate(lines):
        if line.startswith("#*#"):
            return
        head = HEAD.match(line.rstrip("\r\n"))
        if not head:
            continue
        prefix, rows, options, is_list = head[1], [start], {}, False
        for i in range(start + 1, len(lines)):
            line = lines[i]
            if not line.strip():
                if is_list:
                    continue
                break
            if (line.startswith("#*#") or not line.lstrip().startswith("#")
                    or HEAD.match(line.rstrip("\r\n"))):
                break
            text = line[len(prefix):] if line.startswith(prefix) else ""
            option = OPTION.match(text)
            if option:
                options[option[1].lower()] = option[2].strip()
                is_list = not option[2].strip()
                rows.append(i)
            elif (is_list and text[:1] in (" ", "\t") and text.strip()
                    and not text.lstrip().startswith("#")):
                rows.append(i)
        yield dict(section=" ".join(head[2].split()), prefix=prefix, rows=rows, options=options)


def chips(options):
    """Accelerometer sections a [resonance_tester] names."""
    return {" ".join(v.split()) for k, v in options.items() if k.startswith("accel_chip")}


def plan_commented(printer, device):
    """The controller, what uses its pins and the tester that names its sensor.
    A file may hold several variants of one section: the one after it counts."""
    path = Path(device["file"])
    pin = re.compile(r"(?<!\w)" + re.escape(device["name"]) + r":\w+")
    files, found, active, main = {}, [], set(), None
    for file in active_files(printer).values():
        lines = file.read_bytes().decode("utf-8", "surrogateescape").splitlines(True)
        files[file] = lines
        active.update(s.lower() for s, marker, _, _ in blocks(lines) if s and not marker)
        for block in commented(lines):
            block["file"] = file
            if file == path and device["line"] - 1 in block["rows"]:
                main = block
            else:
                found.append(block)
    if not main or main["section"] != device["section"]:
        raise UserError("board_changed", 409)

    def nearest(blocks_):
        def rank(b):
            distance = b["rows"][0] - main["rows"][0]
            return b["file"] != path, distance < 0, abs(distance)
        best = {}
        for block in sorted(blocks_, key=rank):
            best.setdefault(block["section"].lower(), block)
        return list(best.values())

    refs = nearest(b for b in found if any(
        pin.search(files[b["file"]][i][len(b["prefix"]):].split("#")[0]) for i in b["rows"][1:]))
    names = {b["section"] for b in refs}
    if any(b["section"].lower() in active or b["section"].lower() in PROTECTED for b in [main] + refs):
        raise UserError("board_taken", 409)
    if "resonance_tester" not in active and "resonance_tester" not in names:
        refs += nearest(b for b in found if b["section"] == "resonance_tester"
                        and chips(b["options"]) and chips(b["options"]) <= names)

    def part(block):
        start, end = block["rows"][0], block["rows"][-1] + 1
        return dict(section=block["section"], file=str(block["file"]), line=start + 1, end=end,
                    text="".join(files[block["file"]][start:end]), protected=False, reference=None,
                    rows=block["rows"], prefix=block["prefix"])
    main, refs = part(main), [part(b) for b in refs]
    revision = hashlib.sha256(repr((device, main, refs)).encode()).hexdigest()
    return dict(main=main, refs=refs, revision=revision), files


def active_files(printer):
    files = {}
    printer.configs._walk(printer.configs.dir / "printer.cfg", files)
    return files


def plan(printer, device):
    """Read paths from the include tree only. A preview is valid for one revision."""
    path = Path(device["file"])
    marker = device.get("marker", "")
    if marker == COMMENTED:
        return plan_commented(printer, device)
    pin = re.compile(r"(?<!\w)" + re.escape(device["name"]) + r":\w+")
    files, refs, main, testers = {}, [], None, []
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
            part = dict(section=section, file=str(file), line=start + 1, end=end,
                        text="".join(lines[start:end]), protected=protected, reference=reference)
            files[file] = lines
            if target:
                main = part
            elif marker or reference:
                refs.append(part)
            elif section == "resonance_tester":
                testers.append(part)
    if not main:
        raise UserError("board_changed", 409)
    # Klipper does not start with a tester whose accelerometer is gone either.
    names = {part["section"] for part in refs}
    for part in testers:
        for number, line in enumerate(part["text"].splitlines(), part["line"]):
            option = OPTION.match(line)
            if option and option[1].startswith("accel_chip") and " ".join(option[2].split()) in names:
                refs.append(dict(part, reference=number))
                break
    revision = hashlib.sha256(repr((device, main, refs)).encode()).hexdigest()
    return dict(main=main, refs=refs, revision=revision), files


def changes(printer, device, body):
    preview, files = plan(printer, device)
    if body.get("revision") != preview["revision"]:
        raise UserError("board_changed", 409)
    action = body.get("action")
    marker = device.get("marker")
    if action == "connect" and not marker:
        return connect(preview["main"], files, body["options"])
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
        if marker == COMMENTED:
            for i in part["rows"]:
                edits[path][i] = lines[i].removeprefix(part["prefix"])
            continue
        for i in range(part["line"] - 1, part["end"]):
            edits[path][i] = lines[i].removeprefix(prefix) if marker else prefix + lines[i]
    return {p: ("".join(files[p]), None if lines is None else "".join(lines))
            for p, lines in edits.items()}


def connect(main, files, options):
    """The same controller over another cable: swap its address, keep the rest."""
    path = Path(main["file"])
    lines = files[path]
    head = next(i for i in range(main["line"] - 1, main["end"]) if SECTION.match(lines[i].lstrip()))
    rows = [i for option in options_of(lines, head + 1, main["end"]) if option["name"] in LINK
            for i in option["rows"]]
    if main["protected"] or not rows:
        raise UserError("board_protected", 409)
    new = lines.copy()
    first = lines[rows[0]]
    end = "\r\n" if first.endswith("\r\n") else "\n"
    margin = first[:len(first) - len(first.lstrip())]
    for i in rows:                  # remarks behind the old values stay
        remark = re.search("[#;].*", lines[i])
        new[i] = margin + remark[0].rstrip() + end if remark else ""
    new[rows[0]] = "".join("%s%s: %s%s" % (margin, *option, end) for option in options) + new[rows[0]]
    return {path: ("".join(lines), "".join(new))}


def targets(printer, edits):
    paths = {p.resolve() for p in edits}
    return {p: {"klipper"} for p in printer.server.printers.values()
            if p == printer or paths.intersection(active_files(p))
            or any(will_load(p, new) for new, (old, _) in edits.items() if old is None)}


def will_load(printer, new):
    """Does this printer's configuration include the file as soon as it is there?"""
    for path in active_files(printer).values():
        for name in sections(path.read_text(encoding="utf-8", errors="replace")):
            if not name.lower().startswith("include "):
                continue
            pattern = Path(name[8:].strip())
            base = Path("/") if pattern.is_absolute() else path.parent
            folder = str(pattern.parent).lstrip("/")
            try:
                # The folder may not be there yet either.
                places = [Path(os.path.normpath(base / folder)), *([] if folder in ("", ".") else base.glob(folder))]
                if fnmatch(new.name, pattern.name) and any(p.resolve() == new.parent.resolve() for p in places):
                    return True
            except (ValueError, NotImplementedError):
                continue
    return False


def apply(printer, job, backup, edits):
    for path, (old, _) in edits.items():
        if (path.read_bytes() if path.exists() else None) != (
                None if old is None else old.encode("utf-8", "surrogateescape")):
            raise UserError("board_changed", 409)
    printer.configs.keep_includes(backup, [p for p, (old, _) in edits.items() if old is not None])
    job.backup = backup
    for path, (_, new) in edits.items():
        if new is None:
            path.unlink()
        else:
            write_text(path, new, errors="surrogateescape")
        job.say(str(path))

"""Keeps a measured number in the configuration, on the line where the old one stands.

Klipper's SAVE_CONFIG only saves what its own calibrations found, and refuses
even that when the old value is in an included file.
"""
import difflib
import hashlib
import math
import re

from .boardedit import active_files, blocks, options_of
from .probesetup import SAVED, split_saved, text_of
from .util import UserError

HEATER = r"(extruder\d*|heater_bed|heater_generic \S.*)"
# section, {option: (least, most)}, with "whole" behind it for whole numbers; or the words it may be
ALLOWED = [
    (r"extruder\d*|extruder_stepper \S.*", {"rotation_distance": (0.1, 1000), "pressure_advance": (0, 10)}),
    (HEATER, {"pid_kp": (0, 1e5), "pid_ki": (0, 1e5), "pid_kd": (0, 1e6), "control": ("pid",)}),
    (r"tmc\d+ \S.*", {"run_current": (0.01, 20)}),
    (r"load_cell( \S.*)?|load_cell_probe", {"counts_per_gram": (1, 1e6), "reference_tare_counts": (-2**31, 2**31, "whole")}),
]
# Klipper has no command that sets these to a given number, so they may also be changed in its SAVE_CONFIG block.
IN_BLOCK = re.compile(r"load_cell( \S.*)?|load_cell_probe")
ROW = re.compile(r"^(\s*[^:=\s]+\s*[:=]\s*)([^#;]*?)(\s*(?:[#;].*)?)$", re.S)


def check(section, values, more=()):
    """`more`: what the panels of add-ons may set, in the form of ALLOWED."""
    if not isinstance(section, str) or not isinstance(values, dict) or not values:
        raise UserError("bad_request")
    result = {}
    for name, value in values.items():
        limits = next((o[name] for s, o in [*ALLOWED, *more] if re.fullmatch(s, section) and name in o), None)
        if limits is None:
            raise UserError("bad_request")
        if isinstance(limits[0], str):
            if value not in limits:
                raise UserError("bad_request")
            result[name] = value
            continue
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) \
                or not limits[0] <= value <= limits[1] or "whole" in limits and value != int(value):
            raise UserError("tune_value", 400, option=name)
        result[name] = ("%.4f" % value).rstrip("0").rstrip(".")
    return result


def look(printer, section, names, texts=None):
    """(texts, places of the section, {option: [(path, rows, value)]}, options in the SAVE_CONFIG block)"""
    texts = texts or {p: text_of(p) for p in active_files(printer).values()}
    places, found, saved = [], {}, set()
    for path, text in texts.items():
        lines = text.splitlines(True)
        for name, marker, start, end in blocks(lines):
            if marker or name.lower() != section.lower():
                continue
            places.append((path, start))
            for option in options_of(lines, start + 1, end):
                if names is None or option["name"] in names:
                    found.setdefault(option["name"], []).append((path, option["rows"], option["value"]))
        for name, rows in split_saved(lines)[1] if path.name == "printer.cfg" else []:
            if name.lower() == section.lower():
                rows = [r[4:] for r in rows[1:]]
                saved.update(o["name"] for o in options_of(rows, 0, len(rows)) if names is None or o["name"] in names)
    return texts, places, found, saved


def saved_values(texts, section):
    """{option: value} of a section in the SAVE_CONFIG block."""
    result = {}
    for path, text in texts.items():
        for name, rows in split_saved(text.splitlines(True))[1] if path.name == "printer.cfg" else []:
            if name.lower() == section.lower():
                rows = [r[4:] for r in rows[1:]]
                result.update((o["name"], o["value"]) for o in options_of(rows, 0, len(rows)))
    return result


def set_saved(lines, section, option, value):
    inside = False
    for i, line in enumerate(lines):
        head = SAVED.match(line)
        if head:
            inside = " ".join(head[1].split()).lower() == section.lower()
        elif inside and re.match(r"#\*# %s\s*[:=]" % re.escape(option), line, re.I):
            end = line[len(line.rstrip("\r\n")):]
            lines[i] = "#*# %s = %s%s" % (option, value, end)


def label(printer, path):
    folder = printer.configs.dir
    return str(path.relative_to(folder)) if folder in path.parents else str(path)


# Only the on/off control knows this option; Klipper refuses it next to `control: pid`.
WATERMARK = "max_delta"


def where(printer, section, names):
    """Where these options are, for choosing between SAVE_CONFIG and `plan`."""
    _, _, found, saved = look(printer, section, {*names, WATERMARK})
    main = printer.configs.dir / "printer.cfg"
    outside = sorted({label(printer, p) for name, places in found.items() if name != WATERMARK
                      for p, _, _ in places if p != main})
    return {"outside": outside, "saved": sorted(saved - {WATERMARK}),
            "write": bool(outside or WATERMARK in found)}


def plan(printer, section, values, more=()):
    """Returns ({path: (old, new)}, [changed lines for the page], mark of exactly this change)."""
    values = check(section, values, more)
    texts, places, found, saved = look(printer, section, None)
    if not places:
        raise UserError("tune_no_section", 409, section=section)
    in_block = saved & set(values)
    if in_block and not IN_BLOCK.fullmatch(section):
        raise UserError("tune_saved", 409, option=", ".join(sorted(saved & set(values))))
    new = {p: t.splitlines(True) for p, t in texts.items()}
    missing = []
    for name, value in values.items():
        if name in in_block:        # Klipper takes this one, whatever the files say
            for path in texts:
                if path.name == "printer.cfg":
                    set_saved(new[path], section, name, value)
            continue
        spots = found.get(name, [])
        # Which of two lines counts depends on the order of the files: the owner must clear that up.
        if len(spots) > 1:
            raise UserError("tune_twice", 409, option=name, files=", ".join(sorted({p.name for p, _, _ in spots})))
        if not spots:
            missing.append((name, value))
            continue
        path, rows, _ = spots[0]
        line = new[path][rows[0]]
        end = line[len(line.rstrip("\r\n")):]
        match = ROW.match(line.rstrip("\r\n"))
        if len(rows) != 1 or not match:
            raise UserError("tune_line", 409, option=name, file=path.name)
        new[path][rows[0]] = match[1] + value + match[3] + end
    gone = found.get(WATERMARK, []) if values.get("control") == "pid" else []
    for path, rows, _ in gone:
        for i in rows:
            new[path][i] = "#" + new[path][i]
    if missing:
        path, start = places[0]
        head = new[path][start]
        end = "\r\n" if head.endswith("\r\n") else "\n"
        # Under an indented neighbour a line at the margin would swallow it.
        rows = [texts[path].splitlines(True)[r[0]] for spots in found.values() for p, r, _ in spots
                if p == path and r[0] > start]
        margin = re.match(r"[ \t]*", rows[0])[0] if rows else ""
        new[path][start] = head.rstrip("\r\n") + end + "".join("%s%s: %s%s" % (margin, *m, end) for m in missing)
    after = {p: "".join(lines) for p, lines in new.items()}
    # Read it back as Klipper would: the new numbers are there, and nothing else has changed.
    now = {o: [v for _, _, v in spots] for o, spots in look(printer, section, None, after)[2].items()}
    wanted = {o: [v for _, _, v in spots] for o, spots in found.items() if not (gone and o == WATERMARK)}
    wanted.update({o: [v] for o, v in values.items() if o not in in_block})
    kept = {**saved_values(texts, section), **{o: values[o] for o in in_block}}
    if now != wanted or saved_values(after, section) != kept:
        raise UserError("tune_line", 409, option=", ".join(values), file=places[0][0].name)
    edits, shown, mark = {}, [], hashlib.sha256()
    for path, text in sorted(after.items()):
        mark.update(("%s\0%s\0%s\0" % (path, path.resolve(), texts[path])).encode("utf-8", "surrogateescape"))
        if text == texts[path]:
            continue
        edits[path] = (texts[path], text)
        for line in difflib.unified_diff(texts[path].splitlines(), text.splitlines(), lineterm="", n=0):
            if re.match(r"[-+](?![-+]{2} )", line):
                shown.append({"file": label(printer, path), "line": line.encode("utf-8", "replace").decode()})
    return edits, shown, mark.hexdigest()

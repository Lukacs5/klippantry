"""What a new version asks of the configuration.

catalog/updates/*.json lists numbered steps for each project: an option got a new name, is
gone, or has other values. `when` names a text that a file of the project has from that
version on, so git tells which steps a version needs. Each step we carry out is written
down, and going back to the version before turns it round again.
"""
import json
import re
import time
from pathlib import Path

from .boardedit import active_files, blocks, options_of
from .catalog import repo_name
from .configs import SAVED
from .newer import git
from .probesetup import split_saved, text_of
from .util import read_json, write_json, write_text

NAME = re.compile(r"^((?:#\*# )?\s*)(\w+)(\s*[:=]\s*)(.*?)(\s*)$", re.S)


def flat(text):
    return " ".join((text or "").split())


def cruise_ratio(values):
    """As Klipper itself converted it while it still knew the old option."""
    return "%.4g" % (1 - min(1, float(values["max_accel_to_decel"]) / float(values["max_accel"])))


COMPUTE = {"cruise_ratio": cruise_ratio}


class Books:
    """What we know about the updates of each project."""

    def __init__(self, folder):
        self.items = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(Path(folder).glob("*.json"))]

    def of(self, name, folder):
        project = repo_name(folder) if folder else None
        for book in self.items:
            if name.lower() == book.get("part") or project and project in book.get("repos", []):
                return book
        return {}


class Version:
    """The files of one commit."""

    def __init__(self, folder, commit):
        self.folder, self.commit, self.known = folder, commit, {}

    def text(self, file):
        if file not in self.known:
            self.known[file] = self.commit and git(self.folder, "show", "%s:%s" % (self.commit, file), timeout=20) or ""
        return self.known[file]

    def wants(self, step):
        return flat(step["when"]["has"]) in flat(self.text(step["when"]["file"]))


def every_option(lines):
    """(section, option, in the SAVE_CONFIG block) of one file."""
    for name, marker, start, end in blocks(lines):
        if name and not marker:
            for option in options_of(lines, start + 1, end):
                yield name, option, False
    head, parts = split_saved(lines)
    at = len(head)
    for name, rows in parts:
        for option in options_of([r[4:] for r in rows], 1, len(rows)):
            yield name, dict(option, rows=[at + i for i in option["rows"]]), True
        at += len(rows)


def carry_out(texts, steps, writable=lambda path: True):
    """Returns (new texts, changes, what the owner has to look at)."""
    new, changes, by_hand = dict(texts), [], []
    for step in steps:
        section, found = re.compile(step.get("section", ".*"), re.I), {}
        for path, text in new.items():
            for name, option, saved in every_option(text.splitlines(True)):
                if section.fullmatch(name):
                    found.setdefault(name.lower(), []).append((path, option, saved))
        edits = {}
        for name, options in found.items():
            values = {o["name"]: o["value"] for _, o, _ in options}
            for path, option, saved in options:
                if step.get("text"):
                    hit = re.search(step["text"], option["value"])
                elif option["name"] != step["option"]:
                    continue
                else:
                    hit = option["value"] in step["values"] if "values" in step else True
                if not hit:
                    continue
                row = option["rows"][0]
                lines = new[path].splitlines(True)
                old = lines[row:option["rows"][-1] + 1]
                place = {"id": step["id"], "path": path, "line": row + 1, "section": name, "saved": saved,
                         "option": option["name"], "old": old, "what": step["what"]}
                if step.get("text"):
                    row = next((r for r in option["rows"] if re.search(step["text"], lines[r])), row)
                    place.update(line=row + 1, old=[lines[row]])
                after = None
                if not step.get("by_hand") and writable(path):
                    after = turned(step, old, [r - row for r in option["rows"]], values, saved)
                if after is None:
                    by_hand.append(place)
                else:
                    edits.setdefault(path, []).append(dict(place, new=after))
        for path, places in edits.items():
            lines = new[path].splitlines(True)
            for place in sorted(places, key=lambda p: -p["line"]):
                start = place["line"] - 1
                lines[start:start + len(place["old"])] = place["new"]
            new[path] = "".join(lines)
            changes += places
    return new, changes, by_hand


def turned(step, old, rows, values, saved):
    """The new lines, or None if that needs a person."""
    match = NAME.match(old[0])
    if not match:
        return None
    if "values" in step:
        # Whatever follows the value on its line stays.
        value = values[step["option"]]
        return [old[0].replace(value, step["values"][value], 1)] + old[1:] if value in match[4] else None
    names = [n for n in step.get("to", []) if n not in values]
    if not names:
        # Gone, or the new name is there already. In Klipper's own block nothing can be switched off.
        return None if saved else [("# " + line if i in rows else line) for i, line in enumerate(old)]
    if "compute" in step:
        try:
            value = COMPUTE[step["compute"]](values)
        except (KeyError, ValueError, ZeroDivisionError):
            return None
        value = match[4].replace(values[step["option"]], value, 1)
        return ["%s%s%s%s%s" % (match[1], names[0], match[3], value, match[5])]
    if len(names) > 1 and len(old) > 1:
        return None
    return ["%s%s%s%s%s" % (match[1], n, match[3], match[4], match[5]) for n in names] + old[1:]


def turn_back(texts, records, steps):
    """Undo our own changes: by name where only that changed, else by the very same lines."""
    known = {s["id"]: s for s in steps}
    back, exact, seen = [], [], set()
    for r in records:
        step = known.get(r["id"], {})
        if len(step.get("to", [])) == 1 and "compute" not in step and len(r["new"]) == len(r["old"]) \
                and not r["new"][0].startswith("# "):
            key = (r["id"], r["section"])
            if key not in seen:
                seen.add(key)
                back.append({"id": r["id"], "what": step["what"], "section": re.escape(r["section"]),
                             "option": step["to"][0], "to": [step["option"]]})
        else:
            exact.append(r)
    new, changes, _ = carry_out(texts, back)
    for r in reversed(exact):
        for path, text in new.items():
            lines, size = text.splitlines(True), len(r["new"])
            at = next((i for start, end in ranges(lines, r["section"], r["saved"])
                       for i in range(start, end - size + 1) if lines[i:i + size] == r["new"]), None)
            if at is not None:
                lines[at:at + size] = r["old"]
                new[path] = "".join(lines)
                changes.append(dict(r, path=path, line=at + 1, old=r["new"], new=r["old"], what=""))
                break
    return new, changes


def ranges(lines, section, saved):
    """Where a section stands."""
    if not saved:
        return [(start, end) for name, marker, start, end in blocks(lines) if not marker and name.lower() == section]
    heads = [i for i, line in enumerate(lines) if SAVED.match(line)] + [len(lines)]
    return [(a, b) for a, b in zip(heads, heads[1:]) if " ".join(SAVED.match(lines[a])[1].split()).lower() == section]


class Move:
    """What one printer's configuration needs for a version; `write` does it."""

    def __init__(self, printer, book, version, back=True):
        self.printer = printer
        self.path = printer.data / "migrations.json"
        steps = book.get("migrations", [])
        self.records = read_json(self.path, [])
        self.texts = {p: text_of(p) for p in active_files(printer).values()} if steps else {}
        mine = {s["id"] for s in steps}
        self.undone = [r for r in self.records if back and r["id"] in mine
                       and not version.wants(next(s for s in steps if s["id"] == r["id"]))]
        texts, self.changes = turn_back(self.texts, self.undone, steps)
        texts, changes, self.by_hand = carry_out(texts, [s for s in steps if version.wants(s)], self.writable)
        self.done, self.changes = changes, self.changes + changes
        self.new = {p: t for p, t in texts.items() if t != self.texts[p]}

    def writable(self, path):
        """Not what belongs to another project and is only linked here."""
        real, folder = path.resolve(), self.printer.configs.dir
        return folder.resolve() in real.parents or path == folder / "printer.cfg"

    def write(self):
        for path, text in self.new.items():
            write_text(path, text, errors="surrogateescape")

    def back(self):
        for path in self.new:
            write_text(path, self.texts[path], errors="surrogateescape")

    def remember(self):
        gone = [id(r) for r in self.undone]
        kept = [r for r in self.records if id(r) not in gone]
        kept += [{k: c[k] for k in ("id", "section", "option", "saved", "old", "new")}
                 | {"file": self.label(c["path"]), "date": time.time()} for c in self.done]
        if kept != self.records:
            write_json(self.path, kept)

    def label(self, path):
        folder = self.printer.configs.dir
        return str(path.relative_to(folder)) if folder in path.parents else str(path)

    def public(self):
        several = len(self.printer.server.printers) > 1
        row = lambda c: {"printer": self.printer.name if several else None, "id": c["id"], "file": self.label(c["path"]), "line": c["line"],
                         "section": c["section"], "what": c["what"], "old": "".join(c["old"][:3]).rstrip(),
                         "new": "".join(c.get("new", [])[:3]).rstrip()}
        return {"changes": [row(c) for c in self.changes], "by_hand": [row(c) for c in self.by_hand]}

    def told(self):
        """For the log."""
        p = self.public()
        return ["%s:%d  [%s]\n- %s\n+ %s" % (c["file"], c["line"], c["section"], c["old"].replace("\n", "\n- "),
                                            c["new"].replace("\n", "\n+ ")) for c in p["changes"]], \
            ["%s:%d  [%s]  %s" % (c["file"], c["line"], c["section"], c["what"]) for c in p["by_hand"]]


# Sections that say nothing about whether a note concerns this printer.
EVERYWHERE = {"printer", "mcu", "extruder", "heater_bed", "gcode_macro"}


def entries(text, pattern):
    heads = [m.start() for m in re.finditer(pattern, text, re.M)] + [len(text)]
    return [text[a:b].strip() for a, b in zip(heads, heads[1:])]


def notes(book, now, then, printers):
    """What the project itself wrote about changes between two versions, ours first."""
    about = book.get("notes")
    if not about:
        return []
    known = {flat(e)[:60] for e in entries(now.text(about["file"]), about["entry"])}
    if not known:
        return []
    names, text = set(), []
    for printer in printers:
        names |= {s.split()[0].lower() for s in printer.configs.active(about.get("main", "printer.cfg"))}
        text += [text_of(p) for p in active_files(printer).values()]
    text, result = "\n".join(text), []
    for entry in entries(then.text(about["file"]), about["entry"]):
        if flat(entry)[:60] in known:
            continue
        words = [w.strip("{}") for w in re.findall(r"`([^`]+)`", entry)]
        sections = {w[1:].split("]")[0].split()[0].lower() for w in words if re.match(r"\[\w", w)} - EVERYWHERE
        ours = sections & names if sections else any(len(w) > 5 and re.search(r"[_.=]", w) and w in text for w in words)
        # Links lead nowhere here.
        entry = re.sub(r"\[([^\]]+)\]\([^)\s]+\)", r"\1", entry).replace("`", "")
        result.append({"text": re.sub(r"(?<=\S)[ \t]*\n[ \t]*(?=[^\s*-])", " ", entry)[:3000], "ours": bool(ours)})
    return sorted(result, key=lambda n: not n["ours"])[:40]

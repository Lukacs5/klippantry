"""Pages for add-ons, described in catalog/panels/<add-on>.json.

A panel only names things: commands, options, values and folders. The page draws them, and the
service refuses every option and folder that no panel names. README, "Give an add-on its own page".
"""
import json
import logging
import os
import re
from pathlib import Path

from .util import UserError

log = logging.getLogger("klippantry")
PLACES = {"vibration", "motors", "thermal", "calibrate", "care", "spools"}
IMAGES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}
MOST = 200
WORD = re.compile(r"[a-z][a-z0-9_]*")
FIELD = re.compile(r"\{(\w+)\}")
TEXT = str
COMMON = {"type": TEXT, "title": TEXT, "text": TEXT, "each": TEXT}
# What a block must have and what it may have, besides COMMON.
BLOCKS = {
    "values": ({"items": list}, {}),
    "chart": ({"items": list}, {"unit": TEXT, "minutes": (int, float)}),
    "run": ({"label": TEXT, "gcode": TEXT}, {"params": list, "moves": bool, "heats": bool, "always": bool}),
    "readout": ({"label": TEXT, "gcode": TEXT, "match": TEXT, "columns": dict}, {}),
    "settings": ({"section": TEXT, "options": list}, {}),
    "files": ({"folder": TEXT, "match": TEXT}, {}),
    "steps": ({"steps": list}, {}),
}


def walk(blocks):
    for block in blocks:
        yield block
        for step in block.get("steps", []):
            yield from walk(step.get("blocks", []))


def _keys(what, thing, must, may):
    if not isinstance(thing, dict):
        raise ValueError("%s: not an object" % what)
    for key, kind in must.items():
        if key not in thing:
            raise ValueError("%s: %s is missing" % (what, key))
    for key, value in thing.items():
        kind = must.get(key, may.get(key))
        if kind is None:
            raise ValueError("%s: unknown %s" % (what, key))
        if not isinstance(value, kind) or isinstance(value, bool) and kind is not bool:
            raise ValueError("%s: wrong type of %s" % (what, key))


def _limits(what, item):
    """Exactly one of: a range, a list of choices, or on/off."""
    if "choices" in item:
        good = item["choices"] and all(isinstance(c, str) and re.fullmatch(r"[\w.+-]+", c) for c in item["choices"])
    elif item.get("switch"):
        good = "min" not in item and "max" not in item
    else:
        good = "min" in item and "max" in item and item["min"] <= item["max"]
    if not good:
        raise ValueError("%s: needs min and max, choices or switch" % what)


NUMBER = (int, float)
LIMITS = {"min": NUMBER, "max": NUMBER, "choices": list, "switch": bool, "whole": bool, "unit": TEXT, "hint": TEXT}


def check(panel, addon):
    """Raises ValueError with the place of the first mistake."""
    _keys(addon, panel, {"blocks": list}, {"title": TEXT, "places": list, "needs": list, "view": TEXT, "source": TEXT})
    if set(panel.get("places", [])) - PLACES:
        raise ValueError("%s: places can be %s" % (addon, ", ".join(sorted(PLACES))))
    if not re.fullmatch(r"[a-z-]*", panel.get("view", "")) or not panel.get("source", "https://").startswith("https://"):
        raise ValueError("%s: view or source" % addon)
    titles = {}
    for block in panel["blocks"]:
        if isinstance(block, dict) and block.get("title") and titles.setdefault(block["title"], block.get("each")) != block.get("each"):
            raise ValueError("%s: blocks titled %s must have the same each" % (addon, block["title"]))
    for block in walk(panel["blocks"]):
        kind = block.get("type") if isinstance(block, dict) else None
        what = "%s/%s %s" % (addon, kind, block.get("title") or block.get("label", "") if kind else "")
        if kind not in BLOCKS:
            raise ValueError("%s: type can be %s" % (what, ", ".join(BLOCKS)))
        must, may = BLOCKS[kind]
        _keys(what, block, must, {**COMMON, **may})
        if block.get("each") and not block["each"].endswith(" "):
            raise ValueError('%s: each ends with a space, like "led_effect "' % what)
        if kind == "files" and block.get("each"):
            raise ValueError("%s: no each here" % what)
        own = {"name"} if block.get("each") else set()
        for item in block.get("items", []):
            _keys(what, item, {"object": TEXT, "field": TEXT, "label": TEXT},
                  {"unit": TEXT, "digits": int, "scale": NUMBER})
        for param in block.get("params", []):
            _keys(what, param, {"name": TEXT, "label": TEXT, "default": (str, int, float)}, LIMITS)
            _limits(what, param)
            own.add(param["name"])
        if set(FIELD.findall(block.get("gcode", ""))) - own:
            raise ValueError("%s: a {blank} in gcode has no param" % what)
        for option in block.get("options", []):
            _keys(what, option, {"name": TEXT, "label": TEXT}, LIMITS)
            _limits(what, option)
            if not WORD.fullmatch(option["name"]):
                raise ValueError("%s: option %s" % (what, option["name"]))
        for step in block.get("steps", []):
            _keys(what, step, {"title": TEXT}, {"text": TEXT, "blocks": list})
        if kind == "readout" and (max(map(int, block["columns"]), default=0) > re.compile(block["match"]).groups
                                  or not block["columns"]):
            raise ValueError("%s: columns name groups of match" % what)
        if kind == "files" and (not block["folder"] or any(p in ("", ".", "..") for p in block["folder"].split("/"))
                                or ".." in block["match"] or block["match"].startswith("/")
                                or Path(block["match"]).suffix not in IMAGES):
            raise ValueError("%s: a folder below the configuration, and pictures in it" % what)
    return panel


class Panels:
    def __init__(self, folder, catalog):
        self.items = {}
        for path in sorted(Path(folder).glob("*.json")):
            try:        # one bad panel must not take the store away
                if path.stem not in catalog.items:
                    raise ValueError("%s: no such add-on" % path.stem)
                self.items[path.stem] = check(json.loads(path.read_text(encoding="utf-8")), path.stem)
            except (ValueError, TypeError, AttributeError) as exc:
                log.error("Panel left out: %s: %s", path.name, exc)
        self.blocks = {addon: list(walk(p["blocks"])) for addon, p in self.items.items()}
        # For tuned.check: section, {option: limits}
        self.options = [(self._section(b), {o["name"]: self._limit(o) for o in b["options"]})
                        for blocks in self.blocks.values() for b in blocks if b["type"] == "settings"]

    @staticmethod
    def _section(block):
        return r"\S.*".join(re.escape(part) for part in block["section"].split("{name}"))

    @staticmethod
    def _limit(option):
        if option.get("switch"):
            return ("True", "False")
        if "choices" in option:
            return tuple(option["choices"])
        return (option["min"], option["max"]) + (("whole",) if option.get("whole") else ())

    def shows(self, name):
        """Is this Klipper object on some panel? Then its values are wanted live."""
        return any(name == item["object"] or b.get("each") and name.startswith(b["each"])
                   for blocks in self.blocks.values() for b in blocks for item in b.get("items", [])) \
            or any(name == need for p in self.items.values() for need in p.get("needs", []))

    # ---- pictures an add-on has made ---------------------------------------
    def _folder(self, config_dir, addon, index):
        blocks = [b for b in self.blocks.get(addon, []) if b["type"] == "files"]
        if not 0 <= index < len(blocks):
            raise UserError("no_such_file", 404)
        folder = Path(config_dir) / blocks[index]["folder"]
        # A link may not lead out of the configuration folder.
        if Path(config_dir).resolve() not in folder.resolve().parents:
            raise UserError("no_such_file", 404)
        return blocks[index], folder

    def files(self, config_dir, addon, index):
        block, folder = self._folder(config_dir, addon, index)
        root, found = folder.resolve(), []
        for path in folder.glob(block["match"]):
            try:
                if path.is_file() and root in path.resolve().parents:
                    stat = path.stat()
                    found.append({"name": path.relative_to(folder).as_posix(), "time": stat.st_mtime, "size": stat.st_size})
            except OSError:         # just replaced by a newer one
                continue
        return sorted(found, key=lambda f: -f["time"])[:MOST]

    def file(self, config_dir, addon, index, name):
        """Only what `files` lists can be read."""
        if name not in {f["name"] for f in self.files(config_dir, addon, index)}:
            raise UserError("no_such_file", 404)
        folder = self._folder(config_dir, addon, index)[1].resolve()
        path = (folder / name).resolve()
        if folder not in path.parents or path.suffix not in IMAGES:
            raise UserError("no_such_file", 404)
        try:                        # the file just looked at, not a link put there since
            with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), "rb") as fh:
                return fh.read(), IMAGES[path.suffix]
        except OSError:
            raise UserError("no_such_file", 404) from None

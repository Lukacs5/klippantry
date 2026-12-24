"""Set up a bed scanner: its own sections, what homing and the mesh need, and the way back.

New sections go to one managed file. Lines of the user's files are never lost: they are
commented out with a mark, and what is added there carries a mark as well.
"""
import difflib
import hashlib
import itertools
import json
import math
import os
import re
from pathlib import Path

from .boardedit import active_files, blocks, options_of
from .configs import FOLDER, MARK, sections
from .util import UserError

NAME = "probe-setup"
HEADER = (MARK + " (probe set-up). You can edit the values;\n"
          "# undoing the set-up on the calibration page deletes this file.\n\n")
OFF = "#kp-probe# "         # a line we switched off
NEW = "  # kp-probe"        # a line we added
STASH = "#kp-saved# "       # a line taken out of Klipper's SAVE_CONFIG block
STATE = "#kp-setup# "
KINDS = {"probe", "bltouch", "smart_effector", "probe_eddy_current", "probe_eddy_ng", "probe_eddy_ng_plate",
         "probe_eddy_ng_tap", "temperature_probe",
         "beacon", "cartographer", "scanner", "idm", "load_cell_probe", "dockable_probe", "bdsensor"}
SENSORS = KINDS - {"probe_eddy_ng_plate", "probe_eddy_ng_tap", "temperature_probe"}
# Measured with the old probe, so wrong with the new one.
MEASURED = {"bed_mesh", "axis_twist_compensation"}
# Klipper's own test: with anything else in or before the block it reads none of it.
SAVE_LINE = "#*# <---------------------- SAVE_CONFIG ---------------------->"
SAVED = re.compile(r"^#\*# \[([^\]]+)\]")
SAVE_HEAD = ("\n" + SAVE_LINE + "\n"
             "#*# DO NOT EDIT THIS BLOCK OR BELOW. The contents are auto-generated.\n#*#\n")
SERIAL = re.compile(r"/dev/serial/by-(?:id|path)/[\w.:+-]+")
WORD = re.compile(r"\w{1,40}")
MARGIN = 10
DEEPEST = -2              # how far below the bed Z may be sent
LINKS = ("serial", "canbus_uuid", "canbus_interface", "i2c_mcu", "i2c_bus")


def kind(name):
    return (name.split() or [""])[0].lower()


def text_of(path):
    return path.read_bytes().decode("utf-8", "surrogateescape")


def fmt(value):
    text = ("%.3f" % value).rstrip("0").rstrip(".")
    return "0" if text == "-0" else text


# ---- Klipper's SAVE_CONFIG block ---------------------------------------------
def split_saved(lines):
    """(everything before the first saved section, [(name, lines)])."""
    heads = [i for i, line in enumerate(lines) if line.rstrip() == SAVE_LINE]
    if (len(heads) != 1 or any(line.startswith("#*# ") for line in lines[:heads[0]])
            or any(line.strip() and not re.match(r"#\*#( |$)", line.rstrip("\r\n")) for line in lines[heads[0]:])):
        return lines, []
    parts, start = [], None
    for i, line in enumerate(lines[heads[0]:], heads[0]):
        match = SAVED.match(line)
        if match:
            start = i if start is None else start
            parts.append((" ".join(match[1].split()), []))
        if parts:
            parts[-1][1].append(line)
    return (lines if start is None else lines[:start]), parts


def take_saved(lines, gone):
    """Take sections out of the block; of [stepper_z] only the endstop's place."""
    head, parts = split_saved(lines)
    kept, stash = [], []
    for name, rows in parts:
        if name.lower() == "stepper_z":
            place = [r for r in rows if re.match(r"#\*# position_endstop\s*[:=]", r)]
            if place:
                stash += rows[:1] + place
                rows = [r for r in rows if r not in place]
                if not any(r[3:].strip() for r in rows[1:]):
                    continue
            kept += rows
        elif gone(name):
            stash += rows
        else:
            kept += rows
    return head + kept, [r.rstrip("\r\n") for r in stash if r[3:].strip()]


def give_saved(lines, stash):
    if not stash:
        return lines
    if lines and not lines[-1].endswith("\n"):
        lines = lines[:-1] + [lines[-1] + "\n"]
    end = "\r\n" if lines and lines[0].endswith("\r\n") else "\n"
    if not any(line.rstrip() == SAVE_LINE for line in lines):
        lines = lines + [line.replace("\n", end) for line in SAVE_HEAD.splitlines(True)]
    for row in stash:
        # Klipper's own spacing between its sections.
        if SAVED.match(row) and lines[-1].strip() != "#*#":
            lines = lines + ["#*#" + end]
        lines = lines + [row + end]
    return lines


# ---- the files as they would be -----------------------------------------------
class Draft:
    def __init__(self, printer):
        self.printer = printer
        self.main = printer.configs.dir / "printer.cfg"
        self.path = printer.configs.managed_path(NAME, ".cfg")
        files = list(active_files(printer).values())
        self.real = {p.resolve(): p for p in files}
        self.active = self.path in files
        self.before = {p: text_of(p) for p in files}
        if self.main not in self.before:
            raise UserError("probe_no_config", 409)
        if self.path.exists() and self.path not in self.before:
            self.before[self.path] = text_of(self.path)
        self.files = {p: t.splitlines(True) for p, t in self.before.items() if p != self.path}
        own = self.before.get(self.path)
        if own is not None and not own.startswith(MARK):
            raise UserError("probe_file", 409, path=str(self.path))
        self.own = own
        self.state, self.stash = None, []
        for line in (own or "").splitlines():
            if line.startswith(STATE):
                try:
                    self.state = json.loads(line[len(STATE):])
                except ValueError:
                    pass
            elif line.startswith(STASH):
                self.stash.append(line[len(STASH):])

    def undo(self, keep_saved=False):
        """Everything back as it was before the set-up."""
        if self.own is None:
            return
        for path, lines in self.files.items():
            lines = [line for line in lines if not line.rstrip("\r\n").endswith(NEW)]
            # An option the owner wrote anew stays, and the old line stays switched off.
            mine = {}
            for name, marker, start, end in blocks(lines):
                if name and not marker:
                    names = {o["name"] for o in options_of(lines, start + 1, end)}
                    mine.update((i, names) for i in range(start, end))
            keep, whole = False, ()         # whole: the active section a switched-off one stands behind
            for i, line in enumerate(lines):
                if line.startswith(OFF):
                    text = line[len(OFF):]
                    option = re.match(r"([\w-]+)\s*[:=]", text)
                    if text.startswith("["):
                        keep, whole = False, mine.get(i)
                    elif option:
                        keep = whole is not mine.get(i) and option[1].lower() in mine.get(i, ())
                    if not keep:
                        lines[i] = text
            self.files[path] = lines
        if keep_saved:
            return
        lines, _ = take_saved(self.files[self.main], lambda n: kind(n) in KINDS | MEASURED)
        self.files[self.main] = give_saved(lines, self.stash)
        self.stash = []

    def blocks(self, wanted):
        """[(path, start, end)] of the active sections `wanted` says yes to, in Klipper's order."""
        found, seen = [], set()

        def walk(path):
            seen.add(path)
            for name, marker, start, end in blocks(self.files[path]):
                if not name or marker:
                    continue
                if name.lower().startswith("include "):
                    pattern = name[8:].strip()
                    base = Path("/") if pattern.startswith("/") else path.parent
                    try:
                        files = sorted(base.glob(pattern.lstrip("/")))
                    except (ValueError, NotImplementedError):
                        continue
                    for file in files:
                        file = self.real.get(file.resolve())
                        if file in self.files and file not in seen:
                            walk(file)
                elif wanted(name):
                    found.append((path, start, end))
        walk(self.main)
        return found

    def options(self, section):
        """What Klipper would use, the saved block included."""
        result = {}
        for path, start, end in self.blocks(lambda n: n.lower() == section):
            for option in options_of(self.files[path], start + 1, end):
                result[option["name"]] = option["value"]
        for name, rows in split_saved(self.files[self.main])[1]:
            if name.lower() == section:
                rows = [r[4:] for r in rows[1:]]
                for option in options_of(rows, 0, len(rows)):
                    result[option["name"]] = option["value"]
        return result

    def number(self, section, option, default=None):
        try:
            value = float(self.options(section)[option])
            return value if math.isfinite(value) else default
        except (KeyError, ValueError):
            return default

    def pair(self, section, option):
        try:
            values = [float(v) for v in self.options(section)[option].split(",")]
            return values if len(values) == 2 and all(map(math.isfinite, values)) else None
        except (KeyError, ValueError):
            return None

    def switch_off(self, wanted):
        """Comment whole sections, but not the remarks that follow them."""
        names = []
        for path, start, end in self.blocks(wanted):
            lines = self.files[path]
            options = options_of(lines, start + 1, end)
            last = options[-1]["rows"][-1] if options else start
            for i in range(start, last + 1):
                lines[i] = OFF + lines[i]
            names.append((" ".join(sections(lines[start][len(OFF):].lstrip())), path.name))
        return names

    def put(self, section, values):
        """Set options in the user's own section. None removes one. False: there is no such section."""
        places = self.blocks(lambda n: n.lower() == section)
        if not places:
            return False
        found = {}
        path, start, end = places[0]
        first = options_of(self.files[path], start + 1, end)
        row = self.files[path][first[0]["rows"][0]] if first else ""
        indent = row[:len(row) - len(row.lstrip())]
        for path, start, end in places:
            for option in options_of(self.files[path], start + 1, end):
                if option["name"] in values:
                    found.setdefault(option["name"], []).append((path, option))
        new = []
        for name, value in values.items():
            old = found.get(name, [])
            if value is not None and len(old) == 1 and re.sub(r"\s+", "", old[0][1]["value"]) == re.sub(r"\s+", "", value):
                continue
            for path, option in old:
                for i in option["rows"]:
                    self.files[path][i] = OFF + self.files[path][i]
            if value is not None:
                new.append("%s%s: %s%s" % (indent, name, value, NEW))
        path, start, _ = places[0]
        head = self.files[path][start]
        end = "\r\n" if head.endswith("\r\n") else "\n"
        if not head.endswith("\n"):
            self.files[path][start] = head + end
        self.files[path][start + 1:start + 1] = [line + end for line in new]
        return True

    def edits(self, text):
        """{path: (old text or None, new text or None)}"""
        include = "[include %s/*.cfg]" % FOLDER
        main = self.files[self.main]
        if text is not None and include.strip("[]") not in sections("".join(main)):
            main.insert(0, include + "\n")
        result = {}
        for path, lines in self.files.items():
            if "".join(lines) != self.before[path]:
                result[path] = (self.before[path], "".join(lines))
        if text != self.own:
            result[self.path] = (self.own, text)
        return result


# ---- the plan -------------------------------------------------------------------
def module_path(printer, solution):
    folders = ("klippy/plugins", "klippy/extras")
    path = next((p for f in folders for p in [printer.host.klipper / f / solution["module"]] if p.exists()), None)
    wanted = solution.get("module_has")         # an older add-on used the same file name
    return path if path and (not wanted or wanted in path.read_text(errors="replace")) else None


def number(values, key, low, high):
    value = values.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
        raise UserError("probe_value", name=key)
    return float(value)


def link(sensor, values, known):
    uuid, serial = values.get("canbus_uuid"), values.get("serial")
    if uuid:
        if not sensor.get("can") or not isinstance(uuid, str) or not re.fullmatch(r"[0-9a-f]{12}", uuid):
            raise UserError("probe_value", name="canbus_uuid")
        interface = values.get("canbus_interface") or "can0"
        if not isinstance(interface, str) or not WORD.fullmatch(interface):
            raise UserError("probe_value", name="canbus_interface")
        return "canbus_uuid: " + uuid + ("" if interface == "can0" else "\ncanbus_interface: " + interface), uuid
    if not isinstance(serial, str) or not (serial in known or SERIAL.fullmatch(serial)):
        raise UserError("probe_value", name="serial")
    return "serial: %s\nrestart_method: command" % serial, serial


def same_plug(one, other):
    """/dev/serial/by-id and by-path can name the same device."""
    return bool(other) and (one.lower() == other.lower()
                            or one.startswith("/") and other.startswith("/") and os.path.realpath(one) == os.path.realpath(other))


def limits(draft):
    result = {}
    for axis in "xyz":
        low = draft.number("stepper_" + axis, "position_min", 0.)
        high = draft.number("stepper_" + axis, "position_max")
        if high is None:
            raise UserError("probe_kinematics", 409)
        result[axis] = low, high
    return result


def place(draft, values, inside_mesh=False):
    """Home position and mesh area, as given or worked out from offsets and axis limits."""
    axes = limits(draft)
    offsets = [number(values, k, -150, 150) for k in ("x_offset", "y_offset")]
    if not any(offsets):
        raise UserError("probe_offset")
    area = []
    for axis, offset in zip("xy", offsets):
        low, high = axes[axis]
        area.append((max(0., low + offset), min(high, high + offset)))
    problems = []

    def home_ok(home):
        for axis, offset, value, (low, high) in zip("xy", offsets, home, area):
            # Sensor over the bed, and calibration moves it to where the nozzle was.
            if not (low <= value + offset <= high and axes[axis][0] <= value - offset <= axes[axis][1]
                    and max(0., axes[axis][0]) <= value <= axes[axis][1]):
                return False
        return True

    home = values.get("home")
    if home is None:
        home = draft.pair("safe_z_home", "home_xy_position")
        if home is None or not home_ok(home):
            home = [round(axes[a][1] / 2, 1) for a in "xy"]
    else:
        home = pair(home, "home")
    if not home_ok(home):
        problems.append({"code": "home"})
    corners = []
    for key, side in (("mesh_min", 0), ("mesh_max", 1)):
        if values.get(key) is not None:
            corners.append(pair(values[key], key))
            continue
        # The user's own area is known to be safe: it only ever gets smaller.
        old = draft.pair("bed_mesh", key) or [None, None]
        corner = []
        for value, axis, (low, high) in zip(old, "xy", area):
            if side:
                corner.append(float(math.floor(min(high, axes[axis][1] - MARGIN))) if value is None else min(value, high))
            else:
                corner.append(float(math.ceil(max(low, MARGIN))) if value is None else max(value, low))
        corners.append(corner)
    if not all(low <= a < b <= high for a, b, (low, high) in zip(corners[0], corners[1], area)):
        problems.append({"code": "mesh"})
    elif inside_mesh and not all(a - min(offset, 0) <= value <= b - max(offset, 0) for a, b, offset, value in
                                 zip(corners[0], corners[1], offsets, home)):
        problems.append({"code": "home_mesh"})
    return axes, offsets, home, corners, problems


def pair(value, name):
    if (not isinstance(value, list) or len(value) != 2 or not all(
            isinstance(v, (int, float)) and not isinstance(v, bool) and -1000 <= v <= 2000 for v in value)):
        raise UserError("probe_value", name=name)
    return [float(v) for v in value]


def plan(printer, data, body, known=()):
    """What would change. Nothing is written here."""
    draft = Draft(printer)
    # Not only Klipper but also we would miss what stands behind such a line.
    for path, lines in draft.files.items():
        if any(line.startswith("#*#") for line in lines[:next((i for i, x in enumerate(lines) if path == draft.main and x.rstrip() == SAVE_LINE), None)]):
            raise UserError("probe_saved", 409, path=path.name)
    sensor = next((s for s in data["sensors"] if s["id"] == body.get("sensor")), None)
    if not sensor or body.get("solution") not in sensor["solutions"]:
        raise UserError("bad_request")
    key = body["solution"]
    solution, values = data["solutions"][key], body.get("values")
    if not isinstance(values, dict):
        raise UserError("bad_request")
    module = module_path(printer, solution)
    if module is None:
        raise UserError("probe_module", 409, name=solution["name"])
    # A calibration belongs to one sensor: another one of the same kind starts anew.
    was = draft.state or {}
    same = not moved(draft) and (was.get("solution"), was.get("sensor")) == (key, sensor["id"]) and all(
        (was.get("values", {}).get(k) or None) == (values.get(k) or None)
        for k in sensor.get("ask") or ("serial", "canbus_uuid", "canbus_interface"))
    draft.undo(keep_saved=same)
    if draft.options("printer").get("kinematics") in (None, "none") or not draft.blocks(lambda n: n.lower() == "stepper_z"):
        raise UserError("probe_kinematics", 409)
    axes, offsets, home, corners, problems = place(draft, values, solution.get("inside_mesh"))
    warnings = []

    fields = dict(x_offset=fmt(offsets[0]), y_offset=fmt(offsets[1]))
    parts, address = [solution["config"]], None
    if sensor.get("ask"):
        for name in sensor["ask"]:
            value = values.get(name)
            if not isinstance(value, str) or not WORD.fullmatch(value):
                raise UserError("probe_value", name=name)
            fields[name] = value
        if fields["i2c_mcu"].lower() != "mcu" and not draft.blocks(lambda n: n.lower() == "mcu " + fields["i2c_mcu"].lower()):
            problems.append({"code": "i2c_mcu", "name": fields["i2c_mcu"]})
    else:
        fields["link"], address = link(sensor, values, known)
        fields["serial"] = values.get("serial")
        if sensor.get("mcu"):
            fields.update(i2c_mcu=sensor["mcu"], i2c_bus="i2c0f")
            parts.insert(0, solution["usb"])
    if solution["section"] == "probe_eddy_current":
        source = module.read_text(errors="replace")
        fields["height_option"] = "descend_z" if "'descend_z'" in source or '"descend_z"' in source else "z_offset"
    text = "\n\n".join(parts).format(**fields)

    # Somebody else at the same plug: Klipper opens a serial port only once.
    new = {s.lower() for s in sections(text)}
    if address:
        for path, start, end in draft.blocks(lambda n: n.lower() not in new and kind(n) not in KINDS):
            for option in options_of(draft.files[path], start + 1, end):
                if option["name"] in ("serial", "canbus_uuid") and same_plug(option["value"], address):
                    name = sections(draft.files[path][start].lstrip())[0]
                    problems.append({"code": "taken", "name": "[%s]" % name})
        for other in printer.server.printers.values():
            if other != printer and any(any(
                    o["name"] in ("serial", "canbus_uuid") and same_plug(o["value"], address)
                    for lines in [text_of(p).splitlines(True)] for n, m, start, end in blocks(lines) if n and not m
                    for o in options_of(lines, start + 1, end)) for p in active_files(other).values()):
                problems.append({"code": "taken", "name": other.name})

    # A board that only has the same name: its pins would move to the sensor.
    for path, start, end in draft.blocks(lambda n: n.lower() in new and kind(n) == "mcu"):
        if not any(o["name"] in ("serial", "canbus_uuid") and same_plug(o["value"], address)
                   for o in options_of(draft.files[path], start + 1, end)):
            problems.append({"code": "name", "name": "[%s]" % sections(draft.files[path][start].lstrip())[0]})

    removed = draft.switch_off(lambda n: kind(n) in KINDS or n.lower() in new)
    if not same:
        lines, stash = take_saved(draft.files[draft.main], lambda n: kind(n) in KINDS | MEASURED)
        draft.files[draft.main], draft.stash = lines, stash

    # Homing with the sensor.
    z = {"endstop_pin": "probe:z_virtual_endstop", "position_endstop": None}
    wish = dict(solution["stepper_z"])
    lowest = wish.pop("position_min")
    if axes["z"][0] > lowest:
        z["position_min"] = str(lowest)
    elif axes["z"][0] < DEEPEST:
        z["position_min"] = str(DEEPEST)
    z.update(wish)
    draft.put("stepper_z", z)
    override = bool(draft.blocks(lambda n: n.lower() == "homing_override"))
    at = "%s, %s" % (fmt(home[0]), fmt(home[1]))
    extra = []
    if override:
        warnings.append({"code": "homing_override"})
    else:
        safe = {"home_xy_position": at}
        if draft.number("safe_z_home", "z_hop", 0) < 5:
            safe["z_hop"] = "10"
        if draft.options("safe_z_home").get("move_to_previous", "false").lower() in ("1", "yes", "true", "on"):
            safe["move_to_previous"] = "False"
        if not draft.put("safe_z_home", safe):
            extra.append("[safe_z_home]\nhome_xy_position: %s\nz_hop: 10" % at)
    # The mesh.
    mesh = {"mesh_min": "%s, %s" % tuple(map(fmt, corners[0])), "mesh_max": "%s, %s" % tuple(map(fmt, corners[1])),
            "probe_count": solution["mesh"]["probe_count"], "algorithm": "bicubic",
            "horizontal_move_z": solution["mesh"]["horizontal_move_z"],
            "zero_reference_position": at, "relative_reference_index": None}
    if "mesh_radius" in draft.options("bed_mesh"):
        if solution.get("inside_mesh"):
            problems.append({"code": "round_bed"})
        else:
            warnings.append({"code": "round_bed"})
        for name in ("mesh_min", "mesh_max", "probe_count"):
            del mesh[name]
    if not draft.put("bed_mesh", mesh):
        extra.append("[bed_mesh]\nspeed: 100\n" + "\n".join("%s: %s" % kv for kv in mesh.items() if kv[1] is not None))
    if solution.get("force_move") and not draft.put("force_move", {"enable_force_move": "True"}):
        extra.append("[force_move]\nenable_force_move: True")

    for name in ("z_tilt", "z_tilt_ng", "quad_gantry_level", "screws_tilt_adjust", "bed_tilt"):
        if draft.blocks(lambda n, name=name: n.lower() == name):
            warnings.append({"code": "points", "name": "[%s]" % name})
    if draft.blocks(lambda n: re.fullmatch(r"gcode_macro (g28|homing_override|bed_mesh_calibrate)", n.lower())):
        warnings.append({"code": "macros"})

    # Only what the user typed is offered again; the rest is worked out anew.
    given = [k for k in ("home", "mesh_min", "mesh_max") if values.get(k) is not None]
    links = sensor.get("ask") or (["canbus_uuid", "canbus_interface"] if values.get("canbus_uuid") else ["serial"])
    state = dict(sensor=sensor["id"], solution=key, given=given, values=dict(
        {k: values[k] for k in links if values.get(k)},
        x_offset=offsets[0], y_offset=offsets[1], home=home, mesh_min=corners[0], mesh_max=corners[1]))
    managed = HEADER + STATE + json.dumps(state) + "\n\n" + "\n\n".join([text] + extra) + "\n"
    if draft.stash:
        managed += ("\n# Saved with the previous probe. Put back when this set-up is undone.\n"
                    + "".join(STASH + row + "\n" for row in draft.stash))
    edits = draft.edits(managed)
    return dict(show(printer, edits), title=solution["name"], values=state["values"], problems=problems, warnings=warnings,
                removed=["[%s]" % name for name, _ in removed]), edits


def plan_undo(printer):
    draft = Draft(printer)
    if draft.own is None:
        raise UserError("probe_no_setup", 409)
    draft.undo()
    edits = draft.edits(None)
    return dict(show(printer, edits), title="Previous probe", problems=[], warnings=[], removed=[]), edits


def shorten(diff):
    """Meshes and models are long and nobody reads them."""
    result = []
    for saved, rows in itertools.groupby(diff, lambda line: line[1:].startswith((STASH, "#*#"))):
        rows = list(rows)
        if saved and len(rows) > 6:
            rows = rows[:2] + ["  (%d more lines of saved values)" % (len(rows) - 3)] + rows[-1:]
        result += rows
    return result


def show(printer, edits):
    """The changes for the page, and a fingerprint of exactly them."""
    files = []
    for path, (old, new) in sorted(edits.items(), key=lambda e: str(e[0])):
        diff = list(difflib.unified_diff((old or "").splitlines(), (new or "").splitlines(), n=2, lineterm=""))[2:]
        try:
            name = str(path.relative_to(printer.configs.dir))
        except ValueError:
            name = str(path)
        files.append(dict(file=name, new=old is None, gone=new is None,
                          diff=[line.encode("utf-8", "replace").decode() for line in shorten(diff)]))
    return dict(files=files, revision=hashlib.sha256(repr(sorted(
        (str(p), t) for p, t in edits.items())).encode("utf-8", "surrogateescape")).hexdigest())


def own_sections(draft):
    lines, own = (draft.own or "").splitlines(True), {}
    for name, marker, start, end in blocks(lines):
        if name and not marker:
            own[name.lower()] = {o["name"]: o["value"] for o in options_of(lines, start + 1, end)}
    return own


def moved(draft):
    """Another sensor was written into our file by hand."""
    values = (draft.state or {}).get("values", {})
    own = own_sections(draft).values()
    return any(values.get(k) and not any(o.get(k) == values[k] for o in own) for k in LINKS if k != "canbus_interface")


def stale(draft, data):
    """Edited by hand since: the steps would go to places that were never checked."""
    values, own = draft.state["values"], own_sections(draft)
    # Written a second time in the user's files, such a section changes ours.
    if moved(draft) or draft.blocks(lambda n: n.lower() in own and kind(n) != "bed_mesh"):
        return True
    section = data["solutions"][draft.state["solution"]]["section"]
    probe = next((o for n, o in own.items() if kind(n) == section), {})
    home = draft.options("safe_z_home") or own.get("safe_z_home") or {}
    try:
        return (not draft.active or [float(probe[k]) for k in ("x_offset", "y_offset")] != [values["x_offset"], values["y_offset"]]
                or bool(home) and [float(v) for v in home["home_xy_position"].split(",")] != values["home"]
                or draft.options("stepper_z").get("endstop_pin") != "probe:z_virtual_endstop")
    except (KeyError, ValueError):
        return True


def status(printer, data):
    """What is set up now, and what each solution still needs."""
    draft = Draft(printer)
    try:
        axes = limits(draft)
    except UserError:
        axes = None
    probes = []
    for path, start, end in draft.blocks(lambda n: kind(n) in SENSORS):
        probes += [dict(section=s, file=path.name) for s in sections(draft.files[path][start].lstrip())]
    if draft.own:
        probes += [dict(section=s, file=draft.path.name) for s in sections(draft.own)
                   if kind(s) in SENSORS]
    saved = {name: [o["name"] for o in options_of([r[4:] for r in rows[1:]], 0, len(rows) - 1)]
             for name, rows in split_saved(draft.files[draft.main])[1]}
    return dict(data, setup=draft.state, exists=draft.own is not None, probes=probes, limits=axes, saved=saved,
                stale=bool(draft.state) and stale(draft, data),
                boards=[s for path, start, end in draft.blocks(lambda n: re.fullmatch(r"mcu( .+)?", n, re.I))
                        for s in sections(draft.files[path][start].lstrip())],
                modules={k: module_path(printer, s) is not None for k, s in data["solutions"].items()})

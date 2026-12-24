"""Accelerometer runs and bed mesh snapshots, kept beyond a reboot.

Klipper writes its CSV files to /tmp. We copy them next to a small meta file.
All number crunching happens in the browser, so the printer's computer stays
free for printing.
"""
import re
import shutil
import time
from pathlib import Path

from .util import UserError, read_json, write_json

SAFE = re.compile(r"^[\w.=,-]+$")
TMP = Path("/tmp")
PATTERNS = ("resonances_*.csv", "calibration_data_*.csv", "raw_data_*.csv")
MAX_FILE = 40_000_000
RUNS = {
    "shaper": ["SHAPER_CALIBRATE NAME={name}"],
    "shaper_x": ["SHAPER_CALIBRATE AXIS=X NAME={name}"],
    "shaper_y": ["SHAPER_CALIBRATE AXIS=Y NAME={name}"],
    # The two diagonals of a CoreXY each move one belt only.
    "belts": ["TEST_RESONANCES AXIS=1,1 OUTPUT=resonances NAME={name}",
              "TEST_RESONANCES AXIS=1,-1 OUTPUT=resonances NAME={name}"],
    "noise": ["MEASURE_AXES_NOISE"],
}


class Measurements:
    def __init__(self, folder, moonraker, broadcast):
        self.folder = Path(folder)
        self.moonraker = moonraker
        self.broadcast = broadcast
        self.running = None

    def list(self):
        if not self.folder.is_dir():
            return []
        found = []
        for path in sorted(self.folder.iterdir(), reverse=True):
            meta = read_json(path / "meta.json", None)
            if meta:
                meta["id"] = path.name
                meta["files"] = sorted(p.name for p in path.glob("*.csv"))
                found.append(meta)
        return found

    def _path(self, mid):
        path = self.folder / mid
        if not SAFE.match(mid) or not (path / "meta.json").is_file():
            raise UserError("no_such_measurement", 404)
        return path

    def file(self, mid, name):
        path = self._path(mid) / name
        if not SAFE.match(name) or path.suffix != ".csv" or not path.is_file():
            raise UserError("no_such_measurement", 404)
        return path

    def delete(self, mid):
        shutil.rmtree(self._path(mid))

    def update(self, mid, label):
        path = self._path(mid) / "meta.json"
        meta = read_json(path, {})
        meta["label"] = str(label)[:80]
        write_json(path, meta)

    def _save(self, kind, files, log=(), extra=None):
        mid = time.strftime("%Y%m%d-%H%M%S")
        target = self.folder / mid
        target.mkdir(parents=True, exist_ok=True)
        for path in files:
            if path.stat().st_size <= MAX_FILE:
                shutil.copyfile(path, target / path.name)
        meta = {"kind": kind, "time": time.time(), "label": "",
                "log": list(log)}
        meta.update(extra or {})
        write_json(target / "meta.json", meta)
        return mid

    def loose(self):
        """Files other tools left in /tmp."""
        found = []
        for pattern in PATTERNS:
            for path in TMP.glob(pattern):
                if path.is_file() and not path.is_symlink():
                    found.append({"name": path.name,
                                  "size": path.stat().st_size,
                                  "time": path.stat().st_mtime})
        return sorted(found, key=lambda f: -f["time"])

    def adopt(self, name):
        path = TMP / name
        if (not SAFE.match(name) or path.is_symlink() or not path.is_file()
                or name not in {f["name"] for f in self.loose()}):
            raise UserError("no_such_measurement", 404)
        return self._save("import", [path])

    async def run(self, kind):
        """Runs in the background; the page hears about the end."""
        name = "kp%d" % time.time_ns()
        log = []

        def listen(what, payload):
            if what == "gcode":
                log.append(payload)

        self.running = {"kind": kind, "since": time.time()}
        self.broadcast("measuring", self.running)
        self.moonraker.listeners.add(listen)
        error, mid = None, None
        try:
            homed = (await self.moonraker.query("toolhead"))[
                "toolhead"].get("homed_axes", "")
            if kind != "noise" and not set("xyz") <= set(homed):
                await self.moonraker.gcode("G28")
            for line in RUNS[kind]:
                await self.moonraker.gcode(line.format(name=name))
            files = [p for p in TMP.glob("*%s.csv" % name) if p.is_file()]
            mid = self._save(kind, files, log)
        except Exception as exc:    # shown to the user, whatever it is
            error = str(exc)
        finally:
            self.moonraker.listeners.discard(listen)
            self.running = None
        self.broadcast("measured", {"id": mid, "kind": kind, "error": error})
        return mid

    # ---- bed mesh ---------------------------------------------------------
    async def save_mesh(self, label):
        """Remember the loaded mesh with the temperatures it was made at."""
        mesh = (await self.moonraker.query("bed_mesh"))["bed_mesh"]
        matrix = mesh.get("probed_matrix") or [[]]
        if not matrix[0]:
            raise UserError("no_mesh_loaded", 409)
        temps = {name: round(values["temperature"], 1)
                 for name, values in self.moonraker.status.items()
                 if isinstance(values.get("temperature"), (int, float))}
        return self._save("mesh", [], extra={
            "label": str(label)[:80], "temps": temps, "mesh": {
                "matrix": matrix, "min": mesh["mesh_min"],
                "max": mesh["mesh_max"], "profile": mesh["profile_name"]}})

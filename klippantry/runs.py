"""Heating, tuning and feeding for the guided calibrations.

The service watches them, not the page: a closed browser, a lost connection
or a heater that never gets there must not leave anything switched on.
"""
import asyncio
import logging
import re
import time

from .moonraker import BUSY_STATES, MoonrakerError
from .util import UserError, read_json, write_json

log = logging.getLogger("klippantry")

HEATER = re.compile(r"(extruder\d*|heater_bed|heater_generic \S+)")
TUNED = re.compile(r"pid_Kp=([\d.]+) pid_Ki=([\d.]+) pid_Kd=([\d.]+)", re.I)
TURN = re.compile(r"Extruder '([^']+)' rotation distance set to (-?[\d.]+)")
HOLD, HOLD_BED = 100, 180           # seconds at the target
SLOW, SLOW_BED = 900, 2700          # seconds to get there
ENDLESS = 3600                      # PID_CALIBRATE can only be ended by an emergency stop
KEEP_AWAKE = 120                    # Klipper's idle_timeout switches heaters off when we are gone
FEED = 50                           # mm
PACE = 1                            # seconds between two readings
STATE = "klippantry_feed"


def short(section):
    return section.split(" ", 1)[-1]


class Runs:
    """One at a time for each printer."""

    def __init__(self, printer, path):
        self.printer = printer
        self.moon = printer.moonraker
        self.path = path            # what is switched on, in case the service itself ends
        self.current = None
        self.left = None            # the same: {kind, id, target, fan, time}
        self.results = {}           # {section: {kind: run}}, until the service restarts
        self.task = None
        self.moon.listeners.add(self._heard)

    def public(self):
        return {"current": self.current, "results": self.results}

    def _tell(self):
        self.printer.broadcast("run", self.public())

    def _heard(self, kind, text):
        run = self.current
        if kind != "gcode" or not run or run["error"]:
            return
        if run["kind"] == "pid":
            found = TUNED.search(str(text))
            if found:
                run["pid"] = dict(zip(("pid_kp", "pid_ki", "pid_kd"), map(float, found.groups())))
        elif run["kind"] == "feed":
            found = TURN.search(str(text))
            if found and found[1] == run["id"]:
                run["distance"] = float(found[2])

    # ---- starting and stopping ---------------------------------------------
    async def start(self, body):
        kind, section = body.get("kind"), body.get("id")
        if kind not in ("check", "pid", "feed") or not isinstance(section, str) or not HEATER.fullmatch(section):
            raise UserError("bad_request")
        await self.printer.need_idle()
        if self.moon.klippy_state != "ready" or section not in self.moon.status:
            raise UserError("tune_lost", 409)
        settings = (await self.moon.query("configfile"))["configfile"].get("settings") or {}
        config = settings.get(section.lower()) or {}
        run = {"kind": kind, "id": section, "since": time.time(), "points": [], "error": None}
        if kind == "feed":
            if config.get("rotation_distance") is None:
                raise UserError("tune_no_stepper", 409)
            most = config.get("max_extrude_only_distance")
            run["asked"] = int(min(FEED, FEED if most is None else most))
            if run["asked"] < 10:
                raise UserError("tune_short", 409)
            self._warm(section)
        else:
            top = (config.get("max_temp") or 300) - 10
            target, fan = body.get("target"), body.get("fan") or 0
            if any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in (target, fan)) \
                    or not 30 <= target <= top or not 0 <= fan <= 100:
                raise UserError("bad_request")
            run.update(target=round(target, 1), fan=fan if section.startswith("extruder") else 0)
        if self.current or self.left:       # someone else was faster, or the last heater is still on
            raise UserError("job_running", 409)
        self.current = run
        self.task = asyncio.ensure_future(self._follow(run))
        self._tell()

    def _warm(self, section):
        now = self.moon.status.get(section, {})
        if not now.get("can_extrude") or not now.get("target") or now.get("temperature", 0) < now["target"] - 5:
            raise UserError("tune_cold", 409)

    def stop(self):
        """Only heating can be broken off; the others hold Klipper until they are done."""
        if not self.current or self.current["kind"] != "check":
            raise UserError("tune_no_stop", 409)
        self.current["stopped"] = True

    async def _follow(self, run):
        try:
            if run["kind"] != "feed":
                self.left = {k: run[k] for k in ("kind", "id", "target", "fan")}
                self.left["time"] = run["since"]
                write_json(self.path, self.left)
            await getattr(self, "_" + run["kind"])(run)
        except UserError as exc:
            run["error"] = {"code": exc.code}
        except MoonrakerError as exc:
            run["error"] = {"text": str(exc)}
        except Exception:           # the heater goes off whatever happened
            log.exception("Guided calibration")
            run["error"] = {"code": "internal"}
        if run["error"]:
            run.pop("pid", None)
            if self.left and run["error"].get("code") not in ("tune_stopped", "tune_slow", "tune_changed"):
                self.left["lost"] = True        # what we sent may still wait in Klipper, or be at work
        # When the service is ended here, `tidy` goes on after the next start.
        await self._off()
        run["ended"] = time.time()
        self.results.setdefault(run["id"], {})[run["kind"]] = run
        self.current = None
        self._tell()

    async def _off(self):
        """Does not let go before the heater is off, or is somebody else's by now."""
        waits = [2, 5, 10, 20]
        while self.left:
            try:
                if self.moon.connected and await self._settled(self.left):
                    self.left = None
                    self.path.unlink(missing_ok=True)
                    return
            except MoonrakerError as exc:
                log.warning("Heater %s is not off yet: %s", self.left["id"], exc)
            await asyncio.sleep(waits.pop(0) if waits else 30)

    async def _settled(self, left):
        state = (await self.moon.call("server.info", timeout=10)).get("klippy_state")
        idle = await self.moon.is_idle()        # raises when nobody knows
        if state == "disconnected":
            # Its process has ended, and it has not come back meanwhile.
            return (await self.moon.call("server.info", timeout=10)).get("klippy_state") == state
        if not idle:
            return True             # a print has begun: heaters and fans are its own
        if (await self.moon.call("printer.info", timeout=10)).get("state") != "ready":
            return True             # stopped or just started: everything is off
        now = await self.moon.query(left["id"], "idle_timeout", "print_stats")
        if now.get("print_stats", {}).get("state") in BUSY_STATES:
            return True
        target = now.get(left["id"], {}).get("target") or 0
        # While tuning, Klipper itself goes a few degrees down and up again.
        ours = left["target"] - 6 <= target <= left["target"] if left["kind"] == "pid" else target == left["target"]
        if left.get("lost") and (ours or not target) and now.get("idle_timeout", {}).get("state") == "Printing":
            # Klipper is at work, on our command or with ours in the queue. Another would only wait behind it.
            if ours and left["kind"] == "pid" and time.time() - left["time"] > ENDLESS:
                await self.moon.call("printer.emergency_stop")
                return True
            return False
        if ours:
            await self.moon.call("printer.gcode.script", {
                "script": "SET_HEATER_TEMPERATURE HEATER=%s TARGET=0" % short(left["id"])}, timeout=60)
        if left["fan"]:
            await self.moon.call("printer.gcode.script", {"script": "M107"}, timeout=60)
        return True

    async def tidy(self):
        """After a restart of the service: a heater of ours that is still on goes off."""
        left = read_json(self.path, None)
        if left:
            self.left = {"kind": "check", "fan": 0, **left, "lost": True}
            await self._off()

    # ---- the three of them ---------------------------------------------------
    async def _tick(self, run):
        await asyncio.sleep(PACE)
        if self.moon.connected and self.moon.klippy_state != "ready":
            raise UserError("tune_lost")
        now = self.moon.status.get(run["id"], {})
        point = [round(time.time() - run["since"], 1), now.get("temperature", 0), now.get("power", 0)]
        run["points"].append(point)
        self.printer.broadcast("run_point", point)
        return point[0], now

    async def _fan(self, run):
        if run["fan"]:
            await self.moon.gcode("M106 S%d" % round(run["fan"] * 2.55))
        if not await self.moon.is_idle():
            raise UserError("tune_changed")

    async def _check(self, run):
        bed, target = run["id"] == "heater_bed", run["target"]
        await self._fan(run)
        # Without waiting in Klipper: everything else, and its own idle_timeout, goes on working.
        await self.moon.gcode("SET_HEATER_TEMPERATURE HEATER=%s TARGET=%g" % (short(run["id"]), target))
        at = begun = awake = time.time() - run["since"]
        there = None
        while there is None or at - there < (HOLD_BED if bed else HOLD):
            at, now = await self._tick(run)
            if run.get("stopped"):
                raise UserError("tune_stopped")
            if self.moon.busy or self.moon.connected and at - begun > 5 and now.get("target") != target:
                raise UserError("tune_changed")
            if there is None and now.get("temperature", 0) >= target - 1:
                there = at
            if there is None and at - begun > (SLOW_BED if bed else SLOW):
                raise UserError("tune_slow")
            if at - awake > KEEP_AWAKE:
                awake = at
                await self.moon.call("printer.gcode.script", {"script": "G4 P1"}, timeout=30)

    async def _pid(self, run):
        await self._fan(run)
        work = asyncio.ensure_future(self.moon.gcode(
            "PID_CALIBRATE HEATER=%s TARGET=%g" % (short(run["id"]), run["target"])))
        try:
            while not work.done():
                at, _ = await self._tick(run)
                if at > ENDLESS:
                    if self.moon.connected:
                        await self.moon.call("printer.emergency_stop")
                    raise UserError("tune_endless")
            await work
        finally:
            work.cancel()
        await self._until(run, "pid")

    async def _feed(self, run):
        name = run["id"]
        await self.moon.gcode("SET_EXTRUDER_ROTATION_DISTANCE EXTRUDER=" + name)
        await self._until(run, "distance")
        if run["distance"] <= 0:
            raise UserError("tune_reversed")
        self._warm(name)
        before = (await self.moon.query("toolhead"))["toolhead"].get("extruder")
        if before != name:
            await self.moon.gcode("ACTIVATE_EXTRUDER EXTRUDER=" + name)
        try:
            await self.moon.gcode("SAVE_GCODE_STATE NAME=" + STATE)
            try:
                await self.moon.gcode("M83\nM220 S100\nM221 S100\nG1 E%d F60\nM400" % run["asked"])
            finally:
                await self._again("RESTORE_GCODE_STATE NAME=" + STATE)
        finally:
            if before and before != name:
                await self._again("ACTIVATE_EXTRUDER EXTRUDER=" + before)

    async def _again(self, script):
        """Also when the line has just been lost."""
        for wait in (2, 5, 10, 20, 0):
            session = self.moon.session
            try:
                if not await self.moon.is_idle():
                    return          # a print has begun with settings of its own
                return await self.moon.gcode(script)
            except MoonrakerError:
                if not wait or self.moon.connected and self.moon.session == session:
                    raise
            await asyncio.sleep(wait)

    async def _until(self, run, key):
        """What Klipper prints can arrive a little after its answer."""
        for _ in range(20):
            if key in run:
                return
            await asyncio.sleep(0.1)
        raise UserError("tune_no_answer")

"""Heating, tuning and feeding with a pretended Klipper."""
import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from klippantry import runs
from klippantry.moonraker import MoonrakerError
from klippantry.util import UserError


class Moon:
    """Heats by `speed` degrees each time it is looked at."""
    klippy_state = "ready"
    connected = True
    speed, most, active = 30, 999, "extruder"
    session, printing, working, process = 1, False, "Ready", "ready"
    fails = ()

    def __init__(self):
        self.listeners, self.sent = set(), []
        self.heat = {n: {"temperature": 25.0, "target": 0.0, "power": 0, "can_extrude": False}
                     for n in ("extruder", "extruder1", "heater_bed")}
        self.settings = {n: {"max_temp": 300, "rotation_distance": 22.5, "max_extrude_only_distance": 100}
                         for n in self.heat}

    @property
    def status(self):
        for h in self.heat.values():
            goal = min(h["target"], self.most) if h["target"] else 25.0
            h["temperature"] = min(goal, h["temperature"] + self.speed)
            h["can_extrude"] = h["temperature"] > 170
        return self.heat

    @property
    def busy(self):
        return self.printing

    async def is_idle(self):
        if not self.connected:
            raise MoonrakerError("connection lost")
        return not self.printing

    async def query(self, name, *more):
        if name in self.heat:
            return {name: self.heat[name], "idle_timeout": {"state": self.working}}
        return {"configfile": {"configfile": {"settings": self.settings}},
                "toolhead": {"toolhead": {"extruder": self.active}}}[name]

    async def call(self, method, params=None, timeout=30):
        if method == "printer.gcode.script":
            return await self.gcode(params["script"])
        if method == "printer.emergency_stop":
            self.sent.append(method)
            self.heat["extruder"]["target"] = 0.0
            self.process = "shutdown"
        return {"klippy_state": self.klippy_state, "state": self.process}

    def say(self, text):
        for fn in self.listeners:
            fn("gcode", text)

    async def gcode(self, script):
        self.sent.append(script)
        for word in self.fails:
            if word in script:
                raise MoonrakerError("no " + word)
        first = script.split()[0]
        words = dict(w.split("=") for w in script.split() if "=" in w)
        if first == "SET_HEATER_TEMPERATURE":
            for name, h in self.heat.items():
                if name == words["HEATER"]:
                    h["target"] = float(words["TARGET"])
        if first == "PID_CALIBRATE":
            self.heat[words["HEATER"]]["target"] = float(words["TARGET"])
            await asyncio.sleep(0.05)
            self.say("PID parameters: pid_Kp=22.200 pid_Ki=1.080 pid_Kd=114.000\nThe SAVE_CONFIG command")
        if first == "SET_EXTRUDER_ROTATION_DISTANCE":
            self.say("Extruder '%s' rotation distance set to %.6f" % (words["EXTRUDER"], self.settings[words["EXTRUDER"]].get("live", 22.5)))
        if first == "ACTIVATE_EXTRUDER":
            self.active = words["EXTRUDER"]


class Printer:
    def __init__(self):
        self.moonraker, self.told = Moon(), []

    def broadcast(self, kind, payload):
        self.told.append((kind, json.loads(json.dumps(payload))))

    async def need_idle(self):
        if self.runs.current:
            raise UserError("job_running", 409)


@patch.multiple(runs, PACE=0.002, HOLD=0.03, HOLD_BED=0.03, SLOW=0.2, SLOW_BED=0.2)
class RunsTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.printer = Printer()
        self.moon = self.printer.moonraker
        self.path = Path(folder.name) / "run.json"
        self.runs = self.printer.runs = runs.Runs(self.printer, self.path)

    async def quickly(self, task):
        real = asyncio.sleep
        with patch.object(runs.asyncio, "sleep", lambda s: real(min(s, 0.002))):
            await task

    async def go(self, **body):
        await self.runs.start(body)
        run = self.runs.current
        await self.runs.task
        self.assertIsNone(self.runs.current)
        self.assertFalse(self.path.exists())
        return run

    async def refused(self, code, **body):
        with self.assertRaises(UserError) as caught:
            await self.runs.start(body)
        self.assertEqual(caught.exception.code, code)

    async def test_check(self):
        run = await self.go(kind="check", id="extruder", target=210, fan=50)
        self.assertIsNone(run["error"])
        self.assertGreaterEqual(run["points"][-1][1], 209)
        self.assertEqual(self.moon.heat["extruder"]["target"], 0)
        self.assertEqual(self.moon.sent[0], "M106 S127")
        self.assertEqual(self.moon.sent[-1], "M107")
        self.assertEqual([k for k, _ in self.printer.told][-1], "run")
        self.assertIn("check", self.printer.told[-1][1]["results"]["extruder"])

    async def test_never_warm_enough(self):
        self.moon.most = 197            # near enough for Klipper's own supervision
        run = await self.go(kind="check", id="extruder", target=200)
        self.assertEqual(run["error"], {"code": "tune_slow"})
        self.assertEqual(self.moon.heat["extruder"]["target"], 0)

    async def test_stop_and_foreign_hands(self):
        self.moon.most = 100
        await self.runs.start({"kind": "check", "id": "heater_bed", "target": 110})
        await self.refused("job_running", kind="check", id="extruder", target=200)
        self.runs.stop()
        run = self.runs.current
        await self.runs.task
        self.assertEqual(run["error"], {"code": "tune_stopped"})
        self.assertEqual(self.moon.heat["heater_bed"]["target"], 0)
        with patch.object(runs.time, "time", side_effect=(i / 10 for i in range(9999))):
            await self.runs.start({"kind": "check", "id": "heater_bed", "target": 110})
            run = self.runs.current
            with patch.object(runs, "SLOW_BED", 9999):
                await asyncio.sleep(0.02)
                self.moon.heat["heater_bed"]["target"] = 60.0
                await self.runs.task
        self.assertEqual(run["error"], {"code": "tune_changed"})

    async def test_off_is_tried_again(self):
        self.moon.fails = ("TARGET=0",)
        real, waits = asyncio.sleep, []

        async def sleep(seconds):
            waits.append(seconds)
            if len([w for w in waits if w >= 2]) == 3:
                self.moon.fails = ()
            await real(min(seconds, 0.002))
        with patch.object(runs.asyncio, "sleep", sleep):
            await self.go(kind="check", id="extruder", target=200)
        self.assertEqual(self.moon.heat["extruder"]["target"], 0)
        self.assertIn(10, waits)

    async def test_pid(self):
        run = await self.go(kind="pid", id="extruder", target=210)
        self.assertEqual(run["pid"], {"pid_kp": 22.2, "pid_ki": 1.08, "pid_kd": 114.0})
        self.assertNotIn("M107", self.moon.sent)
        with self.assertRaises(UserError):
            self.runs.stop()
        self.moon.fails = ("PID_CALIBRATE",)
        run = await self.go(kind="pid", id="extruder", target=210)
        self.assertEqual(run["error"], {"text": "no PID_CALIBRATE"})
        self.assertEqual(self.moon.heat["extruder"]["target"], 0)

    async def test_endless_pid(self):
        async def forever(script):
            self.moon.sent.append(script)
            if script.startswith("PID"):
                self.moon.heat["extruder"]["target"] = 207.5
                self.moon.working = "Printing"
                await asyncio.sleep(60)
        with patch.object(self.moon, "gcode", forever), patch.object(runs, "ENDLESS", 0.02):
            run = await self.go(kind="pid", id="extruder", target=210)
        self.assertEqual(run["error"], {"code": "tune_endless"})
        self.assertIn("printer.emergency_stop", self.moon.sent)

    async def test_feed(self):
        await self.refused("tune_cold", kind="feed", id="extruder1")
        self.moon.heat["extruder1"].update(target=210.0, temperature=210.0)
        run = await self.go(kind="feed", id="extruder1")
        self.assertEqual((run["error"], run["asked"], run["distance"]), (None, 50, 22.5))
        self.assertEqual(self.moon.active, "extruder")
        self.assertEqual(self.moon.sent[-2:], ["RESTORE_GCODE_STATE NAME=klippantry_feed", "ACTIVATE_EXTRUDER EXTRUDER=extruder"])
        # A failed feed still gives the state and the tool back, once.
        self.moon.sent.clear()
        self.moon.fails = ("G1",)
        run = await self.go(kind="feed", id="extruder1")
        self.assertEqual(run["error"], {"text": "no G1"})
        self.assertEqual(sum("RESTORE" in s for s in self.moon.sent), 1)
        self.assertEqual(self.moon.active, "extruder")
        # The state was never saved: nothing to give back.
        self.moon.sent.clear()
        self.moon.fails = ("SAVE_GCODE",)
        await self.go(kind="feed", id="extruder1")
        self.assertFalse(any("RESTORE" in s for s in self.moon.sent))

    async def test_refusals(self):
        for body in ({}, {"kind": "check", "id": "fan", "target": 60}, {"kind": "check", "id": "extruder", "target": 400},
                     {"kind": "check", "id": "extruder", "target": "200"}, {"kind": "pid", "id": "extruder\nM112", "target": 200},
                     {"kind": "pid", "id": "extruder", "target": float("nan")}):
            await self.refused("bad_request", **body)
        self.moon.settings["extruder"]["max_extrude_only_distance"] = 0
        await self.refused("tune_short", kind="feed", id="extruder")
        self.moon.settings["extruder"]["rotation_distance"] = None
        await self.refused("tune_no_stepper", kind="feed", id="extruder")
        self.moon.klippy_state = "shutdown"
        await self.refused("tune_lost", kind="check", id="extruder", target=200)

    async def test_reversed(self):
        self.moon.heat["extruder"].update(target=210.0, temperature=210.0)
        self.moon.settings["extruder"]["live"] = -22.5
        run = await self.go(kind="feed", id="extruder")
        self.assertEqual(run["error"], {"code": "tune_reversed"})

    async def test_print_takes_over(self):
        """The same temperature, but it is the print's now."""
        self.moon.most = 100
        await self.runs.start({"kind": "check", "id": "extruder", "target": 200, "fan": 50})
        await asyncio.sleep(0.01)
        self.moon.printing = True
        run = self.runs.current
        await self.runs.task
        self.assertEqual(run["error"], {"code": "tune_changed"})
        self.assertEqual(self.moon.heat["extruder"]["target"], 200)
        self.assertNotIn("M107", self.moon.sent)
        self.assertFalse(self.path.exists())

    async def test_line_lost_while_heating(self):
        """Without an answer nothing counts as off, and nothing else may begin."""
        self.moon.most = 100
        await self.runs.start({"kind": "check", "id": "extruder", "target": 200})
        await asyncio.sleep(0.01)
        self.moon.connected = False
        await asyncio.sleep(0.3)
        self.assertTrue(self.path.exists())
        await self.refused("job_running", kind="check", id="extruder", target=200)
        self.moon.connected = True
        await asyncio.wait_for(self.runs.task, 5)
        self.assertEqual(self.moon.heat["extruder"]["target"], 0)
        self.assertFalse(self.path.exists())

    async def test_line_lost_while_tuning(self):
        async def broken(script):
            self.moon.sent.append(script)
            if script.startswith("PID"):
                self.moon.heat["extruder"]["target"] = 210.0
                self.moon.working = "Printing"
                self.moon.say("PID parameters: pid_Kp=1 pid_Ki=1 pid_Kd=1")
                self.moon.session = 2
                raise MoonrakerError("connection lost")
        with patch.object(self.moon, "gcode", broken):
            await self.runs.start({"kind": "pid", "id": "extruder", "target": 210})
            run = self.runs.current
            work = asyncio.ensure_future(self.quickly(self.runs.task))
            await asyncio.sleep(0.05)
            self.assertFalse(work.done(), "Klipper is still tuning")
            self.assertEqual(len(self.moon.sent), 1)
            with patch.object(runs, "ENDLESS", 0):
                await work
        self.assertEqual(self.moon.sent[-1], "printer.emergency_stop")
        self.assertNotIn("pid", run)

    async def test_service_ended(self):
        self.moon.most = 100
        await self.runs.start({"kind": "check", "id": "extruder", "target": 200, "fan": 40})
        await asyncio.sleep(0.01)
        self.runs.task.cancel()
        await asyncio.gather(self.runs.task, return_exceptions=True)
        self.assertEqual(self.moon.heat["extruder"]["target"], 200)
        await runs.Runs(self.printer, self.path).tidy()
        self.assertEqual(self.moon.heat["extruder"]["target"], 0)
        self.assertEqual(self.moon.sent[-1], "M107")
        self.assertFalse(self.path.exists())

    async def test_queued_command(self):
        """The line breaks while our command waits behind another one: it still comes."""
        async def broken(script):
            self.moon.sent.append(script)
            if "TARGET=200" in script:
                self.moon.working = "Printing"
                raise MoonrakerError("connection lost")
            self.moon.heat["extruder"]["target"] = 0.0
        with patch.object(self.moon, "gcode", broken):
            await self.runs.start({"kind": "check", "id": "extruder", "target": 200.04})
            work = asyncio.ensure_future(self.quickly(self.runs.task))
            await asyncio.sleep(0.05)
            self.assertFalse(work.done())
            self.moon.heat["extruder"]["target"], self.moon.working = 200.0, "Ready"
            await asyncio.wait_for(work, 5)
        self.assertEqual(self.moon.heat["extruder"]["target"], 0)

    async def test_print_begins_with_the_fan(self):
        real = self.moon.gcode

        async def slow(script):
            await real(script)
            self.moon.printing = script.startswith("M106")
        with patch.object(self.moon, "gcode", slow):
            run = await self.go(kind="check", id="extruder", target=200, fan=50)
        self.assertEqual(run["error"], {"code": "tune_changed"})
        self.assertFalse(any("TARGET" in x for x in self.moon.sent))

    async def test_service_restarted(self):
        self.moon.heat["extruder"]["target"] = 210.0
        self.path.write_text(json.dumps({"id": "extruder", "target": 210, "time": runs.time.time() - 60}))
        await self.runs.tidy()
        self.assertEqual(self.moon.heat["extruder"]["target"], 0)
        self.assertFalse(self.path.exists())
        self.assertTrue(self.moon.sent)
        # Someone has chosen another temperature since.
        self.moon.heat["extruder"]["target"] = 190.0
        self.path.write_text(json.dumps({"id": "extruder", "target": 210, "time": runs.time.time() - 60}))
        await self.runs.tidy()
        self.assertEqual(self.moon.heat["extruder"]["target"], 190)


if __name__ == "__main__":
    unittest.main()

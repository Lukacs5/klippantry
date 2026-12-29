"""What the pages ask the service for: plans, measurements, stopping, passwords, the terminal."""
import asyncio
import json
import tempfile
from pathlib import Path
from unittest.mock import patch

from tornado.httpclient import HTTPRequest
from tornado.testing import gen_test
from tornado.websocket import websocket_connect

from klippantry import auth
from tests import test_backend


class Measuring(test_backend.Service):
    def setUp(self):
        super().setUp()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        mock = patch("klippantry.measure.TMP", self.tmp)
        mock.start()
        self.addCleanup(mock.stop)

    def sensor(self, homed="xyz"):
        """Klipper with an accelerometer, which leaves its files in /tmp."""
        machine = self.machines[0]
        machine.status = {"toolhead": {"homed_axes": homed},
                          "configfile": {"settings": {"adxl345": {}, "resonance_tester": {}}}}

        def gcode(script):
            if "NAME=" in script:
                axis = script.split("AXIS=")[1].split()[0].lower()
                name = script.split("NAME=")[1]
                (self.tmp / ("resonances_%s_%s.csv" % (axis, name))).write_text("freq,psd\n1,2\n")
        machine.gcode = gcode

    def scripts(self):
        return [p["script"].split(" NAME=")[0] for m, p in self.machines[0].calls if m == "printer.gcode.script"]

    async def measured(self, ask):
        while self.a.measurements.running:
            await asyncio.sleep(.005)
        return (await ask("p/a/measurements"))[1]

    @gen_test
    async def test_run_keep_label_delete(self):
        self.sensor()
        await self.connect()
        ask = await self.login()
        self.assertEqual(await ask("p/a/measurements", dict(action="run", kind="belts")), (200, {"ok": True}))
        item, = (await self.measured(ask))["items"]
        self.assertEqual(self.scripts(), ["TEST_RESONANCES AXIS=1,1 OUTPUT=resonances",
                                          "TEST_RESONANCES AXIS=1,-1 OUTPUT=resonances"])
        self.assertEqual((item["kind"], item["label"], len(item["files"])), ("belts", "", 2))
        path = "p/a/measurements/%s/" % item["id"]
        self.assertEqual(await ask(path + item["files"][0]), (200, "freq,psd\n1,2\n"))
        await ask("p/a/measurements", dict(action="label", id=item["id"], label="new belts" + "x" * 100))
        listed = (await ask("p/a/measurements"))[1]["items"]
        self.assertEqual(listed[0]["label"], ("new belts" + "x" * 100)[:80])
        # The other printer has measurements of its own.
        self.assertEqual((await ask("p/b/measurements"))[1]["items"], [])
        self.assertEqual((await ask("p/a/measurements", dict(action="delete", id=item["id"])))[0], 200)
        self.assertEqual((await ask("p/a/measurements"))[1]["items"], [])
        self.assertEqual((await ask(path + item["files"][0]))[0], 404)

    @gen_test
    async def test_home_first(self):
        self.sensor(homed="xy")
        await self.connect()
        ask = await self.login()
        await ask("p/a/measurements", dict(action="run", kind="shaper_x"))
        await self.measured(ask)
        await ask("p/a/measurements", dict(action="run", kind="noise"))
        await self.measured(ask)
        self.assertEqual(self.scripts(), ["G28", "SHAPER_CALIBRATE AXIS=X", "MEASURE_AXES_NOISE"])

    @gen_test
    async def test_refused(self):
        await self.connect()
        ask = await self.login()
        run = dict(action="run", kind="shaper")
        self.assertEqual((await ask("p/a/measurements", run))[1]["error"], "no_accelerometer")
        self.assertEqual((await ask("p/a/measurements", dict(run, kind="G28")))[0], 400)
        self.assertEqual((await ask("p/a/measurements", dict(action="wrong")))[0], 400)
        self.machines[0].printing = "printing"
        self.assertEqual((await ask("p/a/measurements", run))[1]["error"], "printer_busy")
        self.assertEqual(self.scripts(), [])

    @gen_test
    async def test_error_ends_the_run(self):
        self.sensor()
        await self.connect()
        ask = await self.login()
        ws = await websocket_connect(HTTPRequest(
            self.get_url("/klippantry/api/p/a/ws").replace("http:", "ws:"), headers={"Cookie": self.cookie}))
        with patch.object(self.a.moonraker, "gcode", side_effect=RuntimeError("no answer")):
            await ask("p/a/measurements", dict(action="run", kind="shaper"))
            listed = await self.measured(ask)
        self.assertEqual((listed["items"], listed["running"]), ([], None))
        while True:
            message = json.loads(await ws.read_message())
            if message["type"] == "measured":
                break
        self.assertEqual(message["data"], {"id": None, "kind": "shaper", "error": "no answer"})
        ws.close()

    @gen_test
    async def test_files_of_other_tools(self):
        await self.connect()
        ask = await self.login()
        (self.tmp / "resonances_x_mine.csv").write_text("1\n")
        (self.tmp / "secret.csv").write_text("2\n")
        (self.tmp / "raw_data_link.csv").symlink_to(self.tmp / "secret.csv")
        self.assertEqual([f["name"] for f in (await ask("p/a/measurements"))[1]["loose"]], ["resonances_x_mine.csv"])
        for name in ("secret.csv", "raw_data_link.csv", "../resonances_x_mine.csv", "resonances_none.csv"):
            self.assertEqual((await ask("p/a/measurements", dict(action="adopt", name=name)))[0], 404, name)
        _, reply = await ask("p/a/measurements", dict(action="adopt", name="resonances_x_mine.csv"))
        self.assertEqual(await ask("p/a/measurements/%s/resonances_x_mine.csv" % reply["id"]), (200, "1\n"))
        self.assertEqual((await ask("p/a/measurements/%s/meta.json" % reply["id"]))[0], 404)
        for bad in ("..", ".", "../..", "", "none"):
            self.assertEqual((await ask("p/a/measurements", dict(action="delete", id=bad)))[0], 404, bad)
        self.assertEqual(len((await ask("p/a/measurements"))[1]["items"]), 1)

    @gen_test
    async def test_bed_mesh(self):
        mesh = dict(probed_matrix=[[]], mesh_min=[0, 0], mesh_max=[9, 9], profile_name="hot")
        self.machines[0].status = {"bed_mesh": mesh, "heater_bed": {"temperature": 60.04}}
        await self.connect()
        ask = await self.login()
        self.assertEqual((await ask("p/a/mesh", {}))[1]["error"], "no_mesh_loaded")
        mesh["probed_matrix"] = [[.1, .2], [.3, .4]]
        self.assertEqual((await ask("p/a/mesh", dict(label="60 degrees")))[0], 200)
        item, = (await ask("p/a/measurements"))[1]["items"]
        self.assertEqual((item["kind"], item["label"], item["temps"]), ("mesh", "60 degrees", {"heater_bed": 60.0}))
        self.assertEqual(item["mesh"], dict(matrix=[[.1, .2], [.3, .4]], min=[0, 0], max=[9, 9], profile="hot"))


class Addons(test_backend.Service):
    @gen_test
    async def test_plan_install_remove(self):
        await self.connect()
        self.assertEqual((await self.request("p/a/plan", dict(ids=["test"])))[0], 401)
        ask = await self.login()
        for path in ("p/a/plan", "p/a/install"):
            for ids in ([], ["unknown"], ["test", "unknown"]):
                self.assertEqual((await ask(path, dict(ids=ids)))[0], 404)
        self.assertEqual((await ask("p/none/plan", dict(ids=["test"])))[1]["error"], "no_such_printer")
        _, plan = await ask("p/a/plan", dict(ids=["test"]))
        self.assertEqual((plan["order"], plan["blockers"]), (["test"], []))
        self.assertFalse(self.clone.exists())
        _, job = await ask("p/a/install", dict(ids=["test"]))
        await self.finish(self.a.jobs.get(job["id"]))
        self.assertTrue((self.extras / "demo.py").is_symlink())
        self.assertIn("test", (await ask("p/a/installed"))[1]["installed"])
        blocked = (await ask("p/a/plan", dict(ids=["test"])))[1]["blockers"]
        self.assertEqual([b["code"] for b in blocked], ["already_installed"])
        self.assertEqual((await ask("p/a/remove?id=test"))[0], 200)
        _, job = await ask("p/a/remove", dict(id="test"))
        await self.finish(self.a.jobs.get(job["id"]))
        self.assertFalse((self.extras / "demo.py").is_symlink())
        self.assertNotIn("test", (await ask("p/a/installed"))[1]["installed"])

    @gen_test
    async def test_plan_needs_and_conflicts(self):
        await self.connect()
        ask = await self.login()

        def entry(name, method="config-only", **more):
            return dict(id=name, name=name, repo="", printer_cfg="[%s]" % name, install=dict(method=method), **more)
        self.kp.catalog.items = {e["id"]: e for e in (
            entry("base"), entry("top", requires=[dict(id="middle")]),
            entry("middle", requires=[dict(id="base"), dict(id="top")]),      # a circle
            entry("by-hand", "manual"), entry("needs-hand", requires=[dict(id="by-hand")]),
            entry("one", gcode_commands=["PURGE"], conflicts=[dict(id="base", reason="same pin")]),
            entry("two", gcode_commands=["PURGE"]))}

        async def plan(*ids):
            return (await ask("p/a/plan", dict(ids=ids)))[1]
        self.assertEqual((await plan("top"))["order"], ["base", "middle", "top"])
        codes = [(b["code"], b["id"]) for b in (await plan("needs-hand"))["blockers"]]
        self.assertEqual(codes, [("manual_only", "by-hand")])
        self.assertEqual({b["code"] for b in (await plan("one", "base"))["blockers"]}, {"conflict"})
        warning = next(w for w in (await plan("one", "two"))["warnings"] if w["code"] == "same_command")
        self.assertEqual((warning["command"], warning["items"]), ("PURGE", ["one", "two"]))


class Control(test_backend.Service):
    def called(self, method):
        return [m for m, _ in self.machines[0].calls].count(method)

    @gen_test
    async def test_emergency_stop_at_any_time(self):
        await self.connect()
        self.assertEqual((await self.request("p/a/stop", {}))[0], 401)
        ask = await self.login()
        self.machines[0].printing = "printing"
        self.assertEqual((await ask("p/a/stop", {}))[0], 200)
        self.assertEqual(self.called("printer.emergency_stop"), 1)
        # Typed as a command it must not wait behind the one that runs.
        self.assertEqual((await ask("p/a/gcode", dict(script=" m112 ")))[0], 200)
        self.assertEqual((self.called("printer.emergency_stop"), self.called("printer.gcode.script")), (2, 0))
        self.assertNotIn("printer.emergency_stop", [m for m, _ in self.machines[1].calls])

    @gen_test
    async def test_restart_only_when_idle(self):
        await self.connect()
        ask = await self.login()
        self.machines[0].printing = "paused"
        self.assertEqual((await ask("p/a/restart", {}))[1]["error"], "printer_busy")
        self.assertEqual(self.machines[0].restarts, [])
        self.machines[0].printing = "standby"
        self.assertEqual((await ask("p/a/restart", {}))[0], 200)
        self.assertEqual(self.machines[0].restarts, ["firmware"])

    @gen_test
    async def test_motor_current(self):
        await self.connect()
        ask = await self.login()
        current = "SET_TMC_CURRENT STEPPER=stepper_x CURRENT=0.80"
        self.machines[0].printing = "printing"
        self.assertEqual((await ask("p/a/gcode", dict(script=current)))[1]["error"], "printer_busy")
        self.assertEqual((await ask("p/a/gcode", dict(script="DUMP_TMC STEPPER=stepper_x")))[0], 200)
        self.assertEqual((await ask("p/a/gcode", dict(script="DUMP_TMC STEPPER=x\n" + current)))[0], 409)
        self.machines[0].printing = "standby"
        self.assertEqual((await ask("p/a/gcode", dict(script=current)))[0], 200)
        while self.called("printer.gcode.script") < 2:
            await asyncio.sleep(.005)
        sent = [p["script"] for m, p in self.machines[0].calls if m == "printer.gcode.script"]
        self.assertEqual(sent, ["DUMP_TMC STEPPER=stepper_x", current])


class Password(test_backend.Service):
    @gen_test
    async def test_change(self):
        ask = await self.login()
        old = {"Cookie": self.cookie}
        change = dict(action="change", password="test-1234", new="other-1234")
        self.assertEqual((await self.request("session", change))[0], 400)       # not logged in
        self.assertEqual((await ask("session", dict(change, password="wrong")))[1]["error"], "wrong_password")
        code, reply = await ask("session", dict(change, new="short"))
        self.assertEqual((code, reply["error"]), (400, "password_too_short"))
        ws = await websocket_connect(HTTPRequest(
            self.get_url("/klippantry/api/p/a/ws").replace("http:", "ws:"), headers=old))
        self.assertEqual((await ask("session", change))[0], 200)
        new = {"Cookie": self.cookie}
        while await ws.read_message() is not None:
            pass
        self.assertEqual(ws.close_code, 4001)
        # Every other browser has to log in again, this one does not.
        self.assertEqual((await self.request("printers", headers=old))[0], 401)
        self.assertEqual((await self.request("printers", headers=new))[0], 200)
        self.assertEqual((await self.request("session", dict(action="login", password="test-1234")))[0], 403)
        self.assertEqual((await self.request("session", dict(action="login", password="other-1234")))[0], 200)

    @gen_test
    async def test_lock_after_wrong_attempts(self):
        await self.login()

        async def login(password, ip="10.0.0.1"):
            code, reply = await self.request("session", dict(action="login", password=password), {"X-Real-IP": ip})
            return code, reply.get("error"), reply.get("info", {}).get("seconds")
        clock = 1000.0
        with patch.object(auth.time, "time", lambda: clock):
            for _ in range(auth.MAX_FAILS):
                self.assertEqual(await login("wrong"), (403, "wrong_password", None))
            self.assertEqual(await login("test-1234"), (429, "too_many_attempts", auth.LOCK_SECONDS))
            self.assertEqual((await login("test-1234", "10.0.0.2"))[0], 200)    # the others are not locked out
            clock += auth.LOCK_SECONDS + 1
            self.assertEqual((await login("test-1234"))[0], 200)
            self.assertEqual((await login("wrong"))[0], 403)                    # and the count starts anew


class Shell(test_backend.Service):
    async def terminal(self, headers):
        ws = await websocket_connect(HTTPRequest(
            self.get_url("/klippantry/api/pty/terminal").replace("http:", "ws:"), headers=headers))
        self.addCleanup(ws.close)
        return ws

    @gen_test
    async def test_switched_off(self):
        await self.login()
        with patch("klippantry.app.Pty") as pty:
            ws = await self.terminal({"Cookie": self.cookie})
            self.assertIsNone(await ws.read_message())
            self.assertEqual(ws.close_code, 4003)
            pty.assert_not_called()

    @gen_test
    async def test_needs_login(self):
        self.args.no_terminal = False
        with patch("klippantry.app.Pty") as pty:
            with self.assertRaisesRegex(Exception, "401"):
                await self.terminal({})
            pty.assert_not_called()

    @gen_test
    async def test_shell(self):
        self.args.no_terminal = False
        await self.login()
        with patch.dict("os.environ", SHELL="/bin/sh", HOME=str(self.root), PS1="$ "):
            ws = await self.terminal({"Cookie": self.cookie})
            await ws.write_message(json.dumps(dict(rows=11, cols=77)))
            await ws.write_message(b"stty size; exit\n", binary=True)
            seen = b""
            while True:
                data = await ws.read_message()
                if data is None:
                    break
                seen += data
        self.assertIn(b"11 77", seen)
        self.assertEqual(ws.close_code, 1000)

"""Controllers on USB and CAN, as Klippantry finds them.

Everything is simulated (dev/fake_board.py) unless one of these names a device that is really there:

    KLIPPANTRY_TEST_USB=/dev/serial/by-id/usb-Klipper_...-if00
    KLIPPANTRY_TEST_CAN=can0:0e0d81e4210c      (interface and UUID)

Then the tests for that kind also run with it. They only look: USB is read from /sys, and a CAN bus is
asked who has no address yet. Nothing is reset, configured or flashed, and other devices are left alone.
"""
import asyncio
import json
import os
import re
import subprocess
import sys
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import MagicMock, patch

from tornado.testing import gen_test

from klippantry import canbus
from klippantry.jobs import Jobs
from klippantry.util import UserError
from tests.test_backend import Service

SOURCE = Path(__file__).resolve().parents[1]
USB = os.environ.get("KLIPPANTRY_TEST_USB", "")
CAN = os.environ.get("KLIPPANTRY_TEST_CAN", "")
MOONRAKER = os.environ.get("KLIPPANTRY_TEST_MOONRAKER", "http://127.0.0.1:7125")
KLIPPER = Path(os.environ.get("KLIPPANTRY_TEST_KLIPPER", "~/klipper")).expanduser()
MAINBOARD = "3b0041001850425539393020"      # serial number of an STM32
BOARD = "0e0d81e4210c"


IDLE = ("standby", "complete", "cancelled", "error")
KLIPPER_SERVICE = re.compile(r"klipper(?![_-]?mcu)([_-].+)?")


def printing(url=None):
    """Why the bus must not be asked now, or None when it is certain that nothing prints.

    Klipper goes on printing without Moonraker, so silence is no good sign.
    """
    url = (url or MOONRAKER).rstrip("/")

    def ask(path):
        # Never through a proxy: this is a printer on the local network.
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(url + path, timeout=5) as reply:
            return json.load(reply)["result"]
    try:
        try:
            state = ask("/printer/objects/query?print_stats")["status"]["print_stats"]["state"]
            return None if state in IDLE else "The printer is %s" % (state or "in an unknown state")
        except urllib.error.HTTPError as exc:
            if exc.code != 503:
                raise
        # Moonraker has no line to Klipper. Fine if Klipper was stopped, as for a board it uses.
        services = {name: s["active_state"] for name, s in ask("/machine/system_info")["system_info"]["service_state"].items()
                    if KLIPPER_SERVICE.fullmatch(name)}
        if services and set(services.values()) <= {"inactive", "failed"}:
            return None
        return "Moonraker does not reach Klipper, and it is not certain that Klipper is stopped"
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        return "Moonraker gave no clear answer (%s), so Klipper may be printing" % exc


def can_target(text):
    match = re.fullmatch(r"([A-Za-z0-9_][A-Za-z0-9_-]{0,14}):([0-9a-fA-F]{12})", text)
    if not match:
        raise ValueError("KLIPPANTRY_TEST_CAN is interface:UUID, e.g. can0:0e0d81e4210c")
    return match[1], match[2].lower()


class Devices(Service):
    def board(self, *args):
        """Plug the simulated device in, or another one instead of it."""
        self.sim = self.root / "devices"
        subprocess.run([sys.executable, SOURCE / "dev/fake_board.py", "--root", self.sim, *args],
                       check=True, stdout=subprocess.DEVNULL, timeout=10)
        self.kp.boards.root = self.sim

    async def items(self):
        return (await self.kp.boards.refresh(force=True))["items"]

    async def search(self, interface="can0"):
        return await self.kp.boards.search(self.a, dict(interface=interface))


class Simulated(Devices):
    @gen_test
    async def test_usb_from_empty_to_klipper(self):
        await self.connect()
        for stage in ("dfu", "katapult", "klipper"):
            self.board(stage)
            item, = await self.items()
            self.assertEqual(item["state"], stage)
            self.assertEqual(item["used_by"], [])
            self.assertEqual(bool(item["path"]), stage != "dfu")
            self.assertEqual(item["chip"], "" if stage == "dfu" else "stm32g0b1")
        self.board("none")
        self.assertEqual(await self.items(), [])

    @gen_test
    async def test_usb_in_use(self):
        await self.connect()
        self.board("klipper")
        item, = await self.items()
        (self.a.configs.dir / "printer.cfg").write_text("[mcu]\nserial: %s\n" % item["path"])
        item, = await self.items()
        self.assertEqual(item["used_by"], ["A"])

    @gen_test
    async def test_boards_behind_a_mainboard(self):
        """A mainboard as CAN bridge, and another board on its bus."""
        await self.connect()
        own = canbus.bridge_uuid(MAINBOARD)
        self.board("--device", "bridge", "--serial", MAINBOARD, "--chip", "stm32f446xx",
                   "--node", BOARD + ":klipper:stm32g0b1xx:8")
        data = await self.search()
        self.assertEqual([(i["name"], i["up"], i["bridge"], i["speed"]) for i in data["can"]],
                         [("can0", True, own, None)])
        self.assertEqual({b["uuid"]: b["state"] for b in data["items"] if b.get("bus") == "can"},
                         {own: "klipper", BOARD: "klipper"})
        self.assertIn("can", [b["state"] for b in data["items"]])

        # Its own bus would go with it, so it is refused before anything is done.
        body = dict(name="main", type="ebb12", settings=dict(connection="can", speed=1000000))
        before = (self.sim / ".fake-can.json").read_text()
        with self.assertRaisesRegex(UserError, "can_bridge"):
            await self.kp.boards.firmware(self.a, dict(body, key="can-" + own))
        self.assertEqual((self.sim / ".fake-can.json").read_text(), before)
        self.assertFalse(self.kp.jobs.running)

    @gen_test
    async def test_plain_adapter_is_no_bridge(self):
        await self.connect()
        self.board("--device", "can", "--node", BOARD + ":katapult:stm32g0b1xx:8")
        data = await self.search()
        self.assertEqual([(i["bridge"], i["speed"]) for i in data["can"]], [(None, 1000000)])
        self.assertEqual([b["state"] for b in data["items"] if b.get("bus") == "can"], ["katapult"])

    @gen_test
    async def test_bus_that_is_down(self):
        await self.connect()
        self.board("--device", "bridge", "--serial", MAINBOARD, "--can", "down")
        with self.assertRaisesRegex(UserError, "can_down"):
            await self.search()


class Safeguards(unittest.TestCase):
    """What keeps the tests below away from a printer at work."""

    def answer(self, *replies):
        """What printing() says when Moonraker answers its questions like this."""
        def result(reply):
            if isinstance(reply, Exception):
                raise reply
            context = MagicMock()
            context.__enter__.return_value.read.return_value = json.dumps(reply)
            return context
        opener, left = MagicMock(), iter(replies)
        opener.open.side_effect = lambda *args, **kwargs: result(next(left))
        with patch("urllib.request.build_opener", return_value=opener):
            return printing("http://printer")

    def test_only_an_idle_printer(self):
        def state(name):
            return dict(result=dict(status=dict(print_stats=dict(state=name))))
        for name in IDLE:
            self.assertIsNone(self.answer(state(name)), name)
        for name in ("printing", "paused", "", None, "something new"):
            self.assertTrue(self.answer(state(name)), name)
        for reply in ({}, [], dict(result=None), dict(result=dict(status={})), TimeoutError(),
                      urllib.error.URLError(ConnectionRefusedError()), urllib.error.URLError("timed out"),
                      urllib.error.HTTPError("", 401, "", {}, None)):
            self.assertTrue(self.answer(reply), reply)

    def test_only_a_stopped_klipper(self):
        """Moonraker without Klipper: it says 503, and which services run."""
        def services(**states):
            return dict(result=dict(system_info=dict(service_state={
                name.replace("_", "-"): dict(active_state=state) for name, state in states.items()})))
        gone = urllib.error.HTTPError("", 503, "", {}, None)
        for good in (services(klipper="inactive", klipper_mcu="active", moonraker="active"),
                     services(klipper_1="inactive", klipper_2="failed", KlipperScreen="active")):
            self.assertIsNone(self.answer(gone, good))
        for bad in (services(klipper="active"), services(klipper="activating"), services(moonraker="active"),
                    services(klipper_1="inactive", klipper_2="active"), services(), {}, TimeoutError()):
            self.assertTrue(self.answer(gone, bad), bad)

    def test_device_is_named_in_full(self):
        self.assertEqual(can_target("can0:0E0D81E4210C"), ("can0", BOARD))
        for bad in ("can0", BOARD, "can0:auto", "can0; reboot:" + BOARD, "can0:" + BOARD + "0"):
            with self.assertRaises(ValueError):
                can_target(bad)


class Physical(Devices):
    """Only with a device named by the user, and only looking."""

    def setUp(self):
        super().setUp()
        self.kp.boards.root = Path("/")

        # Whatever changes later, nothing here starts a job.
        def refuse(*args, **kwargs):
            raise AssertionError("A test with a physical device wanted to change something.")
        for name in ("start", "_exec"):
            mock = patch.object(Jobs, name, refuse)
            mock.start()
            self.addCleanup(mock.stop)

    @unittest.skipUnless(USB, "KLIPPANTRY_TEST_USB names no device")
    @gen_test
    async def test_usb(self):
        await self.connect()
        self.assertTrue(Path(USB).exists(), "Not connected: " + USB)
        tty = os.path.realpath(USB)
        items = await self.items()
        # A mainboard that is a CAN bridge has no serial device: see KLIPPANTRY_TEST_CAN.
        found = [b for b in items if b["path"] and os.path.realpath(b["path"]) == tty]
        self.assertEqual(len(found), 1, "Klippantry sees: %s" % [b["path"] for b in items])
        self.assertIn(found[0]["state"], ("klipper", "katapult", "device", "unknown"))

    @unittest.skipUnless(CAN, "KLIPPANTRY_TEST_CAN names no device")
    @gen_test(timeout=30)
    async def test_can(self):
        name, uuid = can_target(CAN)
        reason = await asyncio.to_thread(printing)
        if reason:
            self.fail(reason + ". The bus is not asked.")
        await self.connect()
        self.a.host.klipper = KLIPPER
        up = [i["name"] for i in (await self.kp.boards.refresh(force=True))["can"] if i["up"]]
        self.assertIn(name, up, "This CAN network is not up.")
        data = await self.search(name)
        adapter, = (i for i in data["can"] if i["name"] == name)
        found = {b["uuid"]: b["state"] for b in data["items"] if b.get("bus") == "can"}
        if adapter["bridge"] == uuid:
            return          # The mainboard itself: recognized without asking it.
        self.assertIn(uuid, found, "No answer. A board that a running Klipper uses does not answer: "
                      "stop Klipper, switch the board off and on, and try again.")
        self.assertIn(found[uuid], ("klipper", "katapult"))


if __name__ == "__main__":
    unittest.main()

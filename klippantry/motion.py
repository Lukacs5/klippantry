"""How far each axis has travelled, and the live view of an accelerometer or a load cell.

Klipper offers its executed moves and raw sensor samples on its own socket.
Moonraker passes that socket on under /klippysocket.
"""
import asyncio
import json
import logging
import time

from tornado.httpclient import HTTPRequest
from tornado.websocket import websocket_connect

from .util import read_json, write_json

log = logging.getLogger("klippantry.motion")
RETRY = 20
SAVE_EVERY = 300            # a memory card should not be written all the time
KEEP_DAYS = 400
AXES = ("x", "y", "z", "a", "b", "path", "e")
# Klipper's streams by the first word of the sensor's section.
SENSORS = {
    "adxl345": "adxl345/dump_adxl345", "lis2dw": "lis2dw/dump_lis2dw",
    "lis3dh": "lis2dw/dump_lis2dw", "mpu9250": "mpu9250/dump_mpu9250",
    "icm20948": "icm20948/dump_icm20948", "beacon": "beacon/dump_accel",
}

LOAD_CELLS = ("load_cell", "load_cell_probe")


async def open_bridge(moonraker):
    url = moonraker.url.removesuffix("/websocket") + "/klippysocket"
    headers = {"X-Api-Key": moonraker.api_key} if moonraker.api_key else {}
    return await websocket_connect(
        HTTPRequest(url, headers=headers, connect_timeout=10),
        max_message_size=64 << 20)


def request(number, method, params, mark):
    """Every message of this stream will carry {"q": mark}."""
    return json.dumps({"id": number, "method": method, "params": dict(
        params, response_template={"q": mark})})


def moves_request(number, queue):
    return request(number, "motion_report/dump_trapq", {"name": queue}, queue)


def sensor_request(number, section):
    kind, name = section.split(" ")[0], section.split(" ")[-1]
    if section == "beacon":
        name = ""       # how Beacon calls its only sensor
    return request(number, SENSORS[kind], {"sensor": name}, "accel")


def force_request(number, section):
    return request(number, "load_cell/dump_force", {"load_cell": section.split(" ")[-1]}, "force")


class Travel:
    """Adds up the length of all moves, by day."""

    def __init__(self, path, moonraker, enabled):
        self.path = path
        self.moonraker = moonraker
        self.enabled = enabled      # callable: the owner may switch it off
        self.data = read_json(path, None) or {
            "since": time.time(), "total": {}, "days": {}}
        self.conn = None
        self.running = False
        self.dirty = False
        self.saved = time.monotonic()

    def public(self):
        return dict(self.data, running=self.running, enabled=self.enabled())

    async def run(self):
        while True:
            try:
                if self.enabled() and self.moonraker.klippy_state == "ready":
                    await self._follow()
            except Exception as exc:    # an old Moonraker, a lost connection
                log.debug("Moves are not available: %s", exc)
            finally:
                self.stop()
                self.save()
            await asyncio.sleep(RETRY)

    def stop(self):
        self.running = False
        if self.conn is not None:
            self.conn.close()
        self.conn = None

    async def _follow(self):
        report = (await self.moonraker.query("motion_report"))["motion_report"]
        queues = [q for q in report.get("trapq", [])
                  if q == "toolhead" or q.startswith("extruder")]
        self.conn = conn = await open_bridge(self.moonraker)
        for number, queue in enumerate(queues):
            await conn.write_message(moves_request(number, queue))
        while True:
            raw = await conn.read_message()
            if raw is None:
                return
            msg = json.loads(raw)
            if "error" in msg:
                raise ValueError(msg["error"])
            self.running = True
            if "q" in msg:
                self.add(msg["q"], msg["params"].get("data") or [])
                if time.monotonic() - self.saved > SAVE_EVERY:
                    self.save()

    def add(self, queue, moves):
        sums = dict.fromkeys(AXES, 0.0)
        for _, duration, speed, accel, _, (x, y, z) in moves:
            way = abs((speed + 0.5 * accel * duration) * duration)
            if queue != "toolhead":
                sums["e"] += way
                continue
            sums["path"] += way
            sums["x"] += way * abs(x)
            sums["y"] += way * abs(y)
            sums["z"] += way * abs(z)
            # What the two motors of a CoreXY turn for the same move.
            sums["a"] += way * abs(x + y)
            sums["b"] += way * abs(x - y)
        if not any(sums.values()):
            return
        days = self.data["days"]
        today = time.strftime("%Y-%m-%d")
        if today not in days:
            for old in sorted(days)[:-KEEP_DAYS]:
                del days[old]
        for place in (self.data["total"], days.setdefault(today, {})):
            for axis, way in sums.items():
                place[axis] = round(place.get(axis, 0) + way, 3)
        self.dirty = True

    def save(self):
        self.saved = time.monotonic()
        if self.dirty:
            self.dirty = False
            write_json(self.path, self.data)

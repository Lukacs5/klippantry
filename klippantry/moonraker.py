"""One websocket to Moonraker, shared by every open browser page."""
import asyncio
import itertools
import json
import logging

from tornado.websocket import WebSocketClosedError, websocket_connect

from . import __version__

log = logging.getLogger("klippantry.moonraker")
RECONNECT_DELAY = 3
BUSY_STATES = ("printing", "paused")
# Status objects every page needs live. Everything else is asked for on demand.
LIVE = {"webhooks", "print_stats", "motion_report", "display_status",
        "idle_timeout", "input_shaper", "heaters", "toolhead", "gcode_move",
        "virtual_sdcard", "pause_resume", "exclude_object", "fan",
        "manual_probe", "quad_gantry_level", "z_tilt", "firmware_retraction"}
LIVE_PREFIX = ("tmc", "temperature_sensor ", "temperature_fan ",
               "heater_generic ", "heater_bed", "extruder", "heater_fan ",
               "controller_fan ", "fan_generic ", "output_pin ", "pwm_tool ",
               "pwm_cycle_time ", "servo ", "led ", "neopixel ", "dotstar ",
               "pca9533 ", "pca9632 ", "filament_switch_sensor ",
               "filament_motion_sensor ", "mcu")
# Clocks that tick all the time and that no page shows.
QUIET = {"toolhead": {"print_time", "estimated_print_time", "stalls"},
         "idle_timeout": {"printing_time"}, "mcu": {"last_stats"}}
# Moonraker's own events that pages listen to.
PASSED_ON = {"notify_" + name for name in (
    "update_response", "update_refreshed", "active_spool_set",
    "filelist_changed", "history_changed", "job_queue_changed",
    "webcams_changed", "power_changed", "service_state_changed",
    "cpu_throttled", "announcement_update", "announcement_dismissed")}


class MoonrakerError(Exception):
    pass


class Moonraker:
    def __init__(self, url, api_key=None, service="klipper", also=lambda name: False):
        self.url = url
        self.service = service      # of the Klipper behind this Moonraker
        self.api_key = api_key
        self.also = also            # which further Klipper objects pages show
        self.conn = None
        self.session = 0            # counts connections, to notice a new one
        self.ids = itertools.count(1)
        self.pending = {}
        self.status = {}
        self.objects = []
        self.objects_configured = set()     # sections of the running config
        self.klippy_state = "disconnected"
        self.listeners = set()      # callables: fn(kind, payload)
        self.dirty = {}

    # ---- connection -------------------------------------------------------
    async def run(self):
        while True:
            try:
                self.conn = await asyncio.wait_for(
                    websocket_connect(self.url, max_message_size=64 << 20,
                                      ping_interval=20), 10)
                await self._session()
            except (OSError, asyncio.TimeoutError, MoonrakerError) as exc:
                log.debug("Moonraker connection: %s", exc)
            except Exception:       # keep the reconnect loop alive
                log.exception("Moonraker connection failed")
            self._closed()
            await asyncio.sleep(RECONNECT_DELAY)

    def _closed(self):
        if self.conn is not None:
            self.conn.close()
        self.conn = None
        for fut in self.pending.values():
            if not fut.done():
                fut.set_exception(MoonrakerError("connection lost"))
        self.pending.clear()
        self._set_klippy("disconnected")

    async def _session(self):
        reader = asyncio.ensure_future(self._read())
        try:
            ident = {"client_name": "Klippantry", "version": __version__,
                     "type": "other",
                     "url": "http://localhost"}
            if self.api_key:
                ident["api_key"] = self.api_key
            await self.call("server.connection.identify", ident)
            self.session += 1
            await self.refresh_klippy()
            await reader
        finally:
            reader.cancel()
            await asyncio.gather(reader, return_exceptions=True)

    async def _read(self):
        while True:
            raw = await self.conn.read_message()
            if raw is None:
                return
            msg = json.loads(raw)
            if "id" in msg and "method" not in msg:
                fut = self.pending.pop(msg["id"], None)
                if fut and not fut.done():
                    if "error" in msg:
                        fut.set_exception(MoonrakerError(
                            msg["error"].get("message", "unknown error")))
                    else:
                        fut.set_result(msg.get("result"))
            else:
                self._notify(msg.get("method"), msg.get("params", []))

    def _notify(self, method, params):
        if method == "notify_status_update":
            self._merge(params[0])
        elif method == "notify_gcode_response":
            self.emit("gcode", params[0])
        elif method == "notify_klippy_ready":
            asyncio.ensure_future(self._safe_refresh())
        elif method == "notify_klippy_shutdown":
            self._set_klippy("shutdown")
        elif method == "notify_klippy_disconnected":
            self._set_klippy("disconnected")
        elif method in PASSED_ON:
            self.emit(method[len("notify_"):], params[0] if params else None)

    async def _safe_refresh(self):
        try:
            await self.refresh_klippy()
        except MoonrakerError as exc:
            log.info("Klipper refresh: %s", exc)

    # ---- state ------------------------------------------------------------
    def emit(self, kind, payload):
        for fn in list(self.listeners):
            fn(kind, payload)

    def _set_klippy(self, state):
        if state != self.klippy_state:
            self.klippy_state = state
            if state == "disconnected":
                self.status = {}
            self.emit("klippy", state)

    def _merge(self, update):
        for name, fields in update.items():
            quiet = QUIET.get(name.split(" ")[0])
            if quiet:
                fields = {k: v for k, v in fields.items() if k not in quiet}
                if not fields:
                    continue
            self.status.setdefault(name, {}).update(fields)
            self.dirty.setdefault(name, {}).update(fields)
        state = update.get("webhooks", {}).get("state")
        if state:
            self._set_klippy(state)

    def take_dirty(self):
        dirty, self.dirty = self.dirty, {}
        return dirty

    async def refresh_klippy(self):
        info = await self.call("server.info")
        if not info.get("klippy_connected"):
            self._set_klippy("disconnected")
            return
        self.objects = (await self.call("printer.objects.list"))["objects"]
        wanted = {name: None for name in self.objects
                  if name in LIVE or name.startswith(LIVE_PREFIX) or self.also(name)}
        # Is there something SAVE_CONFIG would keep? The rest of it is large.
        wanted["configfile"] = ["save_config_pending"]
        result = await self.call("printer.objects.subscribe",
                                 {"objects": wanted})
        # Before the next await: later notifications are newer than this.
        self.status = {}
        self._merge(result["status"])
        settings = (await self.query("configfile"))["configfile"]["settings"]
        self.objects_configured = set(settings)
        self._set_klippy(info.get("klippy_state", "ready"))
        self.emit("objects", self.objects)

    @property
    def connected(self):
        return self.conn is not None

    @property
    def print_state(self):
        return self.status.get("print_stats", {}).get("state", "")

    @property
    def busy(self):
        return self.print_state in BUSY_STATES

    # ---- calls ------------------------------------------------------------
    async def call(self, method, params=None, timeout=30):
        if self.conn is None:
            raise MoonrakerError("Moonraker is not connected")
        rid = next(self.ids)
        fut = asyncio.get_event_loop().create_future()
        self.pending[rid] = fut
        msg = {"jsonrpc": "2.0", "method": method, "id": rid}
        if params:
            msg["params"] = params
        try:
            await self.conn.write_message(json.dumps(msg))
            return await asyncio.wait_for(fut, timeout)
        except WebSocketClosedError:
            raise MoonrakerError("connection lost") from None
        except asyncio.TimeoutError:
            raise MoonrakerError("Moonraker did not answer in time") from None
        finally:
            self.pending.pop(rid, None)

    async def query(self, *names, timeout=30):
        result = await self.call("printer.objects.query",
                                 {"objects": {n: None for n in names}}, timeout)
        return result["status"]

    async def is_idle(self):
        """Asks now instead of trusting the cache. Raises if nobody knows."""
        info = await self.call("server.info", timeout=10)
        if info.get("klippy_state") == "disconnected":
            # Perhaps only Moonraker lost its line to a Klipper that prints on.
            info = await self.call("machine.system_info", timeout=10)
            state = info["system_info"].get("service_state") or {}
            if (state.get(self.service) or {}).get("active_state") in (
                    "inactive", "failed"):
                return True
            raise MoonrakerError("Klipper state unknown")
        # Klipper's own word; Moonraker's may be from before a reconnection.
        state = (await self.call("printer.info", timeout=10)).get("state")
        # Klipper stays in "startup" while the printer is switched off.
        if state in ("startup", "error", "shutdown"):
            return True
        if state != "ready":
            raise MoonrakerError("Klipper state unknown")
        stats = (await self.query("print_stats")).get("print_stats", {})
        if not stats.get("state"):
            raise MoonrakerError("Print state unknown")
        return stats["state"] not in BUSY_STATES

    async def service_names(self):
        """With several printers on one host, only ours may be restarted."""
        try:
            info = await self.call("machine.system_info", timeout=10)
            ids = info["system_info"].get("instance_ids") or {}
        except (MoonrakerError, KeyError):
            ids = {}
        return ids.get("klipper") or "klipper"

    async def gcode(self, script):
        # Calibrations run for many minutes: no practical time limit.
        return await self.call("printer.gcode.script", {"script": script},
                               timeout=6 * 3600)

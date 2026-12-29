"""Klippantry with its web pages and pretended printers, for the browser tests.

    python -m tests.pretend [--printers 2] [--terminal] [--web web]

prints one line of JSON (address and setup code) and runs until it is stopped. Everything
lives in a temporary folder; no real printer, board or home folder is touched.

GET /pretend tells what each printer was asked and what its configuration holds now.
POST /pretend {"printer": "a", "printing": "printing"} changes a printer.
"""
import argparse
import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

import tornado.httpserver
import tornado.ioloop
import tornado.netutil
import tornado.web

from klippantry import jobs
from klippantry.app import Klippantry, PublicConfig, make_app
from klippantry.util import write_json
from tests.test_backend import FakeKlippy, FakeMoon

# What Mainsail asks for before it shows a page. Without these it stops at "Connecting".
MAINSAIL = {
    "machine.proc_stats": {
        "moonraker_stats": [{"time": 1, "cpu_usage": 1, "memory": 1000, "mem_units": "kB"}],
        "throttled_state": {"bits": 0, "flags": []}, "cpu_temp": 40, "network": {}, "system_cpu_usage": {"cpu": 1},
        "system_memory": {"total": 4000, "available": 3000, "used": 1000}, "system_uptime": 10,
        "websocket_connections": 1},
    "server.database.list": {"namespaces": []},
    "server.database.get_item": {"value": {}},
    "server.gcode_store": {"gcode_store": []},
    "server.files.get_directory": {"dirs": [], "files": [], "disk_usage": {"total": 1, "used": 0, "free": 1},
                                   "root_info": {"name": "x", "permissions": "rw"}},
    "server.files.list": [],
    "server.files.roots": [],
    "server.config": {"config": {}, "orig": {}, "files": []},
    "server.temperature_store": {},
    "server.webcams.list": {"webcams": []},
    "server.announcements.list": {"entries": [], "feeds": []},
    "server.connection.identify": {"connection_id": 1},
}
# A motor driver, so that the page for motors has something to show.
DRIVER = "tmc2209 stepper_x"
STATUS = {
    DRIVER: {"run_current": .8, "hold_current": .5, "drv_status": None, "temperature": None},
    "toolhead": {"homed_axes": ""},
    "configfile": {"settings": {"printer": {}, DRIVER: {"run_current": .8}}, "save_config_pending_items": {}},
}


class Moon(FakeMoon):
    def open(self):
        self.machine.pages.add(self)
        # Moonraker says something every second. After ten silent ones Mainsail connects anew.
        self.beat = tornado.ioloop.PeriodicCallback(self.alive, 1000)
        self.beat.start()

    def alive(self):
        self.write_message({"jsonrpc": "2.0", "method": "notify_proc_stat_update",
                            "params": [MAINSAIL["machine.proc_stats"]]})

    def on_close(self):
        self.beat.stop()
        self.machine.pages.discard(self)

    def on_message(self, message):
        request = json.loads(message)
        if request["method"] not in MAINSAIL:
            return super().on_message(message)
        self.write_message({"jsonrpc": "2.0", "id": request["id"], "result": MAINSAIL[request["method"]]})


class Pretend(tornado.web.RequestHandler):
    def initialize(self, machines, kp):
        self.machines, self.kp = machines, kp

    def get(self):
        self.finish({pid: {
            "asked": [[method, params] for method, params in m.calls], "restarts": m.restarts,
            "files": {str(p.relative_to(self.kp.printers[pid].configs.dir)): p.read_text()
                      for p in sorted(self.kp.printers[pid].configs.dir.rglob("*")) if p.is_file()},
        } for pid, m in self.machines.items()})

    def post(self):
        change = json.loads(self.request.body)
        machine = self.machines[change.pop("printer", "a")]
        vars(machine).update(change)
        news = {"method": "notify_status_update", "jsonrpc": "2.0",
                "params": [{"print_stats": {"state": machine.printing}}, 1.0]}
        for page in machine.pages:
            page.write_message(news)
        self.finish({})


class Pages(tornado.web.StaticFileHandler):
    """Like nginx: a path without a file is a page of the interface."""

    def validate_absolute_path(self, root, absolute_path):
        if not os.path.isfile(absolute_path):
            absolute_path = os.path.join(root, "index.html")
        return super().validate_absolute_path(root, absolute_path)


def listen(app):
    """A free port on this computer only."""
    server = tornado.httpserver.HTTPServer(app)
    sockets = tornado.netutil.bind_sockets(0, "127.0.0.1")
    server.add_sockets(sockets)
    return sockets[0].getsockname()[1]


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--printers", type=int, default=1)
    parser.add_argument("--terminal", action="store_true")
    parser.add_argument("--web", type=Path, default=Path(__file__).resolve().parents[1] / "web")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        os.environ["HOME"] = str(root)          # add-ons would go there
        (root / "klipper/klippy/extras").mkdir(parents=True)
        machines, entries, routes = {}, [], []
        for pid in "abcd"[:args.printers]:
            (root / pid / "config").mkdir(parents=True)
            (root / pid / "config/printer.cfg").write_text("[printer]\nkinematics: corexy\n")
            m = machines[pid] = SimpleNamespace(
                state="ready", message="", usual="", stuck=False, service="active", fail=False, restarts=[],
                calls=[], printing="standby", history=[], status=STATUS, pages=set())
            line = ("/websocket", Moon, {"machine": m})
            port = listen(tornado.web.Application([line, ("/klippysocket", FakeKlippy)]))
            routes.append(("/printers/%s/websocket" % pid, Moon, {"machine": m}))
            if pid == "a":
                routes.append(line)
            entries.append(dict(
                id=pid, name="Printer " + pid.upper(), printer_data=str(root / pid),
                moonraker="http://127.0.0.1:%d" % port, klipper=str(root / "klipper"),
                moonraker_dir=str(root / "moonraker"), klipper_service="klipper-" + pid,
                moonraker_service="moonraker_" + pid))
        write_json(root / "store/printers.json", entries)
        kp = Klippantry(SimpleNamespace(data=root / "store", api_key=None, no_terminal=not args.terminal))
        kp.boards.root = root                   # never this computer's own USB devices
        jobs.SETTLE = .2
        app = make_app(kp)
        app.add_handlers(".*", routes + [
            ("/pretend", Pretend, {"machines": machines, "kp": kp}), ("/config.json", PublicConfig),
            (r"/((?!klippantry/).*)", Pages, {"path": str(args.web), "default_filename": "index.html"})])
        print(json.dumps({"address": "http://127.0.0.1:%d" % listen(app), "code": kp.auth.data["setup_code"]}),
              flush=True)
        await asyncio.gather(*(p.run() for p in kp.printers.values()))


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        sys.exit(0)

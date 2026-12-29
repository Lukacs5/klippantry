"""Klippantry JSON API and websockets."""
import asyncio
import json
import logging
import os
import re
import shutil
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlsplit

import tornado.web
import tornado.websocket

from . import __version__, boardedit, health, probesetup, tuned, updating
from .auth import Auth
from .boardconfig import SPEEDS, choices
from .boards import BASE, CAN_BASE, HINT, Boards
from .catalog import Catalog, Host, git_info, make_plan
from .configs import HEADER, Configs, sections
from .contents import contents
from .jobs import Job, JobFailed, Jobs, Queue, unfinished
from .newer import Newer
from .pages import PageFile
from .panels import Panels
from .printers import definitions, migrate, origin, state
from .measure import RUNS, Measurements
from .migrations import Books
from .moonraker import Moonraker, MoonrakerError
from .motion import LOAD_CELLS, SENSORS, Travel, force_request, moves_request, open_bridge, sensor_request
from .ptys import Pty, Stream
from .runs import Runs
from .usage import Usage
from .util import UserError, expand, read_json, write_json, write_text

log = logging.getLogger("klippantry")
SHAPER_NOW = re.compile(r"shaper_type_([xy]):(\S+) shaper_freq_[xy]:([\d.]+)")
ROOT = Path(__file__).resolve().parent.parent
SESSION_DAYS = 30
# What a page may ask of Moonraker directly, and when.
ANYTIME = {
    "machine.update.status", "machine.system_info", "machine.proc_stats",
    "machine.peripherals.usb", "machine.peripherals.serial",
    "machine.peripherals.video", "machine.peripherals.canbus",
    "server.info", "server.history.totals", "server.gcode_store", "server.temperature_store",
    "server.spoolman.status", "server.spoolman.get_spool_id",
    "printer.info", "printer.gcode.help", "printer.query_endstops.status",
    "printer.print.pause", "printer.print.resume", "printer.print.cancel",
}
ONLY_IDLE = {
    "machine.update.recover",
    "machine.reboot", "machine.shutdown", "machine.services.restart",
    "machine.services.stop", "machine.services.start",
    "printer.print.start", "printer.restart", "printer.firmware_restart",
}
SLOW = {"machine.update.refresh", "printer.print.start",
        "printer.print.pause", "printer.print.resume", "printer.print.cancel"}


class Klippantry:
    def __init__(self, args):
        self.args = args
        self.data = expand(args.data)
        self.data.mkdir(parents=True, exist_ok=True)
        os.chmod(self.data, 0o700)
        self.auth = Auth(self.data / "auth.json")
        self.sockets = set()
        self.jobs = Queue()
        self.shared_path = self.data / "shared.json"
        self.shared = state(self.shared_path)
        self.catalog = Catalog(ROOT / "catalog")
        self.newer, self.lookers = Newer(), ThreadPoolExecutor(3)
        self.panels = Panels(ROOT / "catalog/panels", self.catalog)
        self.guides = read_json(ROOT / "catalog" / "data" / "guides.json", [])
        self.probes = read_json(ROOT / "catalog" / "data" / "probes.json", {})
        self.flows = read_json(ROOT / "catalog" / "data" / "flows.json", {})
        self.books = Books(ROOT / "catalog" / "updates")
        self.books.tell(self.catalog)
        self.care = read_json(ROOT / "catalog" / "data" / "care.json", [])
        path = self.data / "printers.json"
        self.single_cli = not path.exists()
        self.printers = {}
        for entry in definitions(path, args):
            self.printers[entry["id"]] = Printer(self, entry)
        migrate(self.data, next(iter(self.printers.values())))
        self.unfinished = self.data / "unfinished.json"
        Jobs.interrupted(self)
        self.boards = Boards(self, read_json(ROOT / "catalog/data/boards.json", []))


class Printer:
    def __init__(self, server, entry):
        self.server = server
        self.id, self.name = entry["id"], entry["name"]
        self.path = "/printers/" + self.id
        self.klipper_service = entry["klipper_service"]
        self.moonraker_service = entry["moonraker_service"]
        self.data = server.data / "printers" / self.id
        self.data.mkdir(parents=True, exist_ok=True)
        self.settings_path = self.data / "settings.json"
        self.state_path = self.data / "installed.json"
        self.installed_state = state(self.state_path)
        self.catalog = server.catalog
        address = entry["moonraker"]
        if server.single_cli and address.startswith(("ws:", "wss:")):
            ws = address
            self.url = address.replace("ws", "http", 1).removesuffix("/websocket")
        else:
            self.url = origin(address)
            ws = self.url.replace("http", "ws", 1) + "/websocket"
        self.moonraker = Moonraker(
            ws, entry.get("api_key", server.args.api_key), self.klipper_service,
            server.panels.shows)
        config = expand(entry.get("config") or expand(entry["printer_data"]) / "config")
        self.printer_data = expand(entry.get("printer_data") or config.parent)
        self.host = Host(expand(entry["klipper"]), config, self.installed_state,
                         entry["moonraker_dir"], server.shared)
        self.configs = Configs(config, self.data / "backups", self.needed_backups)
        self.measurements = Measurements(self.data / "measurements",
                                         self.moonraker, self.broadcast)
        self.jobs = Jobs(self)
        self.runs = Runs(self, self.data / "run.json")
        self.usage = Usage(self.moonraker)
        self.travel = Travel(self.data / "travel.json", self.moonraker,
                             lambda: self.settings().get("travel") is not False)
        self.pages = set()
        self.live = set()
        self.gcode_log = []
        self.shaper = {}        # as Klipper last reported it, until it restarts
        self.moonraker.listeners.add(self._on_moonraker)

    # ---- events to all open pages ----------------------------------------
    def broadcast(self, kind, payload):
        if self.pages:
            text = json.dumps({"type": kind, "data": payload})
            for page in list(self.pages):
                page.push(text)

    def _on_moonraker(self, kind, payload):
        if kind == "gcode":
            self.gcode_log = (self.gcode_log + [
                {"t": time.time(), "m": payload}])[-300:]
            found = SHAPER_NOW.findall(str(payload))
            if found:
                self.shaper = {**self.shaper, **{
                    axis: {"name": name, "freq": float(freq)}
                    for axis, name, freq in found}}
                self.broadcast("shaper", self.shaper)
        elif kind == "klippy":
            self.shaper = {}
            self.broadcast("shaper", {})
        self.broadcast(kind, payload)

    async def run(self):
        await asyncio.gather(self.moonraker.run(), self.pump(), self.travel.run(), self.snapshots(),
                             self.runs.tidy())

    async def pump(self):
        """Status goes out at most twice a second, however busy Klipper is."""
        while True:
            await asyncio.sleep(0.5)
            dirty = self.moonraker.take_dirty()
            if dirty:
                self.broadcast("status", dirty)

    async def snapshots(self):
        while True:
            await asyncio.sleep(3600)
            try:
                if self.settings().get("autoBackup") is not False and not self.jobs.running:
                    await asyncio.to_thread(self.configs.backup_changed)
            except OSError as exc:      # a full or failing card; the next hour may be better
                logging.warning("No automatic backup: %s", exc)

    # ---- small helpers ----------------------------------------------------
    def settings(self):
        return read_json(self.settings_path, {})

    def trash(self, folder):
        """Nothing is deleted for good: removed folders are parked here."""
        bin_dir = self.data / "removed"
        bin_dir.mkdir(exist_ok=True)
        target = bin_dir / ("%s-%s" % (Path(folder).name,
                                       time.strftime("%Y%m%d-%H%M%S")))
        while target.exists():
            target = target.with_name(target.name + "-1")
        shutil.move(str(folder), str(target))
        return target

    def needed_backups(self):
        """Those of changes that did not reach their end."""
        needed = set()
        for record in unfinished(self.server):
            needed.update([record["backup"]], (name for _, name in record["others"]))
        return needed

    def untracked(self):
        """{add-on: folder} of those Moonraker's update list does not have."""
        listed = self.configs.active("moonraker.conf")
        result = {}
        for addon in self.host.installed(self.catalog, self.configs):
            entry = self.catalog[addon]
            folder = (entry.get("install") or {}).get("clone_dir")
            if (folder and self.host._is_repo_of(expand(folder), entry["repo"])
                    and not any(s in listed for s in sections(entry.get("update_manager")))):
                result[addon] = expand(folder)
        return result

    async def need_idle(self):
        """Nothing may disturb a print; if we cannot tell, we do nothing."""
        try:
            idle = await self.moonraker.is_idle()
        except MoonrakerError:
            raise UserError("printer_unknown", 503) from None
        if not idle:
            raise UserError("printer_busy", 409, name=self.name)
        if self.jobs.running or self.measurements.running or self.runs.current:
            raise UserError("job_running", 409)

    async def locate(self):
        """Klipper itself knows best where it lives."""
        if not self.server.single_cli:
            return
        try:
            info = await self.moonraker.call("printer.info", timeout=5)
            path = Path(info.get("klipper_path") or "")
            if (path / "klippy").is_dir():
                self.host.klipper = path
        except MoonrakerError:
            pass


# ---- request handling -----------------------------------------------------
def forwarded(request, key, default):
    if request.remote_ip == "127.0.0.1":
        return request.headers.get("X-Forwarded-" + key, default)
    return default


class Base(tornado.web.RequestHandler):
    public = False
    scoped = False

    def initialize(self, scoped=False):
        self.scoped = scoped
        self.kp = self.application.kp

    def set_default_headers(self):
        self.set_header("X-Content-Type-Options", "nosniff")
        self.set_header("Referrer-Policy", "no-referrer")
        self.set_header("Cache-Control", "no-store")

    def prepare(self):
        if self.request.method not in ("GET", "HEAD"):
            # A foreign page cannot send this header without our consent.
            if self.request.headers.get("X-Klippantry") != "1":
                raise UserError("bad_request", 403)
        if not self.public and not logged_in(self):
            raise UserError("login_needed", 401)
        if self.scoped:
            self.kp = self.kp.printers.get(self.path_args.pop(0))
            if self.kp is None:
                raise UserError("no_such_printer", 404)

    @property
    def body(self):
        try:
            data = json.loads(self.request.body or b"{}")
        except ValueError:
            raise UserError("bad_request") from None
        if not isinstance(data, dict):
            raise UserError("bad_request")
        return data

    def reply(self, data):
        self.set_header("Content-Type", "application/json")
        self.finish(json.dumps(data))

    def write_error(self, status_code, **kwargs):
        exc = (kwargs.get("exc_info") or (None, None))[1]
        if isinstance(exc, UserError):
            self.set_status(exc.status)
            self.reply({"error": exc.code, "info": exc.info})
        elif isinstance(exc, MoonrakerError):
            self.set_status(502)
            self.reply({"error": "moonraker", "info": {"text": str(exc)}})
        else:
            self.reply({"error": "http_%d" % status_code, "info": {}})

    def log_exception(self, typ, value, tb):
        if not isinstance(value, (UserError, MoonrakerError)):
            super().log_exception(typ, value, tb)


def session_of(handler):
    auth = handler.application.kp.auth
    raw = handler.get_secure_cookie(auth.cookie, max_age_days=SESSION_DAYS)
    session = raw.decode() if raw else ""
    return session if session and auth.valid(session) else None


def logged_in(handler):
    return session_of(handler) is not None


def secure_cookie(request):
    return forwarded(request, "Proto", request.protocol) == "https"


def start_session(handler):
    handler.set_secure_cookie(
        handler.application.kp.auth.cookie, handler.application.kp.auth.new_session(),
        expires_days=SESSION_DAYS, httponly=True, samesite="Strict",
        path="/klippantry", secure=secure_cookie(handler.request))


class Session(Base):
    public = True

    def get(self):
        self.reply({"set_up": self.kp.auth.is_set_up,
                    "logged_in": logged_in(self), "version": __version__})

    async def post(self):
        body, ip = self.body, self.request.remote_ip
        if ip == "127.0.0.1":
            ip = self.request.headers.get("X-Real-IP", ip)
        auth, action = self.kp.auth, body.get("action")
        password = str(body.get("password", ""))
        if action == "logout":
            session = session_of(self)
            if session:
                auth.end(session, SESSION_DAYS)
                for socket in list(self.kp.sockets):
                    if socket.session == session:
                        socket.close(4001, "logged out")
            self.clear_cookie(auth.cookie, path="/klippantry", secure=secure_cookie(self.request))
            return self.reply({"ok": True})
        loop = asyncio.get_event_loop()     # hashing is slow on purpose
        if action == "setup":
            await loop.run_in_executor(None, auth.setup, ip,
                                       str(body.get("code", "")), password)
        elif action == "login":
            await loop.run_in_executor(None, auth.login, ip, password)
        elif action == "change" and logged_in(self):
            await loop.run_in_executor(None, auth.change, ip, password,
                                       str(body.get("new", "")))
            for socket in list(self.kp.sockets):
                socket.close(4001, "password changed")
        else:
            raise UserError("bad_request")
        start_session(self)
        self.reply({"ok": True})


class PublicConfig(Base):
    public = True

    def get(self):
        printers = self.kp.printers.values()
        instances = []
        if len(printers) > 1:
            host = forwarded(self.request, "Host", self.request.host)
            proto = forwarded(self.request, "Proto", self.request.protocol)
            try:
                address = urlsplit("//" + host)
                port = address.port or (443 if proto == "https" else 80)
            except ValueError:
                raise UserError("bad_request") from None
            instances = [dict(hostname=address.hostname, port=port,
                              path=p.path, name=p.name) for p in printers]
        self.reply(dict(defaultLocale="en", defaultMode="dark",
                        defaultTheme="klippantry", hostname=None, port=None,
                        path=None, instancesDB="json" if instances else "moonraker",
                        instances=instances))


class Printers(Base):
    def get(self):
        self.reply([dict(id=p.id, name=p.name, path=p.path,
                         klippy=p.moonraker.klippy_state, busy=p.moonraker.busy)
                    for p in self.kp.printers.values()])


class State(Base):
    """Everything a page needs once, when it opens."""

    async def get(self):
        kp = self.kp
        installed = kp.host.installed(kp.catalog, kp.configs)
        self.reply({
            "version": __version__, "settings": kp.settings(),
            "catalog": list(kp.catalog.items.values()),
            "used_by": kp.catalog.used_by, "installed": installed,
            "guides": kp.server.guides, "flows": kp.server.flows, "care": kp.server.care,
            "panels": kp.server.panels.items,
            "kalico": kp.host.is_kalico, "klippy": kp.moonraker.klippy_state,
            "moonraker": kp.moonraker.connected,
            "status": kp.moonraker.status, "objects": kp.moonraker.objects,
            "jobs": [j.public() for j in kp.jobs.items],
            "measuring": kp.measurements.running, "gcode": kp.gcode_log,
            "shaper": kp.shaper, "run": kp.runs.public(),
            "terminal": not kp.server.args.no_terminal})


class Settings(Base):
    def put(self):
        body = self.body
        if len(self.request.body) > 100_000:
            raise UserError("bad_request")
        write_json(self.kp.settings_path, body)
        self.kp.broadcast("settings", body)
        if not self.kp.travel.enabled():
            self.kp.travel.stop()
        self.reply({"ok": True})


class Installed(Base):
    def get(self):
        kp = self.kp
        found = kp.host.installed(kp.catalog, kp.configs)
        details = {}
        for addon, how in found.items():
            folder = (kp.catalog[addon].get("install") or {}).get("clone_dir")
            details[addon] = {
                "how": how, "version": git_info(expand(folder))
                if folder and expand(folder).is_dir() else None}
        self.reply({"installed": found, "details": details})


class NewerOf(Base):
    """For add-ons with a folder of their own: is there anything newer, and may Moonraker watch it."""
    async def get(self):
        kp = self.kp
        again = bool(self.get_argument("again", ""))
        folders = await asyncio.to_thread(kp.untracked)

        def look(addon, folder):
            answer = kp.server.newer.look(folder, again)
            return answer and {**answer, "can_track": bool(kp.jobs.can_track(addon))}
        loop = asyncio.get_running_loop()
        answers = {addon: loop.run_in_executor(kp.server.lookers, look, addon, folder)
                   for addon, folder in folders.items()}
        # The page waits for 30 seconds. What is not back by then is there the next time.
        if answers:
            await asyncio.wait(answers.values(), timeout=20)
        late = {"newer": None, "checked": time.time(), "changes": None, "can_track": False}
        self.reply({addon: answer.result() if answer.done() else late for addon, answer in answers.items()
                    if not answer.done() or answer.result()})

    async def post(self):
        await self.kp.locate()
        job = await self.kp.jobs.track(str(self.body.get("id")))
        self.reply(job.public())


class Contents(Base):
    async def get(self):
        addon = self.get_argument("id")
        if addon not in self.kp.catalog.items:
            raise UserError("no_such_addon", 404)
        self.reply(await contents(self.kp, addon))


class Health(Base):
    async def get(self):
        self.reply(await health.check(self.kp))


class HealthReport(Base):
    async def get(self):
        content = await health.check(self.kp, download=True)
        self.set_header("Content-Type", "application/zip")
        self.set_header("Content-Disposition", 'attachment; filename="health.zip"')
        self.finish(content)


class UsageOf(Base):
    """Filament by month and material, and how far the axes went."""

    async def get(self):
        try:
            months = await self.kp.usage.get()
        except MoonrakerError:      # history switched off or not connected
            months = None
        self.reply({"months": months, "travel": self.kp.travel.public()})


class Plan(Base):
    async def post(self):
        kp = self.kp
        await kp.locate()
        wanted = [str(i) for i in self.body.get("ids", [])][:20]
        unknown = [i for i in wanted if i not in kp.catalog.items]
        if not wanted or unknown:
            raise UserError("no_such_addon", 404)
        self.reply(make_plan(kp.catalog, kp.host, kp.configs, wanted))


class Install(Base):
    async def post(self):
        kp, body = self.kp, self.body
        await kp.locate()
        wanted = [str(i) for i in body.get("ids", [])][:20]
        if not wanted or any(i not in kp.catalog.items for i in wanted):
            raise UserError("no_such_addon", 404)
        texts = {str(k): str(v) for k, v in body.get("config", {}).items()}
        job = await kp.jobs.install(wanted, texts, set(body.get("skip_config", [])))
        self.reply(job.public())


class Remove(Base):
    def get(self):
        self.reply(self.kp.jobs.removal_plan(self.get_argument("id")))

    async def post(self):
        await self.kp.locate()
        job = await self.kp.jobs.remove(str(self.body.get("id")))
        self.reply(job.public())


class BoardList(Base):
    async def get(self):
        boards = self.kp.server.boards
        self.reply(dict(await boards.refresh(), types=boards.types,
                        header=HEADER % "board-{name}", base=BASE, can_base=CAN_BASE, hint=HINT,
                        speeds=SPEEDS, setup=str(ROOT / "can-setup.sh"),
                        printer=self.kp.id, name=self.kp.name))


class BoardFiles(Base):
    async def get(self):
        await self.kp.locate()
        files, examples = await self.kp.server.boards.files(self.kp)
        name = self.get_query_argument("file", None)
        if name is None:
            chips = await asyncio.to_thread(choices, self.kp.host.klipper)
            return self.reply(dict(files=list(files.values()), chips=chips))
        if name not in examples:
            raise UserError("board_type", 404)
        self.reply(dict(text=examples[name]))


class BoardDownload(Base):
    def get(self):
        download = self.kp.server.boards.download
        if (not download or download[0] != self.kp.id
                or self.get_query_argument("job", download[1]) != download[1]):
            raise UserError("board_expired", 404)
        _, _, name, content = download
        self.set_header("Content-Type", "application/octet-stream")
        self.set_header("Content-Disposition", 'attachment; filename="%s"' % name)
        self.finish(content)


class BoardAction(Base):
    async def post(self, action):
        boards, body = self.kp.server.boards, self.body
        if action == "identify":
            await boards.identify(body.get("key"), body.get("option"))
            return self.reply({"ok": True})
        if action == "ignore":
            await boards.ignore(body.get("key"), body.get("ignored"))
            return self.reply({"ok": True})
        if action in ("look", "outdated"):
            await self.kp.locate()
            return self.reply(await (boards.look(self.kp, body) if action == "look" else boards.outdated(self.kp)))
        if action == "search":
            return self.reply(await boards.search(self.kp, body))
        if action == "preview":
            return self.reply(await boards.preview(self.kp, body))
        if action == "switch":
            job = await boards.edit(self.kp, body)
        elif action == "firmware":
            await self.kp.locate()
            job = await boards.firmware(self.kp, body)
        else:
            job = await boards.config(self.kp, body, remove=action == "remove")
        self.reply(job.public())


class ProbeSetup(Base):
    """A bed scanner: what is there, what a set-up would change, and doing it."""

    async def get(self):
        await self.kp.locate()
        self.reply(await asyncio.to_thread(probesetup.status, self.kp, self.kp.server.probes))

    async def post(self):
        kp, body = self.kp, self.body
        action = body.get("action")
        if action not in ("preview", "apply", "preview_undo", "undo"):
            raise UserError("bad_request")
        await kp.locate()
        # The simulator's serial paths do not start at /dev.
        known = {b["path"] for b in (await kp.server.boards.refresh())["items"] if b["path"]}

        def look():
            if action.endswith("undo"):
                return probesetup.plan_undo(kp)
            return probesetup.plan(kp, kp.server.probes, body, known)
        result, edits = await asyncio.to_thread(look)
        if action.startswith("preview"):
            return self.reply(result)
        if result["problems"]:
            raise UserError("probe_problems", 409)
        if result["revision"] != body.get("revision"):
            raise UserError("board_changed", 409)
        if not edits:
            raise UserError("probe_same", 409)
        job = Job("probe_config", result["title"])
        # The way back must work with a dead sensor or another missing board, too.
        job.recovery = action == "undo"
        affected = boardedit.targets(kp, edits)

        async def apply(backup, local, shared, undo, targets):
            now, _ = await asyncio.to_thread(look)
            if now["problems"] or now["revision"] != result["revision"] or boardedit.targets(kp, edits) != affected:
                raise UserError("board_changed", 409)
            if job.cancelled:
                raise JobFailed("Cancelled.")
            boardedit.apply(kp, job, backup, edits)
        await kp.jobs.start(job, affected, lambda: kp.jobs._change(job, affected, apply))
        self.reply(job.public())


class Cancel(Base):
    def post(self):
        self.kp.jobs.cancel(self.kp.jobs.get(self.body.get("id")))
        self.reply({"ok": True})


class Seen(Base):
    """An interrupted change was noticed: do not tell again after the next start."""

    def post(self):
        job = self.kp.jobs.get(self.body.get("id"))
        if job.interrupted:
            Jobs.forget(self.kp.server, job.id)
        self.reply({"ok": True})


class Update(Base):
    async def get(self):
        """What to know before: ?name=, or everything that waits."""
        name = self.get_query_argument("name", None)
        self.reply(await updating.preview(self.kp, name and [name]))

    async def post(self):
        """{"name": a part of Moonraker's list, or missing for all, "back", "keep", "lost"}"""
        name = self.body.get("name")
        if name is not None and not isinstance(name, str):
            raise UserError("bad_request")
        lost = updating.pending(self.kp)
        if lost and self.body.get("lost") != lost:
            return self.reply({"lost": lost})
        job = await updating.start(self.kp, name and [name], self.body.get("back") is True,
                                   self.body.get("keep") is True)
        self.reply(job.public())


class Ask(Base):
    """Selected Moonraker calls."""

    async def post(self):
        body = self.body
        method, params = body.get("method"), body.get("params") or {}
        if not isinstance(params, dict) or not isinstance(method, str):
            raise UserError("bad_request")
        if method in ONLY_IDLE:
            if method.startswith("machine.services."):
                names = {"klipper": self.kp.klipper_service,
                         "moonraker": self.kp.moonraker_service}
                service = params.get("service")
                if not isinstance(service, str):
                    raise UserError("bad_request")
                params["service"] = names.get(service, service)
                for other in self.kp.server.printers.values():
                    if other != self.kp and params["service"] in (
                            other.klipper_service, other.moonraker_service):
                        await other.need_idle()
            if method.startswith("machine.update.") or method in (
                    "machine.reboot", "machine.shutdown"):
                for other in self.kp.server.printers.values():
                    if other != self.kp:
                        await other.need_idle()
            await self.kp.need_idle()
        elif method not in ANYTIME and method not in SLOW:
            raise UserError("bad_request", 403)
        slow = method in SLOW or str(method).startswith("machine.update.")
        self.reply({"result": await self.kp.moonraker.call(
            method, params, 1800 if slow else 30)})


class Query(Base):
    async def get(self):
        names = self.get_arguments("o")[:20]
        # A hung Klipper must not hold the page. It asks again when Klipper is ready.
        self.reply(await self.kp.moonraker.query(*names, timeout=5))


ANSWERS = re.compile(r"(TESTZ|ACCEPT|ABORT|GET_POSITION)\b", re.I)


class Gcode(Base):
    """Calibrations and saving; none of it may run into a print."""

    async def post(self):
        script = str(self.body.get("script", "")).strip()
        if not script:
            raise UserError("bad_request")
        if script.upper() == "M112":        # must not wait in the queue
            await self.kp.moonraker.call("printer.emergency_stop")
            return self.reply({"ok": True})
        # Reading registers is all that is left to do during a print.
        if not re.fullmatch(r"DUMP_TMC( \w+=[\w.]+)*", script):
            await self.kp.need_idle()
            # Between the nozzle and the bed is a sheet of paper: only answers to that question.
            if not ANSWERS.match(script) and (await self.kp.moonraker.query("manual_probe")).get(
                    "manual_probe", {}).get("is_active"):
                raise UserError("manual_probe", 409)
        asyncio.ensure_future(self._run(script))
        self.reply({"ok": True})

    async def _run(self, script):
        error = None
        try:
            await self.kp.moonraker.gcode(script)
        except MoonrakerError as exc:
            error = str(exc)
        self.kp.broadcast("gcode_done", {"script": script, "error": error})


class Stop(Base):
    """Emergency stop: allowed at any time."""

    async def post(self):
        await self.kp.moonraker.call("printer.emergency_stop")
        self.reply({"ok": True})


class RestartKlipper(Base):
    async def post(self):
        await self.kp.need_idle()
        await self.kp.moonraker.call("printer.firmware_restart")
        self.reply({"ok": True})


class Spools(Base):
    async def get(self):
        call = self.kp.moonraker.call
        status = await call("server.spoolman.status")
        reply = await call("server.spoolman.proxy", {
            "request_method": "GET", "path": "/v1/spool",
            "use_v2_response": True})
        self.reply({"status": status, "spools": reply.get("response") or [],
                    "error": reply.get("error")})

    async def post(self):
        spool = self.body.get("spool_id")
        await self.kp.moonraker.call(
            "server.spoolman.post_spool_id",
            {"spool_id": int(spool)} if spool is not None else {})
        self.reply({"ok": True})


class MeasureList(Base):
    def get(self):
        kp = self.kp.measurements
        self.reply({"items": kp.list(), "loose": kp.loose(),
                    "running": kp.running,
                    "sensor_off": self.kp.configs.sensor_off(),
                    "shaper_file": self.kp.configs.shaper_file()})

    async def post(self):
        kp, body = self.kp, self.body
        action = body.get("action")
        if action == "run":
            if body.get("kind") not in RUNS:
                raise UserError("bad_request")
            await kp.need_idle()
            if "resonance_tester" not in kp.moonraker.objects_configured:
                raise UserError("no_accelerometer", 409)
            asyncio.ensure_future(kp.measurements.run(body["kind"]))
            self.reply({"ok": True})
        elif action == "adopt":
            self.reply({"id": kp.measurements.adopt(str(body.get("name")))})
        elif action == "label":
            kp.measurements.update(str(body.get("id")), body.get("label", ""))
            self.reply({"ok": True})
        elif action == "delete":
            kp.measurements.delete(str(body.get("id")))
            self.reply({"ok": True})
        else:
            raise UserError("bad_request")


class SaveMesh(Base):
    async def post(self):
        self.reply({"id": await self.kp.measurements.save_mesh(
            self.body.get("label", ""))})


class MeasureFile(Base):
    def get(self, mid, name):
        path = self.kp.measurements.file(mid, name)
        self.set_header("Content-Type", "text/plain; charset=utf-8")
        self.finish(path.read_bytes())


class Tune(Base):
    """A measured number goes into the configuration."""

    async def get(self):
        names = self.get_argument("options", "").split(",")
        self.reply(await asyncio.to_thread(tuned.where, self.kp, self.get_argument("section", ""), names))

    async def post(self):
        kp, body = self.kp, self.body
        plan = lambda: asyncio.to_thread(tuned.plan, kp, body.get("section"), body.get("values"),
                                         kp.server.panels.options)
        edits, lines, mark = await plan()
        lost = await self._lost(body.get("section"), body.get("values") or {}) if body.get("restart") else []
        if body.get("action") != "apply" or not edits:
            return self.reply({"lines": lines, "mark": mark, "lost": lost})
        if body.get("restart"):
            return self.reply({"lines": lines, "job": (await self._job(plan, edits, mark, lost)).public()})
        for printer in boardedit.targets(kp, edits):
            await printer.need_idle()
        # What was shown is what is written.
        edits, lines, mark = await plan()
        if mark != body.get("mark"):
            raise UserError("board_changed", 409)
        safety = kp.configs.backup("before-tune", title=str(body["section"]))
        kp.configs.keep_includes(safety, edits)
        for path, (old, new) in edits.items():
            if probesetup.text_of(path) != old:
                raise UserError("board_changed", 409)
        for path, (_, new) in edits.items():
            write_text(path, new, errors="surrogateescape")
        self.reply({"lines": lines, "backup": safety})

    async def _lost(self, section, values):
        """Sections with results that wait for SAVE_CONFIG: a restart forgets them."""
        try:
            waiting = (await self.kp.moonraker.query("configfile"))["configfile"]["save_config_pending_items"]
        except (MoonrakerError, KeyError):
            return []
        return sorted(name for name, items in waiting.items()
                      if name != str(section).lower() or not {k.lower() for k in items} <= set(values))

    async def _job(self, plan, edits, mark, lost):
        """Write, restart, and take it back if Klipper does not start with it."""
        kp, body = self.kp, self.body
        if mark != body.get("mark") or lost != body.get("lost"):
            raise UserError("board_changed", 409)
        job, affected = Job("settings", "[%s]" % body["section"]), boardedit.targets(kp, edits)

        async def apply(backup, local, shared, undo, targets):
            now = await plan()
            if now[2] != mark or await self._lost(body["section"], body["values"]) != lost:
                raise UserError("board_changed", 409)
            boardedit.apply(kp, job, backup, now[0])
        return await kp.jobs.start(job, affected, lambda: kp.jobs._change(job, affected, apply))


class PanelFiles(Base):
    """Pictures an add-on has made: the list, or one of them with `name`."""

    async def get(self, addon, index):
        panels, folder = self.kp.server.panels, self.kp.configs.dir
        name = self.get_argument("name", None)
        if name is None:
            return self.reply({"items": await asyncio.to_thread(panels.files, folder, addon, int(index))})
        data, kind = await asyncio.to_thread(panels.file, folder, addon, int(index), name)
        self.set_header("Content-Type", kind)
        self.finish(data)


class Run(Base):
    """Heating, tuning and feeding that the service watches."""

    async def post(self):
        if self.body.get("action") == "stop":
            self.kp.runs.stop()
        else:
            await self.kp.runs.start(self.body)
        self.reply({"ok": True})


class Sections(Base):
    async def get(self):
        self.reply({"items": await asyncio.to_thread(self.kp.configs.places)})


class Backups(Base):
    def get(self):
        self.reply({"items": self.kp.configs.list_backups()})

    async def post(self):
        kp, body = self.kp, self.body
        if body.get("action") == "create":
            return self.reply({"name": kp.configs.backup("manual")})
        if body.get("action") == "delete":
            names = body.get("names")
            if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
                raise UserError("bad_request")
            return self.reply({"deleted": kp.configs.delete_backups(set(names))})
        if body.get("action") == "compare":
            return self.reply({"files": await asyncio.to_thread(kp.configs.differences, str(body.get("name")))})
        if body.get("action") != "restore":
            raise UserError("bad_request")
        name, only = str(body.get("name")), body.get("file")
        if only is not None and (not isinstance(only, str) or not only):
            raise UserError("bad_request")
        asked = set()
        while True:                 # while one was asked, a file of another may have changed
            plan = kp.configs.restore_plan(name, only)
            more = set(boardedit.targets(kp, {i["path"]: (i["old"], i["new"]) for i in plan})) - asked
            if not more:
                break
            for printer in more:
                await printer.need_idle()
            asked |= more
        safety = kp.configs.backup("before-restore", keep=name)
        kp.configs.keep_includes(safety, [i["path"] for i in plan if i["old"] is not None])
        changed = kp.configs.carry_out(plan)
        left = kp.configs.unrestored(name) if only is None else []
        for job in kp.jobs.items:
            if job.interrupted and job.backup == name and only is None and not left:
                Jobs.forget(kp.server, job.id)
        self.reply({"changed": changed, "safety": safety, "left": left})


# ---- websockets -----------------------------------------------------------
class Socket(tornado.websocket.WebSocketHandler, Base):
    session = None

    def check_origin(self, origin):
        host = forwarded(self.request, "Host", self.request.host)
        try:
            return urlsplit(origin).netloc.lower() == host.lower()
        except ValueError:
            return False

    def open(self):
        self.session = session_of(self)
        self.application.kp.sockets.add(self)

    def on_ws_connection_close(self, *args):
        self.application.kp.sockets.discard(self)
        super().on_ws_connection_close(*args)

    def push(self, message, binary=False):
        try:
            asyncio.ensure_future(self._send(message, binary))
        except RuntimeError:
            pass

    async def _send(self, message, binary):
        try:
            await self.write_message(message, binary)
        except tornado.websocket.WebSocketClosedError:
            pass


class Events(Socket):
    def open(self):
        super().open()
        self.kp.pages.add(self)

    def on_close(self):
        self.kp.pages.discard(self)

    def on_message(self, message):
        pass


class Live(Socket):
    """Raw samples of a load cell, or of an accelerometer together with the executed moves."""
    bridge = None
    waiting = 0

    def open(self):
        super().open()
        self.set_nodelay(True)
        section = self.get_argument("sensor", "")
        if (section.split(" ")[0] not in (*SENSORS, *LOAD_CELLS)
                or section.lower() not in self.kp.moonraker.objects_configured):
            self.close(4004, "no such sensor")
        elif len(self.kp.live) >= 2:        # each viewer costs Klipper time
            self.close(4009, "too many viewers")
        else:
            self.kp.live.add(self)
            asyncio.ensure_future(self._follow(section))

    async def _follow(self, section):
        try:
            self.bridge = await open_bridge(self.kp.moonraker)
            if self not in self.kp.live:    # closed meanwhile
                return
            if section.split(" ")[0] in LOAD_CELLS:
                await self.bridge.write_message(force_request(1, section))
            else:
                await self.bridge.write_message(moves_request(1, "toolhead"))
                await self.bridge.write_message(sensor_request(2, section))
            while True:
                raw = await self.bridge.read_message()
                if raw is None:
                    break
                # A slow browser misses samples; nothing may pile up in the
                # printer's computer.
                if self.waiting < 20:
                    self.waiting += 1
                    asyncio.ensure_future(self._pass_on(raw))
        except Exception as exc:
            log.info("Live view: %s", exc)
        finally:
            self.on_close()
            self.close(1011, "stream ended")

    async def _pass_on(self, raw):
        await self._send(raw, False)
        self.waiting -= 1

    def on_close(self):
        self.kp.live.discard(self)
        if self.bridge is not None:         # this also stops the sensor
            self.bridge.close()

    def on_message(self, message):
        pass


class JobSocket(Socket):
    """Output of an installation; keys typed go to its installer."""
    job = None

    def open(self, job_id):
        super().open()
        self.set_nodelay(True)
        try:
            self.job = self.kp.jobs.get(job_id)
        except UserError:
            self.close(4004, "no such job")
            return
        self.push(bytes(self.job.stream.buffer), True)
        self.job.stream.watchers.add(self._out)

    def _out(self, data):
        self.push(bytes(data), True)

    def on_message(self, message):
        handle_terminal_input(self.job, self.job.pty if self.job else None,
                              message)

    def on_close(self):
        if self.job:
            self.job.stream.watchers.discard(self._out)


class Terminal(Socket):
    """A login shell that lives as long as the page is open."""
    pty = None

    def open(self):
        super().open()
        if self.kp.args.no_terminal:
            self.close(4003, "terminal disabled")
            return
        self.set_nodelay(True)
        stream = Stream()
        stream.watchers.add(lambda data: self.push(bytes(data), True))
        env = dict(os.environ, TERM="xterm-256color")
        env.pop("PYTHONPATH", None)
        shell = os.environ.get("SHELL") or "/bin/bash"
        self.pty = Pty([shell, "-l"], stream, cwd=str(expand("~")), env=env)
        # Not awaited here: Tornado delivers no keys before open() returns.
        self.pty.exited.add_done_callback(
            lambda _: self.close(1000, "shell ended"))

    def on_message(self, message):
        handle_terminal_input(None, self.pty, message)

    def on_close(self):
        if self.pty:
            self.pty.kill()


def handle_terminal_input(job, pty, message):
    """Binary frames are keys, text frames are {"rows":..,"cols":..}."""
    if isinstance(message, bytes):
        if pty:
            pty.write(message, private=job is not None)
        return
    try:
        size = json.loads(message)
        rows, cols = int(size["rows"]), int(size["cols"])
    except (ValueError, KeyError, TypeError):
        return
    if job:
        job.size = (rows, cols)
    if pty:
        pty.resize(rows, cols)


def make_app(kp):
    routes = [
        (r"/klippantry/config.json", PublicConfig),
        (r"/klippantry/api/session", Session),
        (r"/klippantry/api/printers", Printers),
        (r"/klippantry/api/pty/job/([\w-]+)", JobSocket),
        (r"/klippantry/api/pty/terminal", Terminal),
        (r"/klippantry/page/([\w-]+)/(.*)", PageFile, {"catalog": kp.catalog}),
    ]
    for path, handler in [
        ("boards", BoardList), ("boards/files", BoardFiles), ("boards/file", BoardDownload),
        ("boards/(firmware|config|remove|preview|switch|ignore|identify|search|look|outdated)", BoardAction),
        ("probe", ProbeSetup), ("state", State), ("settings", Settings), ("installed", Installed), ("newer", NewerOf),
        ("plan", Plan), ("install", Install), ("remove", Remove),
        ("cancel", Cancel), ("seen", Seen), ("ask", Ask), ("update", Update), ("query", Query), ("gcode", Gcode),
        ("stop", Stop), ("restart", RestartKlipper), ("spools", Spools),
        ("measurements", MeasureList), ("measurements/([^/]+)/([^/]+)", MeasureFile),
        ("mesh", SaveMesh), ("backups", Backups), ("sections", Sections), ("tune", Tune), ("run", Run),
        (r"panels/([\w-]+)/(\d+)", PanelFiles),
        ("health", Health), ("health/report", HealthReport), ("ws", Events),
        ("live", Live), ("usage", UsageOf), ("contents", Contents),
    ]:
        routes.append((r"/klippantry/api/p/([^/]+)/" + path, handler,
                       {"scoped": True}))
    app = tornado.web.Application(
        routes, cookie_secret=kp.auth.data["cookie_secret"],
        websocket_ping_interval=20, compress_response=True)
    app.kp = kp
    return app

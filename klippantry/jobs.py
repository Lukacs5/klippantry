"""Installing and removing add-ons, one job at a time, with rollback."""
import asyncio
import copy
import inspect
import itertools
import logging
import os
import pwd
import re
import shlex
import shutil
import tempfile
import time
from pathlib import Path

from .catalog import (dependents, has_blanks, make_plan, repo_name,
                      wanted_name)
from .configs import sections
from .moonraker import MoonrakerError
from .newer import checkout, git, update_entry
from .pages import menu
from .ptys import Pty, Stream, foreground_read, question
from .util import UserError, expand, read_json, write_json, write_text

log = logging.getLogger("klippantry.jobs")
GIT_URL = re.compile(r"^https://(github\.com|gitlab\.com|codeberg\.org)/"
                     r"[\w.-]+/[\w.-]+?(\.git)?/?$")
KLIPPER_WAIT = 105         # Klipper looks for a missing board for 90 s, then says which one
SETTLE = 3
POLL = 1
QUESTION_DELAY = 3
KEEP_LOGS = 50
ROOT = Path(__file__).resolve().parent.parent
# Klipper's own words when a board has firmware it cannot talk to.
FIRMWARE = re.compile(r"MCU Protocol error|older version of the\s+firmware", re.I)
_ids = itertools.count(1)


class JobFailed(Exception):
    pass


def unfinished(server):
    """Changes that did not reach their end, from the disk."""
    records = read_json(server.unfinished, [])
    texts = ("id", "printer", "kind", "title", "backup")
    return [r for r in (records if isinstance(records, list) else [])
            if isinstance(r, dict) and all(isinstance(r.get(k), str) for k in texts)
            and isinstance(r.get("date"), (int, float)) and isinstance(r.get("others"), list)
            and all(isinstance(o, list) and len(o) == 2 for o in r["others"])]


def put_back(path, real, text):
    if path.resolve() != real:
        return                      # a link somebody has turned elsewhere since
    if not path.exists() or path.read_bytes().decode("utf-8", "surrogateescape") != text:
        write_text(path, text, errors="surrogateescape")


def condition(state, message):
    """To tell an old problem from a new one."""
    return state if state == "disconnected" else (state, message.strip())


class Job:
    def __init__(self, kind, title):
        self.id = "%d-%d" % (int(time.time()), next(_ids))
        self.kind, self.title = kind, title
        self.state = "running"      # running | done | failed | rolled_back
        self.started, self.ended = time.time(), None
        self.stream = Stream()
        self.pty = None
        self.question = None
        self.recovery = False
        self.backup = None
        self.step = ""
        self.message = None
        self.result = None
        self.cancelled = False
        self.size = (24, 100)
        self.touched = []
        self.script_ran = False
        self.before = {}            # printers that were not ready anyway
        self.outcome = "failed"     # what a failure ends as
        self.interrupted = False    # we were stopped in the middle of it
        self.undone = False         # every file is back as it was
        self.connects = None        # the controller that gets a new address
        self.check = None           # asked after the restarts; raises if it did not work
        self.part = None            # of an update: the one it is at
        self.keep = False           # stay with an update that only needs new firmware
        self.back = False           # an "update" to the version before
        self.after, self.help = [], []      # from the project's runbook
        self.advice = []            # what the owner should do now; the page has the words

    @property
    def nothing_written(self):
        """These set `backup` right before their first write; until then there is nothing to undo."""
        return not self.backup and (self.recovery or self.kind in ("probe_config", "settings"))

    def advise(self, what):
        if what not in self.advice:
            self.advice.append(what)

    def say(self, text, color="36"):
        self.stream.feed(("\x1b[%sm%s\x1b[0m\r\n"
                          % (color, text.replace("\n", "\r\n"))).encode())

    def public(self):
        return {k: getattr(self, k) for k in
                ("id", "kind", "title", "state", "started", "ended", "step",
                 "message", "result", "question", "backup", "interrupted", "part", "advice", "back", "after", "help")}


class Queue:
    def __init__(self):
        self.items = []

    @property
    def running(self):
        return next((j for j in self.items if j.state == "running"), None)

    def get(self, job_id):
        for job in self.items:
            if job.id == job_id:
                return job
        raise UserError("no_such_job", 404)


class Jobs:
    def __init__(self, printer):
        self.app = printer
        self.queue = printer.server.jobs

    @property
    def running(self):
        return self.queue.running

    @property
    def items(self):
        return [j for j in self.queue.items if j.printer == self.app.id]

    def get(self, job_id):
        job = self.queue.get(job_id)
        if job.printer != self.app.id:
            raise UserError("no_such_job", 404)
        return job

    async def _start(self, job, changes, restart, action):
        app = self.app
        targets = {app: set(restart)}
        for root, path in changes:
            for printer in app.server.printers.values():
                if printer.host.roots[root] == path:
                    targets.setdefault(printer, set()).add("klipper")
                    if root == "moonraker":
                        targets[printer].add("moonraker")
        return await self.start(job, targets, lambda: self._change(job, targets, action))

    async def start(self, job, targets, run):
        if self.running:
            raise UserError("job_running", 409)
        previous = self.queue.items
        for printer in targets:
            await printer.need_idle()
        # A concurrent request may have finished while we were asking.
        if self.running or previous is not self.queue.items:
            raise UserError("job_running", 409)
        job.printer = self.app.id
        self.queue.items = (previous + [job])[-20:]
        asyncio.ensure_future(self._run(job, run()))
        return job

    async def _run(self, job, coro):
        self._changed(job)
        try:
            await coro
            job.state = "done"
            job.say("\r\nDone.", "32")
        except JobFailed as exc:
            job.message = str(exc)
            job.state = job.outcome
            job.say("\r\n%s" % exc, "31")
        except Exception as exc:
            log.exception("job %s", job.title)
            job.state, job.message = "failed", str(exc)
            job.say("\r\nInternal error: %s" % exc, "31")
        job.ended = time.time()
        job.question = None
        job.pty = None
        self._keep_log(job)
        self._changed(job)

    def _keep_log(self, job):
        """The output outlives a restart, for bug reports."""
        folder = self.app.data / "logs"
        try:
            folder.mkdir(exist_ok=True)
            (folder / (job.id + ".log")).write_bytes(bytes(job.stream.buffer))
            for old in sorted(folder.glob("*.log"),
                              key=lambda p: p.stat().st_mtime)[:-KEEP_LOGS]:
                old.unlink()
        except OSError as exc:
            log.warning("job log: %s", exc)

    def _changed(self, job):
        self.app.broadcast("job", job.public())

    def _step(self, job, text):
        job.step = text
        job.say("\r\n== %s" % text)
        self._changed(job)

    def cancel(self, job):
        job.cancelled = True
        self._question(job, None)
        if job.pty:
            job.pty.kill()

    # ---- building blocks --------------------------------------------------
    def _question(self, job, text):
        if job.question != text:
            job.question = text
            self._changed(job)

    async def _wait(self, job):
        pty = job.pty
        last = time.monotonic()

        def output(data):
            nonlocal last
            last = time.monotonic()
            self._question(job, None)

        job.stream.watchers.add(output)
        try:
            while not pty.exited.done():
                await asyncio.wait([pty.exited], timeout=POLL)
                if (not job.cancelled and not pty.exited.done() and pty.fd is not None
                        and time.monotonic() - last >= QUESTION_DELAY):
                    self._question(job, question(job.stream.buffer, lambda: foreground_read(pty.fd)))
            return pty.exited.result()
        finally:
            job.stream.watchers.discard(output)
            self._question(job, None)
            job.pty = None

    async def _exec(self, job, argv, cwd=None):
        if job.cancelled:
            raise JobFailed("Cancelled.")
        job.say("$ " + " ".join(argv), "2")
        host = self.app.host
        env = dict(os.environ, TERM="xterm-256color",
                   KLIPPER_PATH=str(host.klipper), KLIPPER_DIR=str(host.klipper),
                   MOONRAKER_PATH=str(host.moonraker), MOONRAKER_DIR=str(host.moonraker),
                   PRINTER_DATA=str(host.config_dir.parent),
                   PRINTER_DATA_PATH=str(host.config_dir.parent),
                   CONFIG_DIR=str(host.config_dir),
                   KLIPPER_CONFIG_DIR=str(host.config_dir),
                   KLIPPER_CONFIG_PATH=str(host.config_dir),
                   KLIPPER_CONFIG=str(host.config_dir / "printer.cfg"),
                   MOONRAKER_CONFIG=str(host.config_dir / "moonraker.conf"),
                   MOONRAKER_URL=self.app.url,
                   KLIPPER_SERVICE=self.app.klipper_service,
                   MOONRAKER_SERVICE=self.app.moonraker_service)
        # Klippantry's own virtualenv must not leak into other installers.
        venv = env.pop("VIRTUAL_ENV", None)
        if venv:
            env["PATH"] = os.pathsep.join(
                p for p in env["PATH"].split(os.pathsep)
                if not p.startswith(venv))
        env.pop("PYTHONPATH", None)
        # Installers expect what a login over SSH would give them.
        home, name = os.path.expanduser("~"), pwd.getpwuid(os.getuid()).pw_name
        env.update(HOME=home, USER=name, LOGNAME=name, PATH=os.pathsep.join(
            [home + "/.local/bin", home + "/bin", env["PATH"]]))
        job.pty = Pty(argv, job.stream, cwd=cwd, env=env, size=job.size)
        code = await self._wait(job)
        if job.cancelled:
            raise JobFailed("Cancelled.")
        return code

    async def _read(self, job, argv, cwd=None):
        """Run it and return what it said."""
        said = bytearray()
        job.stream.watchers.add(said.extend)
        try:
            if await self._exec(job, argv, cwd=cwd):
                raise JobFailed("%s failed." % Path(argv[0]).name)
        finally:
            job.stream.watchers.discard(said.extend)
        return said.decode(errors="replace")

    async def _clone(self, job, entry):
        install = entry["install"]
        folder = expand(install.get("clone_dir")
                        or "~/" + entry["repo"].rstrip("/").split("/")[-1])
        if not GIT_URL.match(entry["repo"]):
            raise JobFailed("Refusing repository address %s" % entry["repo"])
        if install.get("download"):
            await self._unpack(job, entry, folder)
            return folder, True
        if folder.exists():
            if repo_name(folder) != wanted_name(entry["repo"]):
                raise JobFailed("%s already exists but is not %s. Move it "
                                "away first." % (folder, entry["repo"]))
            job.say("%s is already there, using it." % folder)
            return folder, False
        url = entry["repo"].rstrip("/")
        code = await self._exec(job, ["git", "clone", "--", url, str(folder)])
        if code:
            raise JobFailed("Download failed (git exit code %d)." % code)
        return folder, True

    async def _unpack(self, job, entry, folder):
        """Projects whose repository lacks what their release zip has."""
        url = entry["install"]["download"]
        if not url.startswith(entry["repo"].rstrip("/") + "/releases/"):
            raise JobFailed("Refusing download address %s" % url)
        if folder.exists():
            raise JobFailed("%s already exists. Move it away first." % folder)
        with tempfile.TemporaryDirectory(dir=str(folder.parent),
                                         prefix=".klippantry-") as tmp:
            pack, files = Path(tmp) / "release.zip", Path(tmp) / "files"
            if (await self._exec(job, ["curl", "-fL", "-o", str(pack), url])
                    or await self._exec(job, ["python3", "-m", "zipfile", "-e",
                                              str(pack), str(files)])):
                raise JobFailed("Download failed.")
            shutil.move(str(files), str(folder))

    async def _script(self, job, folder, argv):
        root = ["sudo"] if argv[0] == "sudo" else []
        argv = argv[len(root):]
        script = folder / argv[0]
        if not self._inside(folder, script) or not script.is_file():
            raise JobFailed("%s is missing from the project." % argv[0])
        runner = "python3" if script.suffix == ".py" else "bash"
        return await self._exec(job, root + [runner, str(script)] + argv[1:],
                                cwd=str(folder))

    def _link(self, job, folder, links, undo):
        created = []
        for link in links:
            src, dst = folder / link["src"], self.app.host.link_target(link["dst"])
            if not self._inside(folder, src):
                raise JobFailed("Bad link source: %s" % link["src"])
            if not src.exists():
                raise JobFailed("%s is missing from the project; it may have "
                                "changed since the catalog was made." % src)
            if dst.is_symlink() and dst.resolve() == src.resolve():
                continue
            if os.path.lexists(dst):
                raise JobFailed("%s already exists and is not ours." % dst)
            os.symlink(src, dst)
            undo.append(lambda d=dst: d.unlink())
            created.append(str(dst))
            self._git_ignore(dst, undo)
            job.say("linked %s" % dst)
        return created

    @staticmethod
    def _inside(folder, path):
        folder, path = folder.resolve(), path.resolve()
        return folder == path or folder in path.parents

    @staticmethod
    def _git_ignore(path, undo):
        """Keep Klipper's own checkout clean, or updates call it "dirty"."""
        for parent in path.parents:
            exclude = parent / ".git" / "info" / "exclude"
            if exclude.is_file():
                line = "/%s" % path.relative_to(parent)
                text = exclude.read_text()
                if line not in text.splitlines():
                    write_text(exclude, text.rstrip("\n") + "\n" + line + "\n")
                    undo.append(lambda: write_text(exclude, text))
                return

    def _copy(self, job, folder, item, undo):
        """A settings file the user is meant to edit: never overwritten."""
        src, dst = folder / item["src"], self.app.host.link_target(item["dst"])
        if not self._inside(folder, src) or not src.is_file():
            raise JobFailed("%s is missing from the project." % src)
        if dst.exists():
            job.say("%s is already there, left alone." % dst, "33")
            return
        shutil.copyfile(src, dst)
        undo.append(lambda d=dst: d.unlink())
        job.say("copied %s" % dst)

    async def _is_idle(self):
        """A project's installer may have just restarted Moonraker itself."""
        end = time.time() + KLIPPER_WAIT
        while True:
            try:
                return await self.app.moonraker.is_idle()
            except MoonrakerError:
                if time.time() > end:
                    raise
            await asyncio.sleep(POLL)

    async def _restart_klipper(self):
        moonraker = self.app.moonraker
        service = (await moonraker.service_names() if self.app.server.single_cli
                   else self.app.klipper_service)
        old = await self._klipper_process()
        # Asked last: a print may have started while an installer was running.
        if not await self._is_idle():
            raise JobFailed("A print has started, so Klipper is not "
                            "restarted.")
        try:
            await moonraker.call("machine.services.restart",
                                 {"service": service}, timeout=60)
        except MoonrakerError:
            # Moonraker stops waiting after two seconds. On a slow computer
            # the restart is often still on its way, so look for ourselves.
            for _ in range(20):
                await asyncio.sleep(POLL)
                if await self._klipper_process() not in (None, old):
                    return
            raise

    async def _klipper_service(self, action):
        """Stop or start it, for work on a board it holds."""
        moonraker, problem = self.app.moonraker, None
        service = (await moonraker.service_names() if self.app.server.single_cli
                   else self.app.klipper_service)
        try:
            await moonraker.call("machine.services." + action, {"service": service}, timeout=60)
        except MoonrakerError as exc:
            problem = exc           # as above: perhaps it only takes longer
        if action == "start":
            return
        for _ in range(20):
            if await self._klipper_process() is None:
                return
            await asyncio.sleep(POLL)
        raise JobFailed(str(problem or "Klipper does not stop."))

    async def _klipper_process(self):
        try:
            info = await self.app.moonraker.call("printer.info", timeout=5)
            return info.get("process_id")
        except MoonrakerError:
            return None

    async def _restart_moonraker(self):
        """Returns None, or what is wrong afterwards."""
        moonraker = self.app.moonraker
        old = await moonraker.call("server.info")
        session = moonraker.session
        try:
            await moonraker.call("server.restart")
        except MoonrakerError:
            pass                    # the line may drop before the answer
        for _ in range(45):
            await asyncio.sleep(POLL)
            if moonraker.session != session and moonraker.connected:
                break
        else:
            return "Moonraker did not come back."
        return self._moonraker_problem(old, await moonraker.call("server.info"))

    @staticmethod
    def _moonraker_problem(old, new):
        failed = (set(new.get("failed_components") or [])
                  - set(old.get("failed_components") or []))
        # With a broken config Moonraker starts from its last good copy and
        # only mentions that in a warning.
        warnings = [w for w in new.get("warnings") or []
                    if w not in (old.get("warnings") or [])]
        if failed:
            return "Moonraker could not load: %s" % ", ".join(sorted(failed))
        if any("backup" in w.lower() and "config" in w.lower()
               for w in warnings):
            return "Moonraker rejects its configuration: %s" % warnings[0]
        for text in warnings:
            log.info("Moonraker warning after restart: %s", text)
        return None

    async def _klipper_state(self, wait):
        """Wait for Klipper to settle; returns (state, message)."""
        end = time.time() + wait
        state, message = "disconnected", "Klipper did not come back in time."
        while time.time() < end:
            try:
                info = await self.app.moonraker.call("printer.info", timeout=5)
                state, message = info["state"], info.get("state_message", "")
                if state in ("ready", "error", "shutdown"):
                    return state, message
            except MoonrakerError:
                pass
            await asyncio.sleep(1.5)
        return state, message

    async def _restart(self, job, printer, kind):
        self._step(job, "Restart %s for %s" % (kind, printer.name))
        if kind == "moonraker":
            if not await printer.jobs._is_idle():
                raise JobFailed("%s is printing." % printer.name)
            problem = await printer.jobs._restart_moonraker()
            if problem:
                raise JobFailed("%s: %s" % (printer.name, problem))
        else:
            await printer.jobs._restart_klipper()
            await self._settled(job, printer)

    async def _settled(self, job, printer):
        """After a restart: ready, or at least no worse than before."""
        await asyncio.sleep(SETTLE)
        state, message = await printer.jobs._klipper_state(KLIPPER_WAIT)
        if state == "error" and "shutdown" in message:
            # A controller kept its shutdown, e.g. after a pulled cable.
            # Only a firmware restart clears that.
            job.say("%s: %s" % (printer.name, message), "33")
            job.say("== FIRMWARE_RESTART")
            try:
                await printer.moonraker.call("printer.firmware_restart", timeout=60)
            except MoonrakerError as exc:
                job.say(str(exc), "33")
            await asyncio.sleep(SETTLE)
            state, message = await printer.jobs._klipper_state(KLIPPER_WAIT)
        job.say("%s: %s" % (printer.name, state))
        if state == "ready":
            return
        if FIRMWARE.search(message) and job.kind == "update" and job.outcome != "rolled_back":
            job.advise("flash")
            if job.keep:
                job.message = "%s: %s" % (printer.name, message)
                job.say(job.message, "33")
                return
        # Another board may still be missing, but the one we changed must answer.
        other = re.match(r"mcu '([^']+)'", message)
        if (job.recovery and printer in job.before and job.outcome != "rolled_back"
                and (not job.connects or state == "error" and other and other[1] != job.connects)):
            warning = "%s: %s" % (printer.name, message or state)
            job.message = "\n".join(filter(None, (job.message, warning)))
            job.say(warning, "33")
            return
        if (job.kind in ("board_config", "probe_config", "settings") and job.outcome != "rolled_back"
                or condition(state, message) != job.before.get(printer)):
            raise JobFailed("%s: %s" % (printer.name, message or state))
        job.message = "%s: %s" % (printer.name, message or state)
        job.say("It was in the same state before.", "33")

    async def _check_idle(self, targets):
        for printer in targets:
            if printer.measurements.running or not await printer.jobs._is_idle():
                raise JobFailed("%s is busy." % printer.name)

    async def _note_state(self, job):
        """What was wrong already is no reason to undo anything."""
        state, message = "disconnected", ""
        try:
            info = await self.app.moonraker.call("printer.info", timeout=5)
            state, message = info["state"], info.get("state_message", "")
        except MoonrakerError:
            pass                    # Klipper is not running at all
        if state != "ready":
            job.before[self.app] = condition(state, message)

    async def _change(self, job, targets, action):
        app, server = self.app, self.app.server
        for printer, kinds in targets.items():
            if "klipper" in kinds:
                await printer.jobs._note_state(job)
        await self._check_idle(targets)
        backup = app.configs.backup("before-" + job.kind, title=job.title)
        job.say("Config backup: %s" % backup)
        # A power cut may end us before the undo. Then the next start says so.
        self._record(job, app, backup)
        try:
            await self._apply(job, targets, action, backup)
        except Exception:
            # Being stopped is no Exception: the record stays, as after a failed undo.
            if job.undone or job.nothing_written:
                self.forget(server, job.id)
            raise
        self.forget(server, job.id)

    def _record(self, job, printer, backup, replaces=None, undoing=False):
        server = self.app.server
        records = [r for r in unfinished(server) if r["id"] != job.id]
        old = next((r for r in unfinished(server) if r["id"] == job.id), {})
        write_json(server.unfinished, records + [dict(
            id=job.id, printer=self.app.id, kind=job.kind, title=job.title, date=job.started,
            backup=old.get("backup", backup), others=old.get("others", []) + (
                [] if printer is self.app else [[printer.name, backup]]),
            **({"replaces": replaces, "undoing": undoing} if replaces else {}))])

    @staticmethod
    def forget(server, job_id):
        records = [r for r in unfinished(server) if r["id"] != job_id]
        if records:
            write_json(server.unfinished, records)
        else:
            server.unfinished.unlink(missing_ok=True)

    async def _apply(self, job, targets, action, backup):
        app, server = self.app, self.app.server
        undo = []
        for path in (app.configs.dir / "printer.cfg", app.configs.dir / "moonraker.conf",
                     app.configs.folder / "_base.conf"):
            if not os.path.lexists(path):
                undo.append(lambda p=path: p.unlink(missing_ok=True))
            elif path.name != "_base.conf" and path.is_file():
                # Our include line goes even when a backup leaves this file out for its size.
                text = path.read_bytes().decode("utf-8", "surrogateescape")
                undo.append(lambda p=path, real=path.resolve(), t=text: put_back(p, real, t))
        local = app.installed_state.copy()
        shared = copy.deepcopy(server.shared)
        try:
            await action(backup, local, shared, undo, targets)
            await self._check_idle(targets)
            for printer, kinds in targets.items():
                for kind in ("moonraker", "klipper"):
                    if kind in kinds:
                        job.touched.append((printer, kind))
                        await self._restart(job, printer, kind)
            if job.cancelled:
                raise JobFailed("Cancelled.")
            if job.check:
                await job.check()
                if job.cancelled:
                    raise JobFailed("Cancelled.")
            write_json(server.shared_path, shared)
            undo.append(lambda: write_json(server.shared_path, server.shared))
            write_json(app.state_path, local)
            server.shared.clear()
            server.shared.update(shared)
            app.installed_state.clear()
            app.installed_state.update(local)
        except Exception as exc:
            if job.nothing_written:
                # The preview went stale before we wrote anything.
                raise JobFailed(str(exc)) from exc
            self._step(job, "Something went wrong: undo the changes")
            job.outcome = "rolled_back"
            try:
                # The owner may have edited something in the meantime.
                job.say("The state before this undo is kept as %s"
                        % app.configs.backup("before-undo", keep=backup, title=job.title))
            except Exception as error:
                job.say("Could not keep the state before this undo: %s" % error, "33")
            for fn in reversed(undo):
                try:
                    result = fn()
                    if inspect.isawaitable(result):
                        await result
                except Exception as error:
                    job.outcome = "failed"
                    job.say("Could not undo one step: %s" % error, "31")
                    if job.kind == "update":
                        break           # the settings stay with the code they belong to
            try:
                for name in app.configs.restore(backup) if job.kind != "update" or job.outcome != "failed" else ():
                    job.say("restored %s" % name)
            except Exception as error:
                job.outcome = "failed"
                job.say("Could not restore backup: %s" % error, "31")
            job.undone = job.outcome == "rolled_back"
            if job.script_ran:
                job.say("Packages, services or new files of the project's "
                        "installer may remain.", "33")
                # A project may restart a service even when its script fails.
                job.touched = [(p, k) for p, kinds in targets.items()
                               for k in ("moonraker", "klipper") if k in kinds]
            for printer, kind in job.touched:
                try:
                    await self._restart(job, printer, kind)
                except (JobFailed, MoonrakerError) as error:
                    job.outcome = "failed"
                    job.say("Restart after the undo failed: %s" % error, "31")
            raise JobFailed(str(exc)) from exc

    @staticmethod
    def interrupted(server):
        """Tell about the change that was running when we were stopped."""
        for last in unfinished(server):     # kept until somebody has seen it
            if last["printer"] not in server.printers:
                continue
            job = Job(last["kind"], last["title"])
            job.id, job.started = last["id"], last["date"]
            job.printer, job.backup = last["printer"], last["backup"]
            if isinstance(last.get("replaces"), str) and Jobs._own_update(server, job, last["replaces"], last.get("undoing")):
                continue
            job.state, job.ended, job.interrupted = "failed", time.time(), True
            job.message = "\n".join([
                "This change was not finished: Klippantry was stopped by a restart or a power cut, or the undo "
                "failed. The configuration may be half changed. The state before it is kept as %s." % job.backup]
                + ["%s: %s" % tuple(other) for other in last["others"]])
            job.say(job.message, "31")
            server.jobs.items.append(job)

    @staticmethod
    def _own_update(server, job, old, undoing):
        """Our own update ends with our restart. That we run is the check. False: it needs a look."""
        now = git(ROOT, "rev-parse", "HEAD")
        if undoing and now != old:
            return False
        job.ended, job.part, job.advice = time.time(), "klippantry", ["reload"]
        if now and now != old:
            job.state = "done"
            # Only the installer may write the web server's and the service's settings.
            if git(ROOT, "diff", "--name-only", old, now, "--", "install.sh", "nginx", "klippantry/site.py") != "":
                job.advise("install")
            job.say("Done.", "32")
        else:
            job.state, job.message = "rolled_back", "klippantry: the update did not happen. The version before it is running."
            job.say(job.message, "33")
        server.jobs.items.append(job)
        Jobs.forget(server, job.id)
        return True

    def _changes(self, entry):
        """Checkouts gaining their first or losing their last user."""
        install = entry["install"]
        if install["method"] not in ("script", "link"):
            return set()
        roots = self.app.host.roots
        code = self.app.host.shared.get(entry["id"], {})
        users = [paths for pid, paths in code.get("users", {}).items()
                 if pid != self.app.id]
        kinds = {link["dst"].lstrip("~/").split("/")[0]
                 for link in install.get("links", [])}
        for touch in entry.get("touches") or []:
            if touch.startswith(("klipper-", "moonraker-")):
                kinds.add(touch.split("-")[0])
        kinds.intersection_update(roots)
        script = install["method"] == "script"
        if script and not kinds:
            kinds.update(roots)
        changed = {k for k in kinds if not any(u[k] == roots[k] for u in users)}
        # One installer may write both roots even if just one is new.
        if script and changed and self.app.id not in code.get("users", {}):
            changed = kinds
        return {(k, roots[k]) for k in changed}

    async def install(self, wanted, texts, skip_config):
        app = self.app
        plan = make_plan(app.catalog, app.host, app.configs, wanted)
        if plan["blockers"] or plan["choices"]:
            raise UserError("plan_blocked", 409)
        changes, restart = set(), set()
        for step in plan["steps"]:
            addon = step["id"]
            text = texts.get(addon, step["printer_cfg"])
            if step["already_configured"]:
                skip_config = skip_config | {addon}     # as the page says
            if addon not in skip_config and has_blanks(text):
                raise UserError("config_has_blanks", 409, name=step["name"])
            changes.update(self._changes(app.catalog[addon]))
            if text or step["restart"] in ("klipper", "both", "firmware"):
                restart.add("klipper")
            if (step["update_manager"] or step["moonraker_cfg"]
                    or step["restart"] in ("moonraker", "both")):
                restart.add("moonraker")
        job = Job("install", ", ".join(s["name"] for s in plan["steps"]))

        async def apply(backup, local, shared, undo, targets):
            before = app.configs.active("printer.cfg")
            for step in plan["steps"]:
                addon = step["id"]
                entry = app.catalog[addon]
                self._step(job, "Install %s" % entry["name"])
                if step["method"] in ("script", "link"):
                    code = shared.get(addon)
                    if code is None:
                        folder, fresh = await self._clone(job, entry)
                        if fresh:
                            undo.append(lambda f=folder: app.trash(f))
                        code = shared[addon] = dict(checkout=str(folder), users={},
                                                    folder=str(folder) if fresh else None,
                                                    links=[])
                    folder = expand(code["checkout"])
                    await self._check_idle(targets)
                    if step["method"] == "script" and (
                            not code["users"] or self._changes(entry)):
                        await self._project(job, folder, step["script"], code, undo)
                    else:
                        links = [link for link in step["links"]
                                 if link["dst"].lstrip("~/").startswith("printer_data/")
                                 or step["method"] == "link" and
                                 str(app.host.link_target(link["dst"])) not in code["links"]]
                        code["links"].extend(self._link(job, folder, links, undo))
                    code["users"][app.id] = app.host.roots
                    for item in step["copies"]:
                        self._copy(job, folder, item, undo)
                self._write_configs(job, entry, texts, skip_config)
                self._menu(entry, True, undo)
                local[addon] = {
                    "backup": backup, "installed": time.time(),
                    # They worked without the add-on, so they may stay.
                    "own": [s for s in sections(entry.get("printer_cfg"))
                            if s in before and app not in job.before]}

        return await self._start(job, changes, restart, apply)

    def _project_files(self):
        """Scripts can copy a module instead of linking it, or replace a link."""
        host = self.app.host
        files = {}
        for folder in (host.klipper / "klippy/extras", host.klipper / "klippy/plugins",
                       host.klipper / "src", host.moonraker / "moonraker/components",
                       host.config_dir):
            if not folder.is_dir():
                continue
            for path in folder.iterdir():
                if path.is_symlink():
                    files[path] = os.readlink(path)
                elif ((path.suffix in (".py", ".c", ".h", ".cfg", ".conf")
                       or path.name in ("Makefile", "Kconfig")) and path.is_file()):
                    if path.stat().st_size > 2_000_000:
                        files[path] = False
                    else:
                        files[path] = (path.read_bytes(), path.stat().st_mode & 0o777)
        return files

    @staticmethod
    def _restore_file(path, old):
        if path.is_symlink() or old is None or isinstance(old, str):
            path.unlink(missing_ok=True)
        if isinstance(old, str):
            os.symlink(old, path)
        elif old is not None:
            data, mode = old
            path.write_bytes(data)
            path.chmod(mode)

    async def _project(self, job, folder, command, code, undo):
        before = self._project_files()
        job.script_ran = True
        try:
            result = await self._script(job, folder, shlex.split(command))
        finally:
            after = self._project_files()
            for path in before.keys() | after.keys():
                if before.get(path) is False or before.get(path) == after.get(path):
                    continue
                undo.append(lambda p=path, old=before.get(path): self._restore_file(p, old))
                if path.is_symlink() and self._inside(folder, path):
                    code["links"].append(str(path))
        if result:
            raise JobFailed("The project's installer stopped with code %d." % result)

    def _write_configs(self, job, entry, texts, skip_config):
        configs, addon = self.app.configs, entry["id"]
        if addon not in skip_config:
            text = texts.get(addon, entry.get("printer_cfg") or "")
            # Looked up now, not in the plan: an installer may just have
            # added the same section, and Klipper would merge the two.
            active = configs.active("printer.cfg")
            twice = [s for s in sections(text) if s in active]
            if twice:
                job.say("Already in your config, left alone: %s"
                        % ", ".join("[%s]" % s for s in twice), "33")
            elif text.strip():
                job.say("wrote %s" % configs.put_klipper(addon, text))
        active = configs.active("moonraker.conf")
        text = "\n\n".join(
            part.strip() for part in (entry.get("moonraker_cfg"),
                                      entry.get("update_manager"))
            if part and not any(s in active for s in sections(part)))
        if text:
            job.say("wrote %s" % configs.put_moonraker(addon, text))

    def can_track(self, addon):
        """Its checkout if Moonraker could look for updates of it, and does not yet."""
        app = self.app
        entry = app.catalog[addon]
        names = sections(entry.get("update_manager"))
        folder = (entry.get("install") or {}).get("clone_dir")
        if len(names) != 1 or not folder or "type: git_repo" not in entry["update_manager"]:
            return None
        mine = checkout(expand(folder))
        return mine if mine and mine["branch"] and app.host._is_repo_of(expand(folder), entry["repo"]) \
            and names[0] not in app.configs.active("moonraker.conf") else None

    async def track(self, addon):
        app = self.app
        if addon not in app.catalog.items:
            raise UserError("no_such_addon", 404)
        mine = await asyncio.to_thread(self.can_track, addon)
        if not mine:
            raise UserError("cannot_track", 409)
        entry = app.catalog[addon]
        text = update_entry(entry["update_manager"], mine)
        job = Job("track", entry["name"])

        async def apply(backup, local, shared, undo, targets):
            self._step(job, "Add %s to Moonraker's updates" % entry["name"])
            job.say("wrote %s" % app.configs.put_moonraker(addon, text))

        job.check = lambda: self._listed(sections(text)[0])
        return await self._start(job, set(), {"moonraker"}, apply)

    async def _listed(self, section):
        """Moonraker leaves out an entry it does not like and starts all the same."""
        name = section.split(" ", 1)[1]
        for _ in range(20):
            try:
                status = await self.app.moonraker.call("machine.update.status", timeout=10)
                if name in status.get("version_info", {}):
                    return
                info = await self.app.moonraker.call("server.info", timeout=10)
                said = [w for w in info.get("warnings", []) if section in w or "extension " + name in w]
                if said:
                    raise JobFailed("Moonraker did not take the entry: %s" % re.sub(r"<[^>]*>", " ", said[0]))
            except MoonrakerError:
                pass                    # still starting
            await asyncio.sleep(POLL)
        raise JobFailed("Moonraker did not take the entry. Its log says why.")

    def _menu(self, entry, add, undo):
        app = self.app
        # These pages talk to the first printer, whosever menu they are opened from.
        if entry.get("page") and app is next(iter(app.server.printers.values())):
            back = menu(app.host.config_dir, entry["page"], add)
            if back:
                undo.append(back)

    def removal_plan(self, addon):
        app = self.app
        if addon not in app.catalog.items:
            raise UserError("no_such_addon", 404)
        entry = app.catalog[addon]
        installed = app.host.installed(app.catalog, app.configs)
        if addon not in installed:
            raise UserError("not_installed", 409)
        managed = str(app.configs.folder)
        active = app.configs.active("printer.cfg")
        own = [{"section": s, "file": f, "line": n}
               for s in sections(entry.get("printer_cfg"))
               if not s.startswith("include ")
               and s not in app.installed_state.get(addon, {}).get("own", [])
               for f, n in active.get(s, []) if not f.startswith(managed)]
        install = entry.get("install") or {}
        record = app.host.shared.get(addon, {})
        others = [roots for pid, roots in record.get("users", {}).items()
                  if pid != app.id]
        last = not others
        uninstall = install.get("uninstall") if last else None
        # The project's script changed several Klippers; only one uninstaller
        # run, for the last of them, would leave the others half changed.
        apart = self._used_script(entry) and any(
            roots["klipper"] != app.host.roots["klipper"] for roots in others)
        # A folder that merely has the right name must not get to run scripts.
        checkout = expand(install.get("clone_dir") or "/nowhere")
        known = bool(record) or addon in app.installed_state or (
            (checkout / ".git/config").is_file()
            and app.host._is_repo_of(checkout, entry["repo"]))
        return {"id": addon, "name": entry["name"], "found_by": installed[addon],
                "needed_by": dependents(app.catalog, installed, addon,
                                        app.host.core),
                "own_sections": own, "uninstaller": uninstall,
                "folder": last and record.get("folder") or (
                    install.get("clone_dir") if
                    installed[addon] == "folder" else None),
                "automatic": not apart and known and bool(
                    install.get("uninstall") or addon in app.installed_state
                    and (not last or not self._used_script(entry))),
                "caveats": entry.get("caveats")}

    @staticmethod
    def _used_script(entry):
        return (entry.get("install") or {}).get("method") == "script"

    async def remove(self, addon):
        app = self.app
        plan = self.removal_plan(addon)
        if plan["needed_by"] or plan["own_sections"]:
            raise UserError("removal_blocked", 409)
        if not plan["automatic"]:
            raise UserError("manual_removal", 409)
        entry = app.catalog[addon]
        changes = self._changes(entry)
        restart = {"klipper"}
        if (app.configs.managed_path(addon, ".conf").exists()
                or entry.get("restart") in ("moonraker", "both")):
            restart.add("moonraker")
        job = Job("remove", plan["name"])

        async def apply(backup, local, shared, undo, targets):
            self._step(job, "Remove %s" % entry["name"])
            code = shared.get(addon, {"users": {}, "links": []})
            code["users"].pop(app.id, None)
            if plan["uninstaller"]:
                folder = expand(code.get("checkout") or entry["install"]["clone_dir"])
                await self._project(job, folder, plan["uninstaller"], code, undo)
                await self._check_idle(targets)
            for name in list(code["links"]):
                dst = Path(name)
                parent = dst.parent.resolve()
                if (app.host.config_dir.resolve() not in (parent, *parent.parents)
                        and not any(Path(root) in (parent, *parent.parents)
                                    for _, root in changes)):
                    continue
                if dst.is_symlink() and self._inside(expand(code["checkout"]), dst):
                    target = os.readlink(dst)
                    dst.unlink()
                    undo.append(lambda d=dst, t=target: os.symlink(t, d))
                    job.say("removed %s" % dst)
                code["links"].remove(name)
            for path in app.configs.drop(addon):
                job.say("removed %s" % path)
            self._menu(entry, False, undo)
            local.pop(addon, None)
            if not code["users"]:
                shared.pop(addon, None)
                if plan["folder"]:
                    folder = expand(plan["folder"])
                    if folder.is_dir():
                        parked = app.trash(folder)
                        undo.append(lambda: shutil.move(str(parked), str(folder)))
                        job.say("moved %s to %s" % (folder, parked))
                    dead = {printer: printer.configs.dead_updaters(folder)
                            for printer in app.server.printers.values()}
                    for printer in dead:
                        if dead[printer]:
                            targets.setdefault(printer, set()).add("moonraker")
                    await self._check_idle(targets)
                    for printer in dead:
                        if dead[printer] and printer is not app:
                            self._record(job, printer, printer.configs.backup(
                                "before-" + job.kind, title=job.title))
                    for path, old, new in sum(dead.values(), []):
                        write_text(path, new, errors="surrogateescape")
                        undo.append(lambda p=path, t=old: write_text(
                            p, t, errors="surrogateescape"))
                        job.say("removed the update entry from %s" % path)

        return await self._start(job, changes, restart, apply)

"""Updates through Moonraker's update manager, one part after the other: keep the configuration,
update, look whether everything still runs, and otherwise go back to the version before."""
import asyncio
import re
import subprocess
import time
from pathlib import Path

from . import jobs as work
from .jobs import Job, JobFailed
from .migrations import Move, Version, advise, notes, todo
from .moonraker import MoonrakerError
from .newer import git
from .util import UserError, expand

ROOT = Path(__file__).resolve().parent.parent
LONG = 1800                 # one part, on a slow card and a slow line
RETURN = 90                 # until Moonraker answers again
WATCH = 12                  # a program that cannot start has ended at least once by then
METHODS = {n: "machine.update." + n for n in ("klipper", "moonraker", "system")}
# As Moonraker does it: the packages first. We come last, because that ends us.
ORDER = {"system": 0, "klipper": 2, "moonraker": 3}


def waiting(info):
    """Is there something newer? The page has the same rule."""
    if info.get("package_count") is not None:
        return info["package_count"] > 0
    remote = info.get("remote_version")
    return bool(info.get("commits_behind_count") or info.get("commits_behind")
                or remote and remote != "?" and remote != info.get("version"))


def inside(folder, path):
    return folder == path or folder in path.parents


def uses(host, folder):
    """Which programs of this printer load files from the folder."""
    if not folder:
        return set()
    kinds = {k for k, root in (("klipper", host.klipper), ("moonraker", host.moonraker))
             if root.resolve() == folder}
    if inside(host.config_dir.resolve(), folder):
        kinds.add("klipper")            # some keep their whole project among the settings
    for kind, place in (("klipper", host.klipper / "klippy/extras"), ("klipper", host.klipper / "klippy/plugins"),
                        ("klipper", host.config_dir), ("moonraker", host.moonraker / "moonraker/components")):
        if place.is_dir() and any(p.is_symlink() and inside(folder, p.resolve()) for p in place.iterdir()):
            kinds.add(kind)
    return kinds


def service(name):
    """(state, how often systemd had to start it again), or None if nobody knows."""
    try:
        out = subprocess.run(["systemctl", "show", "-p", "ActiveState", "-p", "NRestarts", "--", name],
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=10).stdout.decode()
    except (OSError, subprocess.TimeoutExpired):
        return None
    values = dict(line.split("=", 1) for line in out.splitlines() if "=" in line)
    return (values["ActiveState"], values.get("NRestarts")) if "ActiveState" in values else None


def edits(folder, goal=None):
    """Files that going back would overwrite: changed ones, and own ones where `goal` has a file."""
    changed = git(folder, "status", "--porcelain", "--untracked-files=no", timeout=30)
    if changed is None:
        raise JobFailed("Git cannot read %s." % folder)
    names = [line[2:].strip() for line in changed.splitlines()]
    if goal:
        own, theirs = (set((git(folder, *args, timeout=30) or "").splitlines()) for args in (
            ("ls-files", "--others"), ("ls-tree", "-r", "--name-only", goal)))
        names += sorted(own & theirs)
    return names


def same_version(host, board):
    host, board = (re.sub(r"-dirty.*$", "", v) for v in (host, board))
    return host.startswith(board) or board.startswith(host)


async def _call(job, moon, method, params):
    """Moonraker's own words go into the log. True: its line broke on the way."""
    def heard(kind, payload):
        if kind == "update_response" and isinstance(payload, dict) and payload.get("message"):
            job.say(str(payload["message"]), "0")
    session = moon.session
    moon.listeners.add(heard)
    try:
        await moon.call(method, params, timeout=LONG)
        return False
    except MoonrakerError as exc:
        if moon.connected and moon.session == session:
            raise JobFailed(str(exc)) from None
        return True
    finally:
        moon.listeners.discard(heard)


async def _returned(moon, session):
    """Moonraker restarts a moment after it has answered."""
    end = time.monotonic() + RETURN
    while time.monotonic() < end:
        if moon.connected and moon.session != session:
            return True
        await asyncio.sleep(work.POLL)
    return False


class Update:
    """One part."""

    def __init__(self, kp, job, name, back, keep):
        self.kp, self.job, self.name, self.back, self.keep = kp, job, name, back, keep
        self.moon, self.moves = kp.moonraker, []

    async def version(self):
        if self.git:
            return await asyncio.to_thread(git, self.folder, "rev-parse", "HEAD")
        return (await self.status()).get("version")

    async def status(self):
        return (await self.moon.call("machine.update.status"))["version_info"].get(self.name) or {}

    async def nobody_prints(self):
        for printer in self.kinds:
            # Without Moonraker nobody could start one. It may be away because of this very update.
            if printer.moonraker.connected and not await printer.jobs._is_idle():
                raise JobFailed("A print has started, so %s is left as it is now." % self.name)

    async def untouched(self, goal=None):
        """Going back is a hard reset, Moonraker's own too."""
        names = await asyncio.to_thread(edits, self.folder, goal) if self.git else []
        if names:
            raise JobFailed("%s has files changed by hand, so it is left alone: %s" % (self.folder, ", ".join(names[:5])))

    async def finished(self):
        """After a broken line: Moonraker may still be at it."""
        end = time.monotonic() + LONG
        while time.monotonic() < end:
            try:
                if not (await self.moon.call("machine.update.status")).get("busy"):
                    return
            except MoonrakerError:
                pass
            await asyncio.sleep(work.POLL)
        raise JobFailed("Moonraker did not finish the update in time.")

    async def look(self):
        """Everything we compare with afterwards."""
        kp, name = self.kp, self.name
        conf = (await self.moon.call("server.config")).get("config", {}).get("update_manager " + name) or {}
        path = {"klipper": kp.host.klipper, "moonraker": kp.host.moonraker}.get(name) or conf.get("path")
        self.folder = expand(str(path)).resolve() if path and name != "system" else None
        self.git = bool(self.folder and (self.folder / ".git").exists())
        self.old = await self.version()
        if self.git and not self.old:
            raise JobFailed("Git cannot read %s." % self.folder)
        self.managed = set(conf.get("managed_services") or []) | {name} & {"klipper", "moonraker"}
        self.ours = self.folder == ROOT
        self.moonraker = await self.moon.call("server.info")
        self.kinds, self.pids = {}, {}
        for printer in kp.server.printers.values():
            self.kinds[printer] = await asyncio.to_thread(uses, printer.host, self.folder)
            if name == "system" or printer is kp and "klipper" in self.managed:
                self.kinds[printer].add("klipper")
            self.pids[printer] = await printer.jobs._klipper_process()
            await printer.jobs._note_state(self.job)
        self.services = {}
        for unit in self.managed - {"klipper", "moonraker"}:
            state = None if self.ours else await asyncio.to_thread(service, unit)
            if state and state[0] == "active":
                self.services[unit] = state

    async def run(self, backup, local, shared, undo, targets):
        job, name = self.job, self.name
        jobs, self.backup = self.kp.jobs, backup
        await self.look()
        if self.back:
            await self.untouched()
        for printer, kinds in self.kinds.items():
            if kinds and printer is not self.kp:
                saved = printer.configs.backup("before-update", title=job.title)
                jobs._record(job, printer, saved)
                job.say("%s: %s" % (printer.name, saved))
        if job.cancelled:
            raise JobFailed("Cancelled.")
        if name != "system":
            undo.append(self.go_back)
        if self.ours:
            # Moonraker restarts us at the end. The next start then finds out how it went.
            jobs._record(job, self.kp, backup, replaces=self.old)
        jobs._step(job, "%s %s" % ("Go back with" if self.back else "Update", name))
        session = self.moon.session
        method = "machine.update.rollback" if self.back else METHODS.get(name, "machine.update.client")
        try:
            broke = await _call(job, self.moon, method, None if method == METHODS.get(name) else {"name": name})
        except JobFailed as exc:
            # Moonraker waits two seconds for a restart, too short for a slow computer. The new
            # version is in place then, and the check below tells whether it runs.
            if "systemctl restart" not in str(exc) or name == "system" or await self.version() == self.old:
                raise
            job.say(str(exc), "33")
            broke = False
        if broke:
            if not await _returned(self.moon, session):
                raise JobFailed("Moonraker did not come back.")
            await self.finished()
            if name == "system" and (await self.status()).get("package_count"):
                raise JobFailed("Moonraker was cut off, and packages still wait.")
        if name != "system" and await self.version() == self.old:
            if broke:
                raise JobFailed("Moonraker was cut off, and %s has not changed." % name)
            job.say("Nothing has changed.", "33")
            return
        if self.ours:
            await asyncio.sleep(WATCH)
            raise JobFailed("Klippantry was not restarted with its new version.")
        if "moonraker" in self.managed and not broke and not await _returned(self.moon, session):
            raise JobFailed("Moonraker did not come back.")
        jobs._step(job, "Check %s" % name)
        if self.moon.session != session:
            problem = jobs._moonraker_problem(self.moonraker, await self.moon.call("server.info"))
            if problem:
                raise JobFailed(problem)
        job.check = self.check
        moved = await self.migrate()
        for printer, kinds in self.kinds.items():
            if "moonraker" in kinds and (printer is not self.kp or self.moon.session == session):
                targets[printer].add("moonraker")
            if "klipper" not in kinds:
                continue
            # With its old settings it may have refused the new version already.
            if printer not in moved and (name == "system" or await self.restarted(printer)):
                job.touched.append((printer, "klipper"))
                await printer.jobs._settled(job, printer)
            else:
                targets[printer].add("klipper")

    async def migrate(self):
        """Bring the configuration to what the new version wants. Returns whose it was."""
        job, moved = self.job, set()
        book = await asyncio.to_thread(self.kp.server.books.of, self.name, self.folder) if self.git else {}
        if not book:
            return moved
        before, version = Version(self.folder, self.old), Version(self.folder, await self.version())
        job.after += [dict(s, part=self.name) for s in
                      await asyncio.to_thread(todo, book, "after", before, version, self.back)]
        for printer, kinds in self.kinds.items():
            if "klipper" not in kinds:
                continue
            move = await asyncio.to_thread(Move, printer, book, version, before)
            done, by_hand = move.told()
            if done or move.undone:
                self.moves.append(move)     # first, so that half of it goes back, too
                await asyncio.to_thread(move.write)
            if done:
                self.kp.jobs._step(job, "Adapt the configuration of %s" % printer.name)
                moved.add(printer)
            for line in done:
                job.say(line, "0")
            for line in by_hand:
                job.say("Please look at this yourself: " + line, "33")
            job.result = "\n\n".join(filter(None, [job.result, *done, *by_hand])) or None
        return moved

    async def restarted(self, printer):
        """Has Moonraker restarted this Klipper already? It may still be on its way."""
        for _ in range(30):
            now = await printer.jobs._klipper_process()
            if now is not None:
                return now != self.pids[printer]
            await asyncio.sleep(work.POLL)
        return self.pids[printer] is not None

    async def check(self):
        name = self.name
        info = (await self.moon.call("machine.update.status"))["version_info"].get(name)
        if info is None or info.get("corrupt"):
            raise JobFailed("Moonraker finds %s damaged after the update." % name)
        await self.watch()
        if name == "klipper":
            await self.compare_boards()

    async def watch(self):
        """Do the programs that belong to it keep running?"""
        start = {u: await asyncio.to_thread(service, u) for u in self.services}
        if start:
            await asyncio.sleep(WATCH)
        for unit, first in start.items():
            now = await asyncio.to_thread(service, unit)
            if now and (now[0] != "active" or first and now[1] != first[1]):
                raise JobFailed("%s does not keep running. Its log: journalctl -u %s" % (unit, unit))

    async def compare_boards(self):
        """Klipper works with somewhat older firmware. Say so, it is no error."""
        lines = []
        for printer, kinds in self.kinds.items():
            if "klipper" not in kinds:
                continue
            try:
                host = (await printer.moonraker.call("printer.info")).get("software_version") or ""
                boards = [o for o in (await printer.moonraker.call("printer.objects.list"))["objects"]
                          if o == "mcu" or o.startswith("mcu ")]
                status = await printer.moonraker.query(*boards) if boards else {}
            except MoonrakerError:
                continue
            for board in boards:
                has = (status.get(board) or {}).get("mcu_version") or ""
                if host and has and not same_version(host, has):
                    lines.append("%s: %s  (Klipper %s)" % (board, has, host))
        if lines:
            self.job.advise("old_firmware")
            self.job.result = "\n\n".join(filter(None, [self.job.result, "\n".join(lines)]))

    async def go_back(self):
        job, name = self.job, self.name
        try:
            if await self.version() == self.old:
                return
        except MoonrakerError:
            pass                        # not a git folder, and Moonraker is away
        await self.nobody_prints()
        await self.untouched(self.old if self.git else None)
        kp = self.kp
        if self.ours:
            kp.jobs._record(job, kp, self.backup, replaces=self.old, undoing=True)
        kp.jobs._step(job, "Put back the earlier version of %s" % name)
        session, fell, away = self.moon.session, False, not self.moon.connected
        # After a failed update Moonraker may not know yet where it was.
        if self.moon.connected and not self.back:
            try:
                broke = await _call(job, self.moon, "machine.update.rollback", {"name": name})
                if broke or "moonraker" in self.managed and await self.version() == self.old:
                    away = not await _returned(self.moon, session)
            except JobFailed as exc:
                job.say(str(exc), "33")
        if not self.git:
            if await self.version() != self.old:
                raise JobFailed("%s could not be put back. Use Go back in the update list." % name)
        elif await self.version() != self.old:
            # Moonraker may have refused for a reason that holds for us, too.
            await self.nobody_prints()
            await self.untouched(self.old)
            job.say("$ git reset --hard %s" % self.old, "2")
            await asyncio.to_thread(git, self.folder, "reset", "-q", "--hard", self.old, timeout=120)
            if await self.version() != self.old:
                raise JobFailed("%s could not be put back." % self.folder)
            fell = True
            # One that cannot start is started again and again by systemd.
            if not self.moon.connected:
                away = not await _returned(self.moon, session)
            try:
                await self.moon.call("machine.update.refresh", {"name": name}, timeout=120)
            except MoonrakerError as exc:
                job.say(str(exc), "33")
        job.touched = [(p, k) for p, kinds in self.kinds.items() for k in ("moonraker", "klipper") if k in kinds
                       and (k == "klipper" or fell or p is not kp or self.moon.session == session)]
        for move in self.moves:
            await asyncio.to_thread(move.back)
        if away:
            raise JobFailed("Moonraker is still away. Restart it: sudo systemctl restart moonraker")
        for unit in self.services if fell else ():
            try:
                await self.moon.call("machine.services.restart", {"service": unit}, timeout=60)
            except MoonrakerError as exc:
                job.say(str(exc), "33")
        await self.watch()


def pending(kp):
    """Printers with results that wait for SAVE_CONFIG. A restart of Klipper forgets them."""
    return [p.name for p in kp.server.printers.values()
            if p.moonraker.status.get("configfile", {}).get("save_config_pending")]


async def parts(kp, names=None):
    """({name: Moonraker's record}, the names in our order); None for everything that waits."""
    status = await kp.moonraker.call("machine.update.status")
    known = status.get("version_info") or {}
    if status.get("busy"):
        raise UserError("update_running", 409)
    if names is None:
        names = sorted((n for n, info in known.items() if waiting(info)),
                       key=lambda n: (4 if n.lower() == "klippantry" else ORDER.get(n, 1), n.lower()))
    if not names or any(n not in known for n in names):
        raise UserError("bad_request")
    return known, names


async def preview(kp, names=None):
    """What to know before an update: what it does to the configuration, and what the project says."""
    known, names = await parts(kp, names)
    await kp.locate()
    conf, result = (await kp.moonraker.call("server.config")).get("config", {}), []
    for name in names:
        path = {"klipper": kp.host.klipper, "moonraker": kp.host.moonraker}.get(name) \
            or (conf.get("update_manager " + name) or {}).get("path")
        result.append(await asyncio.to_thread(look_ahead, kp, name, path and expand(str(path)).resolve(), known[name]))
    return {"lost": pending(kp), "parts": [r for r in result if any(r[k] for k in r if k != "name")]}


def look_ahead(kp, name, folder, info):
    result = {"name": name, "before": [], "changes": [], "by_hand": [], "notes": []}
    book = kp.server.books.of(name, folder) if name != "system" else {}
    now, then = info.get("current_hash"), info.get("remote_hash")
    if not book or not now or not then or not folder:
        return result
    now, then = Version(folder, now), Version(folder, then)
    try:
        return read_ahead(kp, book, folder, now, then, result)
    except JobFailed as exc:
        return dict(result, unknown=str(exc))


def read_ahead(kp, book, folder, now, then, result):
    users = [p for p in kp.server.printers.values() if p is kp or uses(p.host, folder)]
    for printer in users:
        for kind, rows in Move(printer, book, then, now, back=False).public().items():
            result[kind] += rows
    result["before"] = todo(book, "before", now, then)
    result["notes"] = notes(book, now, then, users)
    return result


async def start(kp, names=None, back=False, keep=False):
    """`keep`: stay with it if only the boards need new firmware."""
    _, names = await parts(kp, names)
    await kp.locate()
    job, printers = Job("update", ", ".join(names)), list(kp.server.printers.values())
    job.keep, job.back = keep, back

    async def run():
        done = []
        for name in names:
            job.before, job.touched, job.check, job.undone, job.part = {}, [], None, False, name
            part, after = Update(kp, job, name, back, keep), list(job.after)
            try:
                if job.cancelled:
                    raise JobFailed("Cancelled.")
                await kp.jobs._change(job, {p: set() for p in printers}, part.run)
            except JobFailed as exc:
                job.after = after
                book = await asyncio.to_thread(kp.server.books.of, name, getattr(part, "folder", None))
                job.help = advise(book, str(exc))
                if name == "system":
                    job.outcome = "failed"      # packages do not come back
                left = names[names.index(name) + 1:]
                raise JobFailed("\n".join(filter(None, (
                    "%s: %s" % (name, exc), done and "Updated before it: " + ", ".join(done),
                    left and "Not started: " + ", ".join(left))))) from exc
            done.append(name)
    return await kp.jobs.start(job, dict.fromkeys(printers), run)

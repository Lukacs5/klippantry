"""Is there anything newer of an add-on that Moonraker does not watch?

Asks the project's server for the head of the branch in use, as `git fetch` would, but
downloads nothing and leaves the folder alone.
"""
import os
import re
import signal
import subprocess
import time

KEEP = 12 * 3600
ENV = {"GIT_TERMINAL_PROMPT": "0", "GIT_ALLOW_PROTOCOL": "https:http:git:ssh", "GIT_OPTIONAL_LOCKS": "0",
       "GIT_NO_LAZY_FETCH": "1", "GIT_ASKPASS": "true", "SSH_ASKPASS": "true", "SSH_ASKPASS_REQUIRE": "never",
       "GIT_SSH_COMMAND": "ssh -o BatchMode=yes -o ConnectTimeout=8", "LC_ALL": "C"}
# The server is asked with nothing but the address: no helper from somebody's git settings runs.
ALONE = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
# Without a name and password in it: the address goes into a configuration file.
ADDRESS = re.compile(r"(?:https?|git)://[\w.-]+(?::\d+)?/[\w./~+-]+|ssh://(?:[\w.-]+@)?[\w.-]+(?::\d+)?/[\w./~+-]+"
                     r"|[\w.-]+@[\w.-]+:[\w./~+-]+")
GITHUB = re.compile(r"(?:https://|git@|ssh://git@)github\.com[/:]([\w.-]+/[\w.-]+?)(?:\.git)?/?$")


def git(folder, *args, timeout=5, env=()):
    try:
        run = subprocess.Popen(["git", "-C", str(folder), *args], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                               stdin=subprocess.DEVNULL, start_new_session=True, env={**os.environ, **ENV, **dict(env)})
    except OSError:
        return None
    try:
        out = run.communicate(timeout=timeout)[0]
    except subprocess.TimeoutExpired:
        os.killpg(run.pid, signal.SIGKILL)      # with what git itself has started
        run.communicate()
        return None
    return out.decode("utf-8", "replace").strip() if run.returncode == 0 else None


def same_version(host, board):
    host, board = (re.sub(r"-dirty.*$", "", v) for v in (host, board))
    return host.startswith(board) or board.startswith(host)


def ask(origin, ref):
    """The commit the project's server has for it, or None."""
    lines = (git("/", "ls-remote", "--", origin, ref, timeout=12, env=ALONE) or "").split()
    return lines[0] if lines and re.fullmatch(r"[0-9a-f]{40,64}", lines[0]) else None


def checkout(folder):
    """{head, branch, origin} of a git folder, or None. No branch: a fixed version."""
    if not (folder / ".git").exists():
        return None
    head, origin = git(folder, "rev-parse", "HEAD"), git(folder, "remote", "get-url", "origin")
    if not head or not origin or not ADDRESS.fullmatch(origin):
        return None
    return {"head": head, "origin": origin, "branch": git(folder, "symbolic-ref", "--short", "-q", "HEAD") or None}


class Newer:
    def __init__(self):
        self.known = {}         # folder: (head, answer)

    def look(self, folder, again=False):
        """{"newer": True, False or None when the project did not answer, "checked": time, "changes": page or None}"""
        mine = checkout(folder)
        if not mine:
            return None
        key = (mine["head"], mine["branch"], mine["origin"])
        old = self.known.get(str(folder))
        # A failed look is worth another try much sooner.
        if not again and old and old[0] == key and time.time() - old[1]["checked"] < (
                KEEP if old[1]["newer"] is not None else 600):
            return old[1]
        ref = "refs/heads/" + mine["branch"] if mine["branch"] else "HEAD"
        theirs = ask(mine["origin"], ref)
        newer = None
        if theirs:
            # Its own commits on top of the project's are not behind.
            # In a partial copy an older git would go and fetch what it lacks.
            newer = theirs != mine["head"] and (
                bool(git(folder, "config", "--get", "extensions.partialclone"))
                or git(folder, "merge-base", "--is-ancestor", theirs, "HEAD") is None)
        page = GITHUB.match(mine["origin"])
        answer = {"newer": newer, "checked": time.time(), "changes":
                  "https://github.com/%s/compare/%s...%s" % (page.group(1), mine["head"], theirs)
                  if newer and page else None}
        self.known[str(folder)] = (key, answer)
        return answer


def update_entry(text, mine):
    """The catalog's update_manager section, for the project and branch this folder really has."""
    for name, value in (("origin", mine["origin"]), ("primary_branch", mine["branch"])):
        if not value:
            continue
        line = "%s: %s" % (name, value)
        text, found = re.subn(r"(?m)^%s\s*:.*$" % name, lambda _: line, text, count=1)
        if not found:
            text += "\n" + line
    return text

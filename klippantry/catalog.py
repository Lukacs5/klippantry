"""The list of add-ons, what is installed, and what depends on what."""
import json
import re
import shutil
import subprocess
from pathlib import Path

from .configs import sections
from .util import expand

# Part of every Klipper host: always there, never a catalog entry to install.
# Our web interface is Mainsail.
CORE = {"klipper", "moonraker", "klippantry", "mainsail"}
REPO = re.compile(r"[:/]([\w.-]+/[\w.-]+?)(?:\.git)?/?\s*$", re.M)
# How to notice things that are no add-ons themselves.
PROGRAMS = {"nodejs": "node"}
AUTOMATIC = ("script", "link", "config-only", "moonraker-only")


# Marks in a config template that the user has to fill in first.
BLANK = re.compile(r"<[^>\n]+>|^\s*[\w]+:\s*$(?!\n\s+\S)", re.M)


def has_blanks(text):
    live = "\n".join(line for line in (text or "").splitlines()
                     if not line.lstrip().startswith("#"))
    return bool(BLANK.search(live))


def options(dep_id):
    """A dependency may name alternatives: "beacon|cartographer"."""
    return [part.strip() for part in dep_id.split("|") if part.strip()]


def wanted_name(url):
    """"https://github.com/Owner/Name.git" -> "owner/name"."""
    match = REPO.search(url)
    return match.group(1).lower() if match else ""


def repo_name(folder):
    """The same for a checkout on disk, or None."""
    try:
        out = subprocess.run(
            ["git", "-C", str(folder), "remote", "get-url", "origin"],
            capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return wanted_name(out.stdout) or None


class Catalog:
    def __init__(self, folder):
        self.items = {}
        for path in sorted(Path(folder).glob("*.json")):
            for entry in json.loads(path.read_text(encoding="utf-8")):
                if entry["id"] in self.items:
                    raise ValueError("%s: duplicate id %s" % (path, entry["id"]))
                self.items[entry["id"]] = entry
        self.used_by = {}
        for entry in self.items.values():
            for dep in entry.get("requires", []):
                for option in options(dep["id"]):
                    self.used_by.setdefault(option, []).append(entry["id"])

    def __getitem__(self, key):
        return self.items[key]

    def conflicts(self, addon):
        """Conflicts in both directions: one side often forgets to say it."""
        found = {c["id"]: c.get("reason", "")
                 for c in self.items[addon].get("conflicts", [])}
        for other in self.items.values():
            for con in other.get("conflicts", []):
                if con["id"] == addon:
                    found.setdefault(other["id"], con.get("reason", ""))
        return found


class Host:
    """What is on this machine."""

    def __init__(self, klipper_path, config_dir, state,
                 moonraker_dir="~/moonraker", shared=None):
        self.klipper = Path(klipper_path)
        self.moonraker = expand(moonraker_dir)
        self.shared = shared if shared is not None else {}
        self.config_dir = Path(config_dir)
        self.state = state          # {addon id: what Klippantry installed}

    @property
    def roots(self):
        return {"klipper": str(self.klipper.resolve()),
                "moonraker": str(self.moonraker.resolve())}

    def link_target(self, dst):
        """Catalog paths start at the home folder ("klipper/klippy/...")."""
        dst = dst.lstrip("~/")
        if dst.startswith("klipper/"):
            dst = dst[len("klipper/"):]
            extras = "klippy/extras/"
            if self.is_kalico and dst.startswith(extras):
                # Kalico keeps foreign modules apart from its own.
                return self.klipper / "klippy/plugins" / dst[len(extras):]
            return self.klipper / dst
        if dst.startswith("moonraker/"):
            return self.moonraker / dst[len("moonraker/"):]
        if dst.startswith("printer_data/config/"):
            return self.config_dir / dst[len("printer_data/config/"):]
        return expand("~") / dst

    @property
    def core(self):
        return CORE | ({"kalico"} if self.is_kalico else set())

    @property
    def is_kalico(self):
        return (self.klipper / "klippy" / "plugins").is_dir()

    def detect(self, entry, active, moonraker_active):
        """How we know it is installed, or None."""
        if entry["id"] in self.state:
            return "klippantry"
        install = entry.get("install") or {}
        folder = install.get("clone_dir")
        if entry["id"] in self.shared:
            # Another printer's checkout does not configure this one.
            return None
        for link in install.get("links") or []:
            if self._link_present(link["dst"], folder):
                return "link"
        if folder and self._is_repo_of(expand(folder), entry["repo"]):
            return "folder"
        for name in sections(entry.get("update_manager")):
            if name in moonraker_active:
                return "update_manager"
        if entry.get("builtin"):
            names = [s for s in sections(entry.get("printer_cfg"))
                     if not s.startswith(("include ", "gcode_macro "))]
            if names and all(n in active for n in names):
                return "config"
        return None

    def _link_present(self, dst, folder):
        target = self.link_target(dst)
        if not dst.endswith("/") and "*" not in dst:
            return target.exists()      # a dead link is not an add-on
        # "all files into this folder": look for links into the checkout.
        if not folder:
            return False
        home = expand(folder).resolve()
        parent = target if dst.endswith("/") else target.parent
        return parent.is_dir() and any(
            p.is_symlink() and home in p.resolve().parents
            for p in parent.iterdir())

    @staticmethod
    def _is_repo_of(folder, repo):
        """The folder exists and, if it is a git checkout, is of this project."""
        if not folder.is_dir():
            return False
        config = folder / ".git" / "config"
        if not config.is_file():
            return any(folder.iterdir())
        # A fork under the same name counts as installed.
        origin = repo_name(folder)
        return bool(origin) and (origin.split("/")[-1]
                                 == wanted_name(repo).split("/")[-1])

    def installed(self, catalog, configs):
        active = configs.active("printer.cfg")
        moonraker_active = configs.active("moonraker.conf")
        found = {}
        for entry in catalog.items.values():
            how = self.detect(entry, active, moonraker_active)
            if how:
                found[entry["id"]] = how
        # Two projects can share a folder and a name in the update list. The checkout says which one it is.
        folder = lambda addon: (catalog.items[addon].get("install") or {}).get("clone_dir")
        sure = {folder(a) for a, how in found.items() if how != "update_manager"} - {None}
        return {a: how for a, how in found.items() if how != "update_manager" or folder(a) not in sure}


def make_plan(catalog, host, configs, wanted):
    """Everything the user should see before an installation starts.

    order      ids to install, dependencies first
    choices    dependencies with several possible solutions, user must pick
    blockers   why it cannot start
    warnings   what to know
    """
    installed = host.installed(catalog, configs)
    active = configs.active("printer.cfg")
    moonraker_active = configs.active("moonraker.conf")
    order, visiting = [], []
    blockers, warnings, choices = [], [], []

    def visit(addon, parent):
        if addon in order or addon in installed and parent:
            return
        if addon in visiting:       # a cycle in the data must not hang us
            return
        entry = catalog.items.get(addon)
        if entry is None:           # Docker, a slicer, a server elsewhere ...
            if not shutil.which(PROGRAMS.get(addon, addon)):
                warnings.append({"code": "external", "id": parent,
                                 "other": addon})
            return
        visiting.append(addon)
        for dep in entry.get("requires", []):
            possible = options(dep["id"])
            if any(o in installed or o in host.core or o in order or o in wanted
                   for o in possible):
                for option in possible:
                    if option in wanted:
                        visit(option, addon)
                continue
            known = [o for o in possible if o in catalog.items]
            if len(possible) > 1:
                choices.append({"needed_by": addon, "options": known,
                                "reason": dep.get("reason", "")})
            else:
                visit(possible[0], addon)
        visiting.remove(addon)
        method = (entry.get("install") or {}).get("method")
        if method not in AUTOMATIC:
            blockers.append({"code": "manual_only", "id": addon,
                             "needed_by": parent})
        elif addon not in order:
            order.append(addon)

    for addon in wanted:
        if addon in installed:
            blockers.append({"code": "already_installed", "id": addon,
                             "needed_by": None})
        else:
            visit(addon, None)

    everything = set(order) | set(installed)
    for addon in order:
        for other, reason in catalog.conflicts(addon).items():
            if other in everything:
                blockers.append({"code": "conflict", "id": addon,
                                 "other": other, "reason": reason})

    # Two add-ons with one command name: Klipper refuses or silently lets
    # the last one win, so say it before.
    owners = {}
    for addon in everything:
        for command in catalog[addon].get("gcode_commands") or []:
            owners.setdefault(command, set()).add(addon)
    known = {frozenset((b["id"], b["other"])) for b in blockers
             if b["code"] == "conflict"}
    for command, users in sorted(owners.items()):
        if len(users) > 1 and users & set(order) and not any(
                pair <= users for pair in known):
            warnings.append({"code": "same_command", "command": command,
                             "id": sorted(users & set(order))[0],
                             "items": sorted(users)})

    steps = []
    for addon in order:
        entry = catalog[addon]
        install = entry["install"]
        printer_cfg = entry.get("printer_cfg") or ""
        clash = [{"section": s, "file": active[s][0][0], "line": active[s][0][1]}
                 for s in sections(printer_cfg)
                 if s in active and not s.startswith("include ")]
        update = entry.get("update_manager") or ""
        steps.append({
            "id": addon, "name": entry["name"], "method": install["method"],
            "repo": entry["repo"], "clone_dir": install.get("clone_dir"),
            "script": install.get("script"),
            "links": install.get("links") or [],
            "needs_sudo": install.get("needs_sudo"),
            "interactive": install.get("interactive"),
            "restart": entry.get("restart") or "klipper",
            "touches": entry.get("touches") or [],
            "risk": entry.get("risk"), "caveats": entry.get("caveats"),
            "hardware": entry.get("hardware") or [],
            "printer_cfg": printer_cfg, "has_blanks": has_blanks(printer_cfg),
            "already_configured": clash,
            "copies": install.get("copies") or [],
            "moonraker_cfg": entry.get("moonraker_cfg") or "",
            "update_manager": update,
            "updates_known": bool(update) and all(
                s in moonraker_active for s in sections(update)),
        })
        support = entry.get("firmware_support") or {}
        if host.is_kalico and support.get("kalico") is False:
            warnings.append({"code": "not_for_kalico", "id": addon})
        if not host.is_kalico and support.get("klipper") is False:
            blockers.append({"code": "needs_kalico", "id": addon,
                             "needed_by": None})
        if entry.get("archived") or entry.get("status") == "abandoned":
            warnings.append({"code": "abandoned", "id": addon})
        recommends = [d for d in entry.get("recommends", [])
                      if not any(o in everything for o in options(d["id"]))
                      and any(o in catalog.items for o in options(d["id"]))]
        if recommends:
            warnings.append({"code": "recommends", "id": addon,
                             "items": recommends})
    return {"order": order, "steps": steps, "choices": choices,
            "blockers": blockers, "warnings": warnings}


def dependents(catalog, installed, addon, core=CORE):
    """Installed add-ons that stop working without `addon`."""
    result = []
    for user in catalog.used_by.get(addon, []):
        if user not in installed:
            continue
        for dep in catalog[user].get("requires", []):
            possible = options(dep["id"])
            if addon in possible and not any(
                    o != addon and (o in installed or o in core)
                    for o in possible):
                result.append(user)
                break
    return result


def git_info(folder):
    try:
        out = subprocess.run(
            ["git", "-C", str(folder), "log", "-1", "--format=%h %cs"],
            capture_output=True, text=True, timeout=5)
        return out.stdout.strip() or None
    except (OSError, subprocess.TimeoutExpired):
        return None

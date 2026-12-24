"""Discover systemd instances and keep track of optional integration edits."""
import argparse
import configparser
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

from .printers import read_printers, state
from .util import write_json, write_text


def systemctl(*args):
    return subprocess.run(["systemctl", *args], capture_output=True,
                          text=True).stdout


def units():
    listing = systemctl("list-unit-files", "--no-legend", "--no-pager",
                        "klipper*.service", "moonraker*.service")
    result = {}
    for name in re.findall(r"^((?:klipper|moonraker)[\w@.-]*)\.service\s", listing, re.M):
        text = systemctl("cat", name + ".service")
        for path in re.findall(r'^EnvironmentFile=-?["\']?([^\s"\']+)', text, re.M):
            env = Path(path)
            if env.is_file():
                text += "\n" + env.read_text()
        result[name] = text
    return result


def service(services, kind, folder, slug):
    names = [name for name in services if name.startswith(kind)]
    matches = [name for name in names if str(folder) + "/" in services[name]
               or str(folder) in services[name].split()]
    if len(matches) == 1:
        return matches[0]
    suffix = re.sub(r"^printer[-_]?", "", slug)
    for name in matches or names:
        if name[len(kind):].lstrip("-_@").lower() in (suffix, slug):
            return name
    if not names and slug == "printer":
        return kind
    raise ValueError("Cannot identify %s service for %s" % (kind, folder))


def checkout(text, kind):
    marker = "/klippy/klippy.py" if kind == "klipper" else "/moonraker/moonraker.py"
    match = re.search(r"(/[^\s'\"]+)" + re.escape(marker), text)
    if not match:
        match = re.search(r"^WorkingDirectory=(/[^\n]+)", text, re.M)
    return match[1] if match else str(Path.home() / kind)


def moonraker_port(conf):
    section = ""
    for line in conf.read_text().splitlines():
        line = line.split("#")[0].split(";")[0].strip()
        if line.startswith("["):
            section = line.lower()
        match = re.fullmatch(r"port\s*[:=]\s*(\d+)", line, re.I)
        if section == "[server]" and match:
            return int(match[1])
    return 7125


def discover(data, output, ask):
    path = data / "printers.json"
    printers = read_printers(path) if path.exists() else []
    services = units()
    folders = [p for p in Path.home().glob("*_data")
               if (p / "config/moonraker.conf").is_file()]
    for folder in sorted(folders, key=lambda p: (p.name != "printer_data", p.name)):
        if any(Path(p["printer_data"]).resolve() == folder.resolve() for p in printers):
            continue
        slug = re.sub("[^a-z0-9_-]", "-", folder.name[:-5].lower()) or "printer"
        pid, i = slug, 1
        while any(p["id"] == pid for p in printers):
            i += 1
            pid = "%s-%d" % (slug, i)
        klipper = service(services, "klipper", folder, slug)
        moon = service(services, "moonraker", folder, slug)
        port = moonraker_port(folder / "config/moonraker.conf")
        name = slug.replace("_", " ").title()
        if ask and (len(folders) > 1 or printers) and sys.stdin.isatty():
            name = input("Name for %s [%s]: " % (folder, name)).strip() or name
        printers.append(dict(id=pid, name=name, printer_data=str(folder),
                             moonraker="http://127.0.0.1:%s" % port,
                             klipper=checkout(services.get(klipper, ""), "klipper"),
                             moonraker_dir=checkout(services.get(moon, ""), "moonraker"),
                             klipper_service=klipper, moonraker_service=moon))
    if not printers:
        sys.exit("No ~/*_data/config/moonraker.conf found.")
    for key in ("moonraker", "moonraker_service", "klipper_service"):
        if len({p[key] for p in printers}) != len(printers):
            sys.exit("Duplicate %s. Check systemd units and [server] ports." % key)
    write_json(output, printers, 0o600)
    for p in printers:
        print("%(name)s  %(moonraker)s  %(klipper_service)s  %(moonraker_service)s" % p)


def update_block():
    root = Path(__file__).resolve().parent.parent
    config = configparser.RawConfigParser(strict=False)
    config.read(root / ".git/config")
    url = config.get('remote "origin"', "url", fallback="")
    if not url.startswith("https://"):
        return ""
    head = (root / ".git/HEAD").read_text().strip()
    branch = head[16:] if head.startswith("ref: refs/heads/") else "main"
    return f"""
[update_manager klippantry]
type: git_repo
path: {root}
origin: {url}
primary_branch: {branch}
virtualenv: {root}/.venv
requirements: requirements.txt
managed_services: klippantry
"""


def edit(data, address, updates, remove):
    manifest = data / "integration.json"
    edits = state(manifest)
    block = update_block() if updates else ""
    if not remove:
        for p in read_printers(data / "printers.json"):
            folder = Path(p["printer_data"])
            asvc = folder / "moonraker.asvc"
            if asvc.is_file():
                for unit in (p["klipper_service"], p["moonraker_service"], "klippantry"):
                    if unit not in asvc.read_text().splitlines():
                        append(edits, asvc, unit + "\n")
            conf = folder / "config/moonraker.conf"
            if block and conf.exists() and "[update_manager klippantry]" not in conf.read_text():
                append(edits, conf, block)
                print("Update manager added. Restart Moonraker when idle.")
            if address:
                menu(edits, folder / "config/.theme/navi.json", address)
            write_json(manifest, edits)
        return
    for name, changes in list(edits.items()):
        path = Path(name)
        if path.is_file():
            if "menu" in changes:
                menu(edits, path, None)
            else:
                text = path.read_text()
                for part in reversed(changes["added"]):
                    if path.name == "moonraker.asvc" and not part.startswith("\n"):
                        text = re.sub("^" + re.escape(part), "", text, count=1, flags=re.M)
                    else:
                        text = text.replace(part, "", 1)
                write_text(path, text)
        edits.pop(name)
    write_json(manifest, edits)


def append(edits, path, block):
    text = path.read_text()
    if text and not text.endswith("\n"):
        block = "\n" + block
    if "update_manager" in block:
        backup = path.with_suffix(".conf.before-klippantry")
        if not backup.exists():
            shutil.copy2(path, backup)
    write_text(path, text + block)
    edits.setdefault(str(path), {"added": []})["added"].append(block)


def menu(edits, path, address):
    try:
        items = json.loads(path.read_text()) if path.exists() else []
        if not isinstance(items, list):
            raise ValueError
    except ValueError:
        print("Leaving unreadable menu alone:", path)
        return
    change = edits.get(str(path), {})
    if "menu" in change and change["menu"] in items:
        items.remove(change["menu"])
    elif any(isinstance(i, dict) and i.get("title") == "Klippantry" for i in items):
        return
    if address:
        entry = dict(title="Klippantry", href=address, target="_blank", position=85,
                     icon="M4 3H20V21H4V3M6 5V11H18V5H6M6 13V19H18V13H6M10 7H14V9H10V7M10 15H14V17H10V15Z")
        items.append(entry)
        edits[str(path)] = dict(menu=entry, created=change.get("created", not path.exists()))
    if not items and change.get("created"):
        path.unlink()
    else:
        write_json(path, items)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data", type=Path)
    parser.add_argument("--discover", type=Path)
    parser.add_argument("--ask", action="store_true")
    parser.add_argument("--link")
    parser.add_argument("--updates", action="store_true")
    parser.add_argument("--remove", action="store_true")
    args = parser.parse_args()
    if args.discover:
        discover(args.data, args.discover, args.ask)
    else:
        edit(args.data, args.link, args.updates, args.remove)


if __name__ == "__main__":
    main()

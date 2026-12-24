"""Printer definitions and the transition from single-printer storage."""
import json
import re
from urllib.parse import urlsplit

from .util import expand, write_json


def read_printers(path):
    entries = json.loads(path.read_text(encoding="utf-8"))
    seen = set()
    if not isinstance(entries, list) or not entries:
        raise ValueError("Expected a nonempty printer list")
    for entry in entries:
        pid = entry["id"]
        if not re.fullmatch("[a-z0-9_-]+", pid) or pid in seen:
            raise ValueError("Invalid or duplicate printer id: %s" % pid)
        seen.add(pid)
        for key in ("klipper_service", "moonraker_service"):
            if not re.fullmatch(r"[\w@.-]+", entry[key]):
                raise ValueError("Invalid service name")
        origin(entry["moonraker"])
    return entries


def origin(address):
    url = urlsplit(address)
    if (url.scheme not in ("http", "https", "ws", "wss")
            or not re.fullmatch(r"(?:[\w.-]+|\[[a-fA-F0-9:]+\])(?::\d+)?",
                                url.netloc) or url.port == 0
            or url.path.rstrip("/") not in ("", "/websocket")):
        raise ValueError("Invalid Moonraker address")
    return url.scheme.replace("ws", "http") + "://" + url.netloc


def definitions(path, args):
    if path.exists():
        return read_printers(path)
    return [dict(id="printer", name="Printer", printer_data=str(expand(args.config).parent),
                 config=args.config, moonraker=args.moonraker, klipper=args.klipper,
                 moonraker_dir="~/moonraker", klipper_service="klipper",
                 moonraker_service="moonraker")]


def state(path):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def migrate(data, printer):
    for name in ("settings.json", "measurements", "backups"):
        old, new = data / name, printer.data / name
        if old.exists() and not new.exists():
            old.rename(new)
    old = data / "installed.json"
    if not old.exists():
        return
    local, shared = printer.installed_state, printer.host.shared
    for addon, record in state(old).items():
        local.setdefault(addon, {k: v for k, v in record.items()
                                 if k not in ("folder", "links")})
        install = printer.catalog.items.get(addon, {}).get("install") or {}
        folder = record.get("folder")
        if folder or record.get("links") or install.get("method") in ("script", "link"):
            links = record.get("links") or [i["dst"] for i in install.get("links", [])]
            shared.setdefault(addon, {
                "folder": folder, "checkout": folder or install.get("clone_dir"),
                "links": [str(printer.host.link_target(dst)) for dst in links],
                "users": {printer.id: printer.host.roots}})
    write_json(data / "shared.json", shared)
    write_json(printer.state_path, local)
    archive = data / "installed.json.legacy"
    while archive.exists():
        archive = archive.with_suffix(archive.suffix + ".old")
    old.rename(archive)

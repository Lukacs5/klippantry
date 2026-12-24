"""What exactly belongs to one add-on on this printer."""
from .catalog import git_info
from .configs import sections
from .moonraker import MoonrakerError
from .util import expand


def files_of(host, install, folder):
    """The files its installation places: planned ones and links we find."""
    found, seen = [], set()
    for kind in ("links", "copies"):
        for item in install.get(kind) or []:
            target = host.link_target(item["dst"])
            if item["dst"].endswith("/") or "*" in item["dst"]:
                continue        # the links found below name the files
            seen.add(target)
            found.append({"path": item["dst"], "here": target.exists()})
    if folder and folder.is_dir():
        home = folder.resolve()
        for place in (host.klipper / "klippy/extras", host.klipper / "klippy/plugins",
                      host.klipper / "klippy/kinematics",
                      host.moonraker / "moonraker/components", host.config_dir):
            if not place.is_dir():
                continue
            for path in sorted(place.iterdir()):
                if (path not in seen and path.is_symlink()
                        and home in path.resolve().parents):
                    found.append({"path": "%s/%s" % (place, path.name),
                                  "here": path.exists()})
    return found


async def contents(printer, addon):
    entry, host = printer.catalog[addon], printer.host
    install = entry.get("install") or {}
    record = printer.server.shared.get(addon, {})
    name = record.get("checkout") or install.get("clone_dir")
    folder = expand(name) if name else None
    there = bool(folder and folder.is_dir()
                 and (record or host._is_repo_of(folder, entry["repo"])))
    active = printer.configs.active("printer.cfg")
    services = []
    if entry.get("services"):
        try:
            info = await printer.moonraker.call("machine.system_info", timeout=10)
            state = info["system_info"].get("service_state") or {}
        except (MoonrakerError, KeyError):
            state = {}
        for service in entry["services"]:
            service = service.split(" ")[0].removesuffix(".service")
            services.append({"name": service, "state": (
                state.get(service) or {}).get("active_state")})
    return {
        "folder": str(name) if name else None, "here": there,
        "version": git_info(folder) if there else None,
        "files": files_of(host, install, folder if there else None),
        "sections": [{"name": s, "places": [
            {"file": str(f), "line": n} for f, n in active.get(s, [])]}
            for s in sections(entry.get("printer_cfg"))],
        "services": services,
    }

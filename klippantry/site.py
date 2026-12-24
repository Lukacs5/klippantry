"""Render one nginx site for Mainsail, Klippantry and Moonraker."""
import argparse
import re
from pathlib import Path

from .catalog import Catalog
from .printers import origin, read_printers

ROOT = Path(__file__).resolve().parent.parent


def page_rules(catalog, backend):
    """What the nginx site has to pass on: [(address, target)]."""
    found = []
    for addon, entry in catalog.items.items():
        page = entry.get("page") or {}
        if "folder" in page:
            found.append((page["path"], "http://127.0.0.1:%d/klippantry/page/%s/" % (backend, addon)))
        elif "port" in page:
            found.append((page["path"], "http://127.0.0.1:%d/" % page["port"]))
    return found


def render(printers, root=ROOT, port=7177, backend=7178, cert=None, key=None):
    if not (1 <= port <= 65535 and 1 <= backend <= 65535 and port != backend):
        raise ValueError("Invalid site or backend port")
    for path in (root, cert, key):
        if path and not re.fullmatch(r"/[\w./+-]+", str(path)):
            raise ValueError("Invalid nginx path: %s" % path)
    proxies = []

    def proxy(location, url, camera=False):
        lines = ["    location %s {" % location]
        if camera:
            lines.append("        proxy_buffering off;")
        lines.extend(["        proxy_pass %s;" % url, "    }"])
        proxies.extend(lines)

    for entry in printers:
        proxy("/printers/%s/" % entry["id"], origin(entry["moonraker"]) + "/")
    for path in ("/websocket", "/printer/", "/api/", "/access/", "/machine/", "/server/"):
        proxy(path, origin(printers[0]["moonraker"]))
    for path, target in page_rules(Catalog(ROOT / "catalog"), backend):
        proxy("^~ " + path, target)
    for index in range(4):
        proxy("/webcam%s/" % (index + 1 if index else ""),
              "http://127.0.0.1:%d/" % (8080 + index), True)
    certificate = ""
    if cert:
        certificate = ("    ssl_certificate %s;\n"
                       "    ssl_certificate_key %s;" % (cert, key))
    template = (ROOT / "nginx/klippantry.conf.in").read_text()
    values = dict(ROOT=root, PORT=port, BACKEND=backend, SSL=" ssl" if cert else "",
                  CERT=certificate, PROXIES="\n".join(proxies))
    return re.sub(r"@(\w+)@", lambda m: str(values[m[1]]), template)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("printers", type=Path)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--port", type=int, default=7177)
    parser.add_argument("--backend", type=int, default=7178)
    parser.add_argument("--cert", type=Path)
    parser.add_argument("--key", type=Path)
    args = vars(parser.parse_args())
    args["printers"] = read_printers(args["printers"])
    if bool(args["cert"]) != bool(args["key"]):
        parser.error("--cert and --key go together")
    print(render(**args), end="")


if __name__ == "__main__":
    main()

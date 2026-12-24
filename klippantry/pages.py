"""Pages that add-ons bring along for Mainsail's side menu.

A `page` in the catalog names the address the add-on's own menu entry uses, and
where its files or its service are: Mainsail's nginx site is not ours, so our
site has to answer the same address.
"""
import tornado.web

from .util import expand, read_json, write_json

ICON = ("M20 2H4C2.9 2 2 2.9 2 4V20C2 21.1 2.9 22 4 22H20C21.1 22 22 21.1 22 20V4C22 2.9 "
        "21.1 2 20 2M20 20H4V8H20V20Z")


def menu(config_dir, page, add):
    """Add or remove our own menu entry; returns how to undo it.

    Installers write one themselves, but some only where they find Mainsail.
    """
    path = config_dir / ".theme/navi.json"
    old = read_json(path, None) if path.exists() else []
    if not isinstance(old, list):
        return None
    same = [i for i in old if isinstance(i, dict) and i.get("title") == page["title"]]
    if add:
        if same:
            return None
        new = old + [dict(title=page["title"], href=page["path"], target="_self",
                          position=88, icon=ICON, by="klippantry")]
    else:
        new = [i for i in old if i not in same or i.get("by") != "klippantry"]
        if new == old:
            return None

    def put(items):
        if items:
            write_json(path, items)
        else:
            path.unlink(missing_ok=True)

    put(new)
    return lambda: put(old)


class PageFile(tornado.web.StaticFileHandler):
    """One file of a page. Open like in Mainsail: these are published files."""

    def initialize(self, catalog):
        self.catalog = catalog
        super().initialize(path="/", default_filename="index.html")

    async def get(self, addon, path, include_body=True):
        entry = self.catalog.items.get(addon) or {}
        folder = (entry.get("page") or {}).get("folder")
        if not folder:
            raise tornado.web.HTTPError(404)
        self.root = str((expand(entry["install"]["clone_dir"]) / folder).resolve())
        await super().get(path, include_body)

    def head(self, addon, path):
        return self.get(addon, path, include_body=False)

    def set_extra_headers(self, path):
        self.set_header("Cache-Control", "no-cache")
        self.set_header("X-Content-Type-Options", "nosniff")

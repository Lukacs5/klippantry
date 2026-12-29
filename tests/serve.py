"""Klippantry with its web pages in one process, in front of a real Moonraker.

    python -m tests.serve --port 7177 [any option of python -m klippantry]

Takes the place of nginx where there is none, as in the container of the virtual printer. Only for tests:
everybody who reaches the port reaches Moonraker. Prints one line of JSON, the setup code.
"""
import asyncio
import json
import os
import sys
from pathlib import Path

import tornado.httpserver
import tornado.netutil
import tornado.web
import tornado.websocket
from tornado.httpclient import AsyncHTTPClient

from klippantry.__main__ import arguments
from klippantry.app import Klippantry, PublicConfig, make_app

WEB = Path(__file__).resolve().parents[1] / "web"


class Pages(tornado.web.StaticFileHandler):
    """Like nginx: a path without a file is a page of the interface."""

    def validate_absolute_path(self, root, absolute_path):
        if not os.path.isfile(absolute_path):
            absolute_path = os.path.join(root, "index.html")
        return super().validate_absolute_path(root, absolute_path)


class Line(tornado.websocket.WebSocketHandler):
    """Passes Mainsail's websocket on to Moonraker."""
    moonraker = None

    def initialize(self, url):
        self.url = url

    async def open(self):
        self.moonraker = await tornado.websocket.websocket_connect(
            self.url, max_message_size=64 << 20, on_message_callback=self.back)

    def back(self, message):
        if message is None:
            self.close()
        else:
            asyncio.ensure_future(self.write_message(message))

    async def on_message(self, message):
        while self.moonraker is None:
            await asyncio.sleep(.01)
        await self.moonraker.write_message(message)

    def on_close(self):
        if self.moonraker:
            self.moonraker.close()


class Calls(tornado.web.RequestHandler):
    """Passes files and calls on to Moonraker."""

    def initialize(self, url):
        self.url = url

    async def get(self):
        reply = await AsyncHTTPClient().fetch(self.url + self.request.uri, raise_error=False,
                                              method=self.request.method, body=self.request.body or None,
                                              allow_nonstandard_methods=True)
        self.set_status(reply.code, reply.reason)
        self.set_header("Content-Type", reply.headers.get("Content-Type", "text/plain"))
        self.finish(reply.body)

    post = delete = get


def listen(app, port=0, host="127.0.0.1"):
    """Port 0 is any free one."""
    sockets = tornado.netutil.bind_sockets(port, host)
    tornado.httpserver.HTTPServer(app).add_sockets(sockets)
    return sockets[0].getsockname()[1]


async def main():
    args = arguments()
    kp = Klippantry(args)
    app = make_app(kp)
    app.add_handlers(".*", [
        ("/websocket", Line, {"url": args.moonraker}), ("/config.json", PublicConfig),
        ("/(?:printer|api|access|machine|server)/.*", Calls, {"url": next(iter(kp.printers.values())).url}),
        (r"/((?!klippantry/).*)", Pages, {"path": str(WEB), "default_filename": "index.html"})])
    listen(app, args.port, args.host)
    print(json.dumps({"code": kp.auth.data["setup_code"]}), flush=True)
    await asyncio.gather(*(p.run() for p in kp.printers.values()))


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        sys.exit(0)

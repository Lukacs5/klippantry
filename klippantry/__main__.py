import argparse
import asyncio
import logging
import signal
import ssl

from .app import Klippantry, make_app


def arguments():
    p = argparse.ArgumentParser(prog="klippantry", description=__doc__)
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=7178)
    p.add_argument("--moonraker", default="ws://127.0.0.1:7125/websocket")
    p.add_argument("--api-key", help="Moonraker API key, if it asks for logins")
    p.add_argument("--klipper", default="~/klipper")
    p.add_argument("--config", default="~/printer_data/config")
    p.add_argument("--data", default="~/.local/share/klippantry")
    p.add_argument("--cert", help="TLS certificate file, for https")
    p.add_argument("--key", help="TLS key file")
    p.add_argument("--no-terminal", action="store_true",
                   help="switch the browser terminal off")
    return p.parse_args()


async def main():
    args = arguments()
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(name)s %(levelname)s %(message)s")
    logging.getLogger("tornado.access").setLevel(logging.WARNING)
    kp = Klippantry(args)
    tls = None
    if args.cert:
        tls = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
        tls.load_cert_chain(args.cert, args.key)
    make_app(kp).listen(args.port, args.host, max_body_size=1_000_000,
                        ssl_options=tls)
    print("Klippantry is running on port %d" % args.port, flush=True)
    if not kp.auth.is_set_up:
        print("First visit: use this setup code: %s"
              % kp.auth.data["setup_code"], flush=True)
    work = asyncio.gather(kp.boards.run(), *(p.run() for p in kp.printers.values()))
    asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, work.cancel)
    try:
        await work
    except asyncio.CancelledError:
        pass
    finally:
        for printer in kp.printers.values():
            printer.travel.save()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass

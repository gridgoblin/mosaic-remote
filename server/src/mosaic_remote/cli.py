"""mosaic-remote serve: plays mosaic's grid for the phone, with no window.

mosaic-remote serve            serves the paired phone
mosaic-remote serve --pair     also shows a QR code to pair a phone (5 minutes, once)
"""

import argparse
import asyncio
import os
import signal
import sys
from urllib.parse import urlencode

from . import certs, settings
from .devices import TOKEN_LIFE, Devices


def pairing_link(address, port, token, fingerprint):
    return f"mosaic-remote://{address}:{port}?" + urlencode({"token": token, "fp": fingerprint})


def show_qr(link):
    try:
        import segno
    except ImportError:
        print("(To see a QR code here, install segno in mosaic's virtualenv: "
              ".venv/bin/pip install segno)")
        print(f"Pairing link: {link}")
        return
    segno.make(link, error="m").terminal(compact=True)
    print(f"Pairing link: {link}")


def parse(argv):
    parser = argparse.ArgumentParser(
        prog="mosaic-remote", description="Streams mosaic's grid to an iPhone."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve", help="serve the phone")
    serve.add_argument("--pair", action="store_true", help="show a QR code to pair a phone")
    serve.add_argument(
        "--address",
        help="the address to listen on (default: the settings', or this "
        "computer's on the local network)",
    )
    serve.add_argument("--port", type=int, help="the port (default: the settings', or 47321)")
    serve.add_argument(
        "--folder",
        action="append",
        dest="folders",
        metavar="FOLDER",
        help="a folder the phone may browse (default: the settings'); repeat for more",
    )
    return parser.parse_args(argv)


def main(argv=None):
    args = parse(sys.argv[1:] if argv is None else argv)
    config = settings.load()
    if args.folders:
        config.folders = [os.path.abspath(f) for f in args.folders]
    if args.address:
        config.address = args.address
    if args.port:
        config.port = args.port
    problems = settings.check(config)
    if problems:
        for problem in problems:
            print(f"mosaic-remote: {problem}", file=sys.stderr)
        return 2
    address = config.address or settings.local_address()
    return asyncio.run(serve(config, address, args.pair))


async def serve(config, address, pair):
    from .controller import Controller
    from .engine import probe
    from .library import Library
    from .markers import MarkerBook, MarkersLocked
    from .server import Server
    from .stream import Stream

    try:
        markers = MarkerBook()
    except MarkersLocked as locked:
        print(f"mosaic-remote: Close mosaic first: it is using the markers ({locked.holder}).",
              file=sys.stderr)
        return 1
    cert, key = certs.ensure()
    devices = Devices()
    library = Library(config.folders, markers)
    controller = Controller(
        library, markers,
        lambda on_frame, on_end, on_audio: Stream(on_frame, on_end, on_audio=on_audio), probe,
    )
    server = Server(controller, devices, certs.server_context(cert, key))
    try:
        port = await server.start(address, config.port)
    except OSError as error:
        print(
            f"mosaic-remote: can't listen on {address}:{config.port}: {error.strerror}",
            file=sys.stderr,
        )
        return 1
    print(
        f"mosaic-remote: listening on {address}:{port}, folders: {', '.join(config.folders)}",
        flush=True,
    )
    if pair:
        link = pairing_link(address, port, devices.new_token(), certs.fingerprint(cert))
        print(f"Scan this with the Mosaic app within {TOKEN_LIFE // 60} minutes:")
        show_qr(link)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    await stop.wait()
    print("mosaic-remote: stopping", flush=True)
    await server.close()
    controller.stream.close()
    sys.stdout.flush()
    os._exit(0)  # GStreamer's threads would keep the process alive

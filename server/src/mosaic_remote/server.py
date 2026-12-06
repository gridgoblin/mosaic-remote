"""The network side: TLS connections from the phone, and the messages of PROTOCOL.md.

One phone at a time: a phone that proves it's allowed replaces the one connected. A
phone that says nothing (no ping) for PING_TIMEOUT seconds counts as gone: the server
pauses and closes the pipelines until it comes back.
"""

import asyncio
import time

from . import __version__
from .controller import CommandError
from .protocol import (
    COMMAND,
    HELLO,
    PING,
    PONG,
    PROTOCOL,
    REPLY,
    STATE,
    WELCOME,
    ProtocolError,
    frame,
    json_frame,
    parse_json,
    read_frame,
)  # fmt: skip

HELLO_TIMEOUT = 10.0
PING_TIMEOUT = 5.0
MAX_QUEUED_VIDEO = 45  # frames (1.5 s): past that the phone can't keep up, frames are dropped


class Session:
    """One connected phone."""

    def __init__(self, reader, writer, controller, name, ping_timeout):
        self.reader, self.writer = reader, writer
        self.controller = controller
        self.name = name
        self.ping_timeout = ping_timeout
        self.out = asyncio.Queue()
        self.queued_video = 0
        self.dropping = False  # until the next keyframe, after dropping frames
        self.last_heard = time.monotonic()
        self.commands = asyncio.Queue()  # done one after the other, while pings go on
        self.closed = asyncio.Event()

    # Sending

    def send(self, data):
        if not self.closed.is_set():
            self.out.put_nowait((data, False))

    def send_state(self, changed):
        self.send(json_frame(STATE, changed))

    def send_audio(self, data):
        """A sound frame: small, never dropped (the picture is, when the phone is slow)."""
        if not self.closed.is_set():
            self.send(data)

    def send_video(self, data, keyframe):
        """A video frame; when too many wait, frames are dropped up to the next keyframe,
        so the phone never decodes a picture with pieces missing."""
        if self.closed.is_set():
            return
        if self.queued_video >= MAX_QUEUED_VIDEO:
            self.dropping = True
            self.controller.stream.refresh()  # a keyframe soon, to start again from
            return
        if self.dropping:
            if not keyframe:
                return
            self.dropping = False
        self.queued_video += 1
        self.out.put_nowait((data, True))

    async def _writer(self):
        try:
            while True:
                data, video = await self.out.get()
                if video:
                    self.queued_video -= 1
                self.writer.write(data)
                await self.writer.drain()
        except (ConnectionError, OSError):
            self.close()

    # Receiving

    async def run(self):
        writer = asyncio.create_task(self._writer())
        watchdog = asyncio.create_task(self._watchdog())
        reader = asyncio.create_task(self._reader())
        commands = asyncio.create_task(self._commands())
        await self.closed.wait()
        for task in (reader, watchdog, commands):
            task.cancel()
        # The replies and state still queued go out, for a moment; the video doesn't.
        kept = []
        while not self.out.empty():
            item = self.out.get_nowait()
            if not item[1]:
                kept.append(item)
        self.queued_video = 0
        for item in kept:
            self.out.put_nowait(item)
        try:
            await asyncio.wait_for(self._flush(writer), 1.0)
        except TimeoutError:
            pass
        writer.cancel()
        self.writer.close()

    async def _flush(self, writer):
        while not self.out.empty() and not writer.done():
            await asyncio.sleep(0.01)

    async def _reader(self):
        try:
            while True:
                kind, payload = await read_frame(self.reader)
                self.last_heard = time.monotonic()
                if kind == PING:
                    self.send(frame(PONG, payload))
                elif kind == COMMAND:
                    self.commands.put_nowait(parse_json(payload))
                elif kind == PONG:
                    pass
                else:
                    raise ProtocolError(f"unexpected frame type {kind:#04x}")
        except (asyncio.IncompleteReadError, ConnectionError, OSError):
            pass
        except ProtocolError as error:
            print(f"mosaic-remote: {self.name}: {error}", flush=True)
        self.close()

    async def _commands(self):
        while True:
            await self._command(await self.commands.get())

    async def _command(self, msg):
        reply = {"id": msg.get("id")}
        try:
            result = await self.controller.command(msg)
            reply.update(ok=True, result=result)
        except CommandError as error:
            reply.update(ok=False, error=str(error))
        self.send(json_frame(REPLY, reply))

    async def _watchdog(self):
        while True:
            await asyncio.sleep(min(self.ping_timeout / 5, 1.0))
            if time.monotonic() - self.last_heard > self.ping_timeout:
                print(
                    f"mosaic-remote: {self.name}: silent for {self.ping_timeout:g} s, paused",
                    flush=True,
                )
                self.close()
                return

    def close(self):
        self.closed.set()


class Server:
    def __init__(self, controller, devices, ssl_context, ping_timeout=PING_TIMEOUT):
        self.controller = controller
        self.devices = devices
        self.ssl_context = ssl_context
        self.ping_timeout = ping_timeout
        self.session = None
        self.server = None

    async def start(self, host, port):
        self.controller.start(asyncio.get_running_loop())
        self.server = await asyncio.start_server(self._connected, host, port, ssl=self.ssl_context)
        return self.server.sockets[0].getsockname()[1]

    async def close(self):
        if self.session is not None:
            self.session.close()
        if self.server is not None:
            self.server.close()
            await self.server.wait_closed()

    async def _connected(self, reader, writer):
        peer = writer.get_extra_info("peername")
        try:
            name = await asyncio.wait_for(self._hello(reader, writer), HELLO_TIMEOUT)
        except (TimeoutError, asyncio.IncompleteReadError, ConnectionError, OSError, ProtocolError):
            name = None
        if name is None:
            writer.close()
            return
        if self.session is not None:
            print(f"mosaic-remote: {name} replaces {self.session.name}", flush=True)
            old = self.session
            old.close()
            self.controller.gone(old)
        session = Session(reader, writer, self.controller, name, self.ping_timeout)
        self.session = session
        print(f"mosaic-remote: {name} connected from {peer[0] if peer else '?'}", flush=True)
        self.controller.connected(session)
        try:
            await session.run()
        finally:
            if self.session is session:
                self.session = None
            self.controller.gone(session)
            print(f"mosaic-remote: {name} went away", flush=True)

    async def _hello(self, reader, writer):
        """Checks the phone's hello; its name when it may come in, otherwise None (it
        was told why)."""
        kind, payload = await read_frame(reader)
        if kind != HELLO:
            return None
        hello = parse_json(payload)

        async def refuse(reason):
            writer.write(json_frame(WELCOME, {"error": reason}))
            await writer.drain()
            return None

        if hello.get("protocol") != PROTOCOL:
            return await refuse(
                f"This server speaks protocol {PROTOCOL}: update the app or the server."
            )
        device = hello.get("device")
        if not isinstance(device, str) or not device:
            return await refuse("The app didn't say which phone it is.")
        welcome = {"protocol": PROTOCOL, "server": __version__}
        if "token" in hello:
            secret = self.devices.pair(hello["token"], device, hello.get("name"))
            if secret is None:
                return await refuse(
                    "This pairing code has expired or was used already: "
                    "run mosaic-remote serve --pair for a new one."
                )
            welcome["secret"] = secret
        elif not self.devices.allowed(device, hello.get("secret", "")):
            return await refuse(
                "This phone isn't paired with this computer (any more): pair it again."
            )
        writer.write(json_frame(WELCOME, welcome))
        await writer.drain()
        return self.devices.name(device)

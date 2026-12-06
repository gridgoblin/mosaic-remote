"""A small phone, in Python: what the app does on the wire, for the tests."""

import asyncio
import hashlib
import itertools
import json
import ssl
import struct

from mosaic_remote.protocol import (
    AUDIO,
    COMMAND,
    HELLO,
    PING,
    PONG,
    REPLY,
    STATE,
    VIDEO,
    WELCOME,
    frame,
    json_frame,
    parse_json,
    parse_video,
    read_frame,
)  # fmt: skip


class Client:
    def __init__(self):
        self.state = {}
        self.states = []  # every state message, as sent
        self.videos = []  # (flags, pts, tiles, data)
        self.audios = []  # (pts in µs, raw AAC frame)
        self.pongs = []
        self.replies = {}
        self.ids = itertools.count(1)
        self.closed = asyncio.Event()
        self.changed = asyncio.Event()

    async def connect(self, port, fingerprint, host="127.0.0.1"):
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE  # checked by fingerprint, as the app does
        self.reader, self.writer = await asyncio.open_connection(host, port, ssl=context)
        der = self.writer.get_extra_info("ssl_object").getpeercert(binary_form=True)
        if hashlib.sha256(der).hexdigest() != fingerprint:
            raise AssertionError("not the paired computer's certificate")
        return self

    async def hello(self, **fields):
        message = {
            "protocol": 1,
            "app": "test",
            "device": "phone-1",
            "name": "Test phone",
            **fields,
        }
        self.writer.write(json_frame(HELLO, message))
        await self.writer.drain()
        kind, payload = await asyncio.wait_for(read_frame(self.reader), 5)
        assert kind == WELCOME
        welcome = parse_json(payload)
        if "error" not in welcome:
            self.task = asyncio.create_task(self._read())
        return welcome

    async def _read(self):
        try:
            while True:
                kind, payload = await read_frame(self.reader)
                if kind == REPLY:
                    reply = parse_json(payload)
                    self.replies[reply["id"]].set_result(reply)
                elif kind == STATE:
                    change = parse_json(payload)
                    self.states.append(change)
                    self.state.update(change)
                elif kind == VIDEO:
                    self.videos.append(parse_video(payload))
                elif kind == AUDIO:
                    self.audios.append((struct.unpack_from(">q", payload)[0], payload[8:]))
                elif kind == PONG:
                    self.pongs.append(payload)
                self.changed.set()
        except (asyncio.IncompleteReadError, ConnectionError, OSError):
            pass
        finally:
            self.closed.set()

    async def cmd(self, cmd, **fields):
        request = next(self.ids)
        self.replies[request] = asyncio.get_running_loop().create_future()
        self.writer.write(json_frame(COMMAND, {"id": request, "cmd": cmd, **fields}))
        await self.writer.drain()
        return await asyncio.wait_for(self.replies[request], 15)

    async def ok(self, cmd, **fields):
        reply = await self.cmd(cmd, **fields)
        assert reply["ok"], reply
        return reply.get("result")

    async def ping(self, data=b"12345678"):
        self.writer.write(frame(PING, data))
        await self.writer.drain()

    async def until(self, test, timeout=10):
        """Waits until test() is true, as messages arrive."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while not test():
            left = deadline - loop.time()
            if left <= 0:
                raise AssertionError("timed out")
            self.changed.clear()
            try:
                await asyncio.wait_for(self.changed.wait(), left)
            except TimeoutError:
                pass

    def close(self):
        self.writer.close()


def dumps(value):
    return json.dumps(value, sort_keys=True)

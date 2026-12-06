"""The messages between the computer and the phone: see PROTOCOL.md.

Every message is a frame: a type (u8), the payload's length (u32, big-endian), then the
payload. JSON is UTF-8; times are microseconds (i64, big-endian).
"""

import json
import struct

PROTOCOL = 1
DEFAULT_PORT = 47321

HELLO = 0x01
WELCOME = 0x02
COMMAND = 0x10
REPLY = 0x11
STATE = 0x20
VIDEO = 0x30
AUDIO = 0x31
PING = 0x40
PONG = 0x41

NAMES = {HELLO: "hello", WELCOME: "welcome", COMMAND: "command", REPLY: "reply", STATE: "state",
         VIDEO: "video", AUDIO: "audio", PING: "ping", PONG: "pong"}  # fmt: skip

HEADER = struct.Struct(">BI")
MAX_PAYLOAD = 16 * 2**20  # more than any frame needs: a bigger length is a broken stream

# The sound: AAC-LC, 48 kHz, stereo, always (the server converts whatever the file has).
AUDIO_RATE = 48_000
AUDIO_CHANNELS = 2
AUDIO_CONFIG = bytes([0x11, 0x90])  # AudioSpecificConfig: AAC-LC (2), 48 kHz (3), 2 channels

KEYFRAME = 0x01
STILL = 0x02
TILE = struct.Struct(">qHHHH")  # video time (µs), x, y, w, h


class ProtocolError(Exception):
    """The other side sent something that isn't a valid frame."""


def frame(kind, payload):
    return HEADER.pack(kind, len(payload)) + payload


def json_frame(kind, value):
    return frame(kind, json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode())


def parse_json(payload):
    try:
        value = json.loads(payload.decode())
    except (UnicodeDecodeError, ValueError) as error:
        raise ProtocolError(f"not JSON: {error}") from None
    if not isinstance(value, dict):
        raise ProtocolError("JSON payloads are objects")
    return value


async def read_frame(reader):
    """The next (type, payload) from an asyncio stream; IncompleteReadError at its end."""
    kind, length = HEADER.unpack(await reader.readexactly(HEADER.size))
    if length > MAX_PAYLOAD:
        raise ProtocolError(f"a frame of {length} bytes")
    return kind, await reader.readexactly(length)


def micro(seconds):
    return round(seconds * 1_000_000)


def video_frame(data, pts_ns, tiles, keyframe, still=False):
    """A video frame: tiles is [(video time in s, (x, y, w, h))], in tile order."""
    flags = (KEYFRAME if keyframe else 0) | (STILL if still else 0)
    head = struct.pack(">BqB", flags, pts_ns // 1000, len(tiles))
    rects = b"".join(TILE.pack(micro(t), *rect) for t, rect in tiles)
    return frame(VIDEO, head + rects + data)


def parse_video(payload):
    """(flags, pts in µs, [(time in µs, (x, y, w, h))], access unit): for tests and tools."""
    flags, pts, count = struct.unpack_from(">BqB", payload)
    at = struct.calcsize(">BqB")
    tiles = []
    for _ in range(count):
        t, *rect = TILE.unpack_from(payload, at)
        tiles.append((t, tuple(rect)))
        at += TILE.size
    return flags, pts, tiles, payload[at:]


def audio_frame(data, pts_ns):
    return frame(AUDIO, struct.pack(">q", pts_ns // 1000) + data)

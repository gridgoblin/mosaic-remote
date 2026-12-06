"""What the phone sees and does: the state of PROTOCOL.md, and its commands.

It works like the desktop where that fits a phone: a grid of parts playing in step; a
tile enlarged plays alone (the others wait), and the grid goes on from where it paused;
at the end of the parts, the next video; at the end of an enlarged part, the next part.

Everything here runs in the server's event loop. The stream (stream.py) does the work
with the pipelines, in its own thread.
"""

import asyncio
import base64
import os
from concurrent.futures import ThreadPoolExecutor

from .protocol import AUDIO_CHANNELS, AUDIO_CONFIG, AUDIO_RATE
from .stream import View

MAX_SIDE = 3  # a phone's screen is too small for more (DESIGN.md)
REPORT_EVERY = 1.0  # s between position updates while playing


class CommandError(Exception):
    """A command that can't be done, with the reason the phone shows."""


def number(msg, name, low=None, high=None, kind=float):
    value = msg.get(name)
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise CommandError(f"{name}: a number is needed")
    value = kind(value)
    if (low is not None and value < low) or (high is not None and value > high):
        raise CommandError(f"{name}: out of range")
    return value


class Controller:
    def __init__(self, library, markers, stream_factory, probe):
        """stream_factory(on_frame, on_end, on_audio) -> Stream; probe(path) -> VideoInfo
        (duration, fps)."""
        self.library = library
        self.markers = markers
        self.probe = probe
        self.loop = None
        # Probing and browsing wait on files: done here, off the event loop. An executor
        # of its own: asyncio's default one fails on Python 3.15's lazy imports.
        self.executor = ThreadPoolExecutor(4, thread_name_prefix="remote")
        self.session = None  # the phone connected, if any
        self.stream = stream_factory(self._frame, self._ended, self._audio)
        self.path = None
        self.info = None
        self.serial = 0
        self.grid_position = 0.0  # where the grid is, kept while a tile is enlarged
        self.state = {
            "folders": library.names(),
            "playlist": {"folder": None, "videos": [], "index": 0},
            "video": None,
            "grid": {"rows": 2, "cols": 2},
            "part": 0.0,
            "position": 0.0,
            "enlarged": None,
            "playing": False,
            "volume": 80,
            "muted": False,
            # The enlarged tile's sound: always AAC-LC, 48 kHz, stereo (PROTOCOL.md, "Sound").
            "audio": {"codec": "aac", "config": base64.b64encode(AUDIO_CONFIG).decode(),
                      "rate": AUDIO_RATE, "channels": AUDIO_CHANNELS},
            "markers": [],
            "tags": markers.tags() if markers else [],
        }
        self.sent = {}
        self.reporter = None

    def start(self, loop):
        self.loop = loop
        self.reporter = loop.create_task(self._report())

    # The phone

    def connected(self, session):
        """A phone came (or came back): the whole state, then the picture, paused."""
        self.session = session
        self.sent = {}
        self.state["tags"] = self.markers.tags() if self.markers else []
        if self.path is not None:
            self.state["markers"] = self.markers.markers(self.path) if self.markers else []
            self._show()
            self.stream.refresh()
        self.notify()

    def gone(self, session):
        """The phone went away: pause, and close the pipelines until it comes back."""
        if session is not self.session:
            return
        self.session = None
        if self.path is not None:
            self._update_position()
            self.state["playing"] = False
        self.stream.stop()

    def notify(self):
        """Sends what changed in the state since last time."""
        if self.session is None:
            return
        changed = {k: v for k, v in self.state.items() if self.sent.get(k, object()) != v}
        if changed:
            self.sent.update({k: _copy(v) for k, v in changed.items()})
            self.session.send_state(changed)

    def _frame(self, data, keyframe):
        """From the stream's thread: a video frame for the phone."""
        loop, session = self.loop, self.session
        if loop is not None and session is not None:
            loop.call_soon_threadsafe(session.send_video, data, keyframe)

    def _audio(self, data):
        """From an encoder's thread: a sound frame for the phone."""
        loop, session = self.loop, self.session
        if loop is not None and session is not None:
            loop.call_soon_threadsafe(session.send_audio, data)

    def _ended(self):
        if self.loop is not None:
            self.loop.call_soon_threadsafe(lambda: asyncio.ensure_future(self._at_end()))

    async def _at_end(self):
        if self.path is None or not self.state["playing"]:
            return
        enlarged = self.state["enlarged"]
        if enlarged is not None:
            self._enlarge((enlarged + 1) % self.parts, 0.0)  # the next part, from its start
        else:
            await self._step_video(1)
        self.notify()

    async def _report(self):
        """While playing, the position, now and then (the frames carry exact times)."""
        while True:
            await asyncio.sleep(REPORT_EVERY)
            if self.state["playing"] and self.session is not None:
                self._update_position()
                self.notify()

    def _update_position(self):
        position = self.stream.position()
        if position is not None:
            self.state["position"] = round(position, 3)

    # Commands

    async def command(self, msg):
        """The result of a command message, or CommandError."""
        cmd = msg.get("cmd")
        handler = getattr(self, f"cmd_{cmd}", None) if isinstance(cmd, str) else None
        if handler is None:
            raise CommandError(f"unknown command: {cmd}")
        result = await handler(msg)
        self.notify()
        return result

    async def cmd_browse(self, msg):
        from .library import NotAllowed

        try:
            return await self._blocking(self.library.browse, msg.get("folder"))
        except NotAllowed as error:
            raise CommandError(str(error)) from None

    async def cmd_open(self, msg):
        await self._open(msg.get("video"))

    async def cmd_next(self, _msg):
        await self._step_video(1)

    async def cmd_previous(self, _msg):
        await self._step_video(-1)

    async def cmd_play(self, _msg):
        self._need_video()
        self.state["playing"] = True
        self._show()

    async def cmd_pause(self, _msg):
        self._need_video()
        self._update_position()
        self.state["playing"] = False
        self._show()

    async def cmd_seek(self, msg):
        self._need_video()
        self._seek(number(msg, "position"))

    async def cmd_skip(self, msg):
        self._need_video()
        self._update_position()
        self._seek(self.state["position"] + number(msg, "seconds"))

    async def cmd_grid(self, msg):
        rows = number(msg, "rows", 1, MAX_SIDE, int)
        cols = number(msg, "cols", 1, MAX_SIDE, int)
        if self.path is None:
            self.state["grid"] = {"rows": rows, "cols": cols}
            return
        self._update_position()
        if self.state["enlarged"] is not None:
            self._shrink()
        fraction = self.state["position"] / self.state["part"] if self.state["part"] else 0.0
        self.state["grid"] = {"rows": rows, "cols": cols}
        self.state["part"] = self.info.duration / self.parts
        self._seek(fraction * self.state["part"])

    async def cmd_enlarge(self, msg):
        self._need_video()
        tile = number(msg, "tile", 0, self.parts - 1, int)
        self._update_position()
        if self.state["enlarged"] is None:
            self.grid_position = self.state["position"]
            self._enlarge(tile, self.grid_position)
        else:
            self._enlarge(tile, self.state["position"])

    async def cmd_shrink(self, _msg):
        self._need_video()
        if self.state["enlarged"] is not None:
            self._shrink()

    async def cmd_part(self, msg):
        self._need_video()
        step = number(msg, "step", -1, 1, int)
        enlarged = self.state["enlarged"]
        if enlarged is None:
            raise CommandError("no tile is enlarged")
        if not 0 <= enlarged + step < self.parts:
            raise CommandError("no part there")
        self._enlarge(enlarged + step, 0.0)

    async def cmd_volume(self, msg):
        self.state["volume"] = number(msg, "level", 0, 100, int)

    async def cmd_mute(self, msg):
        muted = msg.get("muted")
        if not isinstance(muted, bool):
            raise CommandError("muted: true or false")
        self.state["muted"] = muted

    async def cmd_frame(self, msg):
        """Paused, that exact frame of the video (Start's touch time)."""
        self._need_video()
        t = number(msg, "time", 0, self.info.duration)
        self.state["playing"] = False
        enlarged = self.state["enlarged"]
        tile = (
            enlarged if enlarged is not None else min(int(t // self.state["part"]), self.parts - 1)
        )
        self._seek(t - self.offset(tile))

    async def cmd_step(self, msg):
        """Paused, n frames on (or back) from the frame shown."""
        self._need_video()
        frames = number(msg, "frames", -10_000, 10_000, int)
        self._update_position()
        self.state["playing"] = False
        self._seek(self.state["position"] + frames / self.info.fps)

    async def cmd_marker_add(self, msg):
        self._need_video()
        return self._marker_change(
            self.markers.add, self.path, msg.get("start"), msg.get("end"), msg.get("tags", []))

    async def cmd_marker_edit(self, msg):
        self._need_video()
        changes = {k: msg[k] for k in ("start", "end", "tags") if k in msg}
        return self._marker_change(self.markers.edit, self.path, str(msg.get("marker")), changes)

    async def cmd_marker_delete(self, msg):
        self._need_video()
        self._marker_change(self.markers.delete, self.path, str(msg.get("marker")))

    def _marker_change(self, change, *args):
        """Does a change to the markers, then sends the video's markers and the tags."""
        if self.markers is None:
            raise CommandError("The markers can't be changed here.")
        try:
            result = change(*args)
        except ValueError as error:
            raise CommandError(str(error)) from None
        except OSError as error:
            raise CommandError(f"The markers couldn't be saved: {error.strerror}") from None
        self.state["markers"] = self.markers.markers(self.path)
        self.state["tags"] = self.markers.tags()
        self.notify()
        return result

    # The video and its parts

    @property
    def parts(self):
        grid = self.state["grid"]
        return grid["rows"] * grid["cols"]

    def offset(self, tile):
        return tile * self.state["part"]

    def _need_video(self):
        if self.path is None:
            raise CommandError("no video is open")

    async def _blocking(self, function, *args):
        return await asyncio.get_running_loop().run_in_executor(self.executor, function, *args)

    async def _open(self, video_id, playing=True):
        from .library import NotAllowed

        try:
            path = self.library.video(video_id)
            videos, index = self.library.playlist(video_id)
        except NotAllowed as error:
            raise CommandError(str(error)) from None
        try:
            info = await self._blocking(self.probe, path)
        except Exception as error:  # noqa: BLE001 — any file can be broken
            raise CommandError(f"can't be played: {error}") from None
        if not info.duration:
            raise CommandError("can't be played: no duration")
        self.path, self.info = path, info
        self.grid_position = 0.0
        folder = video_id.rpartition("/")[0]
        self.state.update({
            "playlist": {"folder": folder, "videos": videos, "index": index},
            "video": {"id": video_id, "name": os.path.basename(path),
                      "duration": round(info.duration, 3), "fps": round(info.fps, 3)},
            "part": info.duration / self.parts,
            "position": 0.0,
            "enlarged": None,
            "playing": playing,
            "markers": self.markers.markers(path) if self.markers else [],
        })  # fmt: skip
        self.serial += 1
        self._show()

    async def _step_video(self, step):
        playlist = self.state["playlist"]
        if not playlist["videos"]:
            raise CommandError("no playlist")
        videos = playlist["videos"]
        index = (playlist["index"] + step) % len(videos)
        await self._open(videos[index], playing=self.state["playing"] or step > 0)

    def _seek(self, position):
        last = max(self.state["part"] - 1 / max(self.info.fps, 1), 0.0)
        self.state["position"] = round(min(max(position, 0.0), last), 3)
        self.serial += 1
        self._show()

    def _enlarge(self, tile, position):
        self.state["enlarged"] = tile
        self.state["position"] = position
        self.serial += 1
        self._show()

    def _shrink(self):
        self.state["enlarged"] = None
        self.state["position"] = self.grid_position
        self.serial += 1
        self._show()

    def _show(self):
        """Tells the stream what to show now."""
        if self.path is None or self.session is None:
            return  # nothing to show, or no one to show it to: the pipelines rest
        enlarged = self.state["enlarged"]
        if enlarged is None:
            rows, cols = self.state["grid"]["rows"], self.state["grid"]["cols"]
            offsets = [self.offset(n) for n in range(self.parts)]
        else:
            rows = cols = 1
            offsets = [self.offset(enlarged)]
        self.stream.apply(View(
            self.path, self.info, rows, cols, offsets, self.state["part"],
            self.state["position"], self.state["playing"], self.serial,
        ))  # fmt: skip


def _copy(value):
    if isinstance(value, dict):
        return {k: _copy(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_copy(v) for v in value]
    return value

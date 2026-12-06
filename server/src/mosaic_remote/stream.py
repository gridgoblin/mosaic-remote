"""Drives the engine for the server: in a thread of its own, so the network never waits
for a pipeline, and the pipelines are only ever touched from that thread.

The controller says what should be shown (a View: the video, the grid, the stretches of
the video its tiles play, the position, playing or not), and the stream makes it so:
opening, seeking, playing, or reusing pipelines it has open. The grid stays open while
a tile is enlarged, so going back to it is quick. When the phone goes away, stop()
closes everything and the GPU rests.

Every frame goes out on one clock of the stream's own (pts going up by one frame each
time), whichever pipeline made it, and the first frame after a switch is a keyframe.
"""

import queue
import threading
import time
from dataclasses import dataclass, field

from .protocol import audio_frame, video_frame

FRAME_NS = 1_000_000_000 // 30
KEEP_OPEN = 2  # pipelines kept: the grid, and the enlarged tile


@dataclass
class View:
    path: str
    info: object  # engine.VideoInfo: duration, fps
    rows: int
    cols: int
    offsets: list
    part: float
    position: float
    playing: bool
    serial: int = 0  # changes when position was set (a seek), rather than played to
    exact: bool = True
    key: tuple = field(init=False)

    def __post_init__(self):
        self.key = (self.path, self.rows, self.cols, tuple(round(o, 6) for o in self.offsets))


class Stream:
    def __init__(self, on_frame, on_end, grid_factory=None, on_audio=None):
        """on_frame(bytes, keyframe): a video frame ready to send; on_end(): the part
        playing reached its end; on_audio(bytes): a sound frame ready to send (the
        enlarged tile's). Called from the stream's and the encoders' threads."""
        self.on_frame = on_frame
        self.on_end = on_end
        self.on_audio = on_audio
        self.clock_offset = {}  # grid → our pts minus its pts, from its last frame sent
        self.audio_next = 0  # where the sound sent so far ends, on our clock
        self.grid_factory = grid_factory  # engine.Grid unless given (tests)
        self.jobs = queue.Queue()
        self.grids = {}  # key → Grid, most recently used last
        self.active = None  # the Grid shown
        self.view = None
        self.serial = None
        self.out = 0  # frames sent
        self.waiting_key = False  # after a switch: drop frames until the new keyframe
        self.lock = threading.Lock()
        self.thread = threading.Thread(target=self._run, daemon=True, name="stream")
        self.thread.start()

    # From the server's thread

    def apply(self, view):
        self.jobs.put(("apply", view))

    def refresh(self):
        """A keyframe now (a phone connected), even when paused."""
        self.jobs.put(("refresh", None))

    def stop(self):
        """Closes every pipeline; the next apply() opens what it needs again."""
        self.jobs.put(("stop", None))

    def close(self):
        self.jobs.put(("close", None))
        self.thread.join(10)

    def position(self):
        """Where the shown pipeline is within its part, or None."""
        grid = self.active
        return None if grid is None else grid.position

    def wait_idle(self, timeout=10):
        """Waits until the jobs given so far are done (tests)."""
        done = threading.Event()
        self.jobs.put(("call", done.set))
        return done.wait(timeout)

    # In the stream's thread

    def _run(self):
        next_tick = None
        while True:
            playing = self.active is not None and self.active.playing
            timeout = None
            if playing:
                next_tick = next_tick or time.monotonic()
                timeout = max(next_tick - time.monotonic(), 0)
            else:
                next_tick = None
            try:
                kind, arg = self.jobs.get(timeout=timeout)
            except queue.Empty:
                kind, arg = "tick", None
            try:
                if kind == "close":
                    self._close_all()
                    return
                if kind == "tick":
                    next_tick += 1 / 30
                    if time.monotonic() - next_tick > 0.5:
                        next_tick = time.monotonic()  # far behind: don't race to catch up
                    self._tick()
                elif kind == "apply":
                    self._apply(arg)
                elif kind == "refresh":
                    if self.active is not None:
                        self.active.packer.keyframe()
                        if not self.active.playing:
                            self.active.tick()
                elif kind == "stop":
                    self._close_all()
                elif kind == "call":
                    arg()
            except Exception as error:  # noqa: BLE001 — a broken file must not kill the stream
                print(f"mosaic-remote: stream: {error}", flush=True)

    def _tick(self):
        grid = self.active
        if grid is None or not grid.playing:
            return
        grid.tick()
        if grid.ended:
            self.on_end()

    def _apply(self, view):
        grid = self.grids.pop(view.key, None)
        fresh = grid is None
        if fresh:
            grid = self._open(view)
        self.grids[view.key] = grid  # most recently used last
        while len(self.grids) > KEEP_OPEN:
            oldest = next(iter(self.grids))
            closing = self.grids.pop(oldest)
            self.clock_offset.pop(closing, None)
            closing.close()
        switched = grid is not self.active
        if self.active is not None and switched:
            self.active.playing = False
        with self.lock:
            self.active = grid
            if switched:
                self.waiting_key = True
        # Only a seek moves the picture: a view given again for another reason carries
        # the position as last reported, already behind a playing pipeline.
        moved = switched and abs(grid.position - view.position) > 0.001
        if not fresh and (view.serial != self.serial or moved):
            grid.seek(view.position)
        elif switched:
            grid.packer.keyframe()
        self.view, self.serial = view, view.serial
        grid.playing = view.playing
        if not view.playing:
            grid.tick()  # a still frame: what the seek, the switch or the pause shows

    def _open(self, view):
        factory = self.grid_factory
        if factory is None:
            from .engine import Grid

            factory = Grid
        grid = None

        def deliver(frame):
            self._deliver(grid, frame)

        def deliver_audio(data, pts):
            self._deliver_audio(grid, data, pts)

        sound = self.on_audio if self.on_audio is None else deliver_audio
        grid = factory(view.path, view.rows, view.cols, deliver, view.info, view.offsets, view.part,
                       sound)
        grid.loop = False
        grid.open(view.position)
        grid.packer.keyframe()
        return grid

    def _deliver(self, grid, frame):
        """From the encoder's thread: a frame of `grid`, sent if that grid is shown."""
        with self.lock:
            if grid is not self.active:
                return
            if self.waiting_key:
                if not frame.keyframe:
                    return
                self.waiting_key = False
            pts = self.out * FRAME_NS
            self.out += 1
            self.clock_offset[grid] = pts - frame.pts
        self.on_frame(
            video_frame(frame.data, pts, frame.tiles, frame.keyframe, frame.still), frame.keyframe
        )

    def _deliver_audio(self, grid, data, pts):
        """From the sound encoder's thread: put on our clock, beside the picture."""
        with self.lock:
            offset = self.clock_offset.get(grid)
            if grid is not self.active or self.waiting_key or offset is None:
                return
            pts = max(pts + offset, self.audio_next)
            self.audio_next = pts + 1024 * 1_000_000_000 // 48_000  # one AAC frame
        self.on_audio(audio_frame(data, pts))

    def _close_all(self):
        with self.lock:
            self.active = None
        for grid in self.grids.values():
            grid.close()
        self.grids.clear()
        self.clock_offset.clear()
        self.serial = None

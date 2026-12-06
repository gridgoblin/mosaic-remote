"""The engine: plays the parts of one video in step, and turns them into one encoded video.

Each tile has its own small pipeline, which decodes its part on the GPU and shrinks it
to the tile's size (Tile). The conductor (Grid) keeps one clock for all of them. For
every output frame, it takes from each tile the frame for that tile's point in the
video, and hands the set to the packer (Packer). The packer packs the tiles in one
1920x1080 frame and encodes it on the GPU.

The conductor decides which frame each tile shows, so a tile can seek on its own, and
every encoded frame comes out with the video time of each of its tiles. Those times
are what make markers precise on the phone (see PROTOCOL.md, "Video").
"""

import threading
import time
from dataclasses import dataclass

import gi

gi.require_version("Gst", "1.0")
gi.require_version("GstApp", "1.0")
gi.require_version("GstPbutils", "1.0")
gi.require_version("GstVideo", "1.0")
from gi.repository import Gst, GstApp, GstPbutils, GstVideo  # noqa: E402, F401 (GstApp: appsink and appsrc methods)

from .protocol import AUDIO_CHANNELS, AUDIO_RATE  # noqa: E402

Gst.init(None)

# The enlarged tile's sound, as the encoder takes it (see protocol.AUDIO_CONFIG).
# The channel mask (front left and right) is needed: without it the encoder refuses them.
RAW_AUDIO = ("audio/x-raw,format=S16LE,layout=interleaved,"
             f"rate={AUDIO_RATE},channels={AUDIO_CHANNELS},channel-mask=(bitmask)0x3")

FRAME_W, FRAME_H = 1920, 1080
FPS = 30
TICK = 1 / FPS
BITRATE = 10_000  # kbit/s


def make(factory, **props):
    """A GStreamer element, with its properties (enums by their nick, e.g. "p2")."""
    element = Gst.ElementFactory.make(factory)
    if element is None:
        raise RuntimeError(f"The GStreamer element {factory} is missing")
    for name, value in props.items():
        name = name.replace("_", "-")
        if isinstance(value, str):
            Gst.util_set_object_arg(element, name, value)
        else:
            element.set_property(name, value)
    return element


def tile_rects(rows, cols, width=FRAME_W, height=FRAME_H):
    """Where each tile sits in the frame, as (x, y, w, h), in tile order (rows first).
    Sizes are even, as NV12 needs."""
    w = width // cols // 2 * 2
    h = height // rows // 2 * 2
    return [(c * w, r * h, w, h) for r in range(rows) for c in range(cols)]


@dataclass
class VideoInfo:
    duration: float  # seconds
    fps: float


def probe(path):
    """The video's duration and frame rate."""
    info = GstPbutils.Discoverer.new(10 * Gst.SECOND).discover_uri(Gst.filename_to_uri(path))
    video = info.get_video_streams()
    fps = 0.0
    if video and video[0].get_framerate_denom():
        fps = video[0].get_framerate_num() / video[0].get_framerate_denom()
    return VideoInfo(info.get_duration() / Gst.SECOND, fps or 30.0)


def encoder():
    """NVENC tuned for a live picture: no B-frames, small buffers, a keyframe every 2 s
    (and on demand, after a seek), SPS and PPS before every keyframe."""
    return make(
        "nvh264enc",
        preset="p2",
        tune="ultra-low-latency",
        rc_mode="cbr",
        bitrate=BITRATE,
        gop_size=2 * FPS,
        bframes=0,
        zerolatency=True,
        repeat_sequence_header=True,
    )


def h264_output():
    """h264parse and the caps the phone wants: Annex B, one access unit per buffer."""
    parse = make("h264parse", config_interval=-1)
    caps = make("capsfilter", caps=Gst.Caps.from_string(
        "video/x-h264,stream-format=byte-stream,alignment=au"))
    return parse, caps


def frame_number(pts):
    """The output frame a time (ns, on the stream's clock) belongs to."""
    return round(pts * FPS / Gst.SECOND)


def buffer_bytes(buffer):
    return buffer.extract_dup(0, buffer.get_size())


class Tile:
    """One part of the video, decoded and shrunk to width x height (NV12, black bands
    around a video of another shape), read frame by frame. With sound, its sound is read
    too, as 48 kHz stereo (only the enlarged tile has sound)."""

    def __init__(self, path, width, height, sound=False):
        self.sound = sound
        self.audio_sink = None
        self.audio_next = None  # read, not yet due
        self.pipeline = Gst.Pipeline.new()
        source = make("filesrc", location=path)
        decode = make("decodebin3")
        self.convert = make("videoconvertscale", add_borders=True)
        caps = make("capsfilter", caps=Gst.Caps.from_string(
            f"video/x-raw,format=NV12,width={width},height={height},pixel-aspect-ratio=1/1"))
        self.sink = make("appsink", sync=False, max_buffers=2, drop=False)
        for element in (source, decode, self.convert, caps, self.sink):
            self.pipeline.add(element)
        source.link(decode)
        self.convert.link(caps)
        caps.link(self.sink)
        decode.connect("pad-added", self._pad_added)
        self._video_linked = False
        self.current = None  # (sample, video time) shown now
        self.next = None  # the one after it, already read

    def _pad_added(self, _decode, pad):
        caps = pad.get_current_caps() or pad.query_caps(None)
        if caps.get_structure(0).get_name().startswith("video/") and not self._video_linked:
            self._video_linked = True
            pad.link(self.convert.get_static_pad("sink"))
            return
        audio = caps.get_structure(0).get_name().startswith("audio/")
        if audio and self.sound and self.audio_sink is None:
            # Never full: the video's sink holds the pipeline back, not this one.
            elements = [make("audioconvert"), make("audioresample"),
                        make("capsfilter", caps=Gst.Caps.from_string(RAW_AUDIO)),
                        make("appsink", sync=False, max_buffers=0, drop=False)]
            for element in elements:
                self.pipeline.add(element)
            for a, b in zip(elements, elements[1:], strict=False):
                a.link(b)
            for element in elements:
                element.sync_state_with_parent()
            pad.link(elements[0].get_static_pad("sink"))
            self.audio_sink = elements[-1]
            return
        sink = make("fakesink", sync=False)  # the sound: only the enlarged tile plays it
        sink.set_property("async", False)
        self.pipeline.add(sink)
        sink.sync_state_with_parent()
        pad.link(sink.get_static_pad("sink"))

    def open(self, at):
        self.pipeline.set_state(Gst.State.PAUSED)
        self.pipeline.get_state(10 * Gst.SECOND)
        self.seek(at)
        self.pipeline.set_state(Gst.State.PLAYING)

    def seek(self, at):
        """Goes to video time `at`, exactly (the frame at or just after it)."""
        self.current = self.next = self.audio_next = None
        self.pipeline.seek_simple(
            Gst.Format.TIME, Gst.SeekFlags.FLUSH | Gst.SeekFlags.ACCURATE, int(at * Gst.SECOND))

    def close(self):
        self.pipeline.set_state(Gst.State.NULL)

    def _read(self, timeout):
        sample = self.sink.try_pull_sample(int(timeout * Gst.SECOND))
        if sample is None:
            return None  # the end of the file, or nothing in time: keep the last frame
        buffer = sample.get_buffer()
        at = sample.get_segment().to_stream_time(Gst.Format.TIME, buffer.pts)
        return sample, at / Gst.SECOND

    def audio_until(self, t):
        """The sound decoded so far that starts before video time t: [(buffer, its video
        time)], in order. A seek flushes what was decoded before it."""
        found = []
        while self.audio_sink is not None:
            if self.audio_next is None:
                sample = self.audio_sink.try_pull_sample(0)
                if sample is None:
                    break
                buffer = sample.get_buffer()
                at = sample.get_segment().to_stream_time(Gst.Format.TIME, buffer.pts)
                self.audio_next = (buffer, at / Gst.SECOND)
            if self.audio_next[1] >= t:
                break
            found.append(self.audio_next)
            self.audio_next = None
        return found

    def frame_at(self, t, timeout=5.0):
        """The frame to show at video time t: the last one that starts at or before t
        (the first one, just after a seek). Returns (sample, its video time), or None."""
        while True:
            if self.next is None:
                self.next = self._read(timeout)
                if self.next is None:
                    break
            if self.current is None or self.next[1] <= t + TICK / 2:
                self.current, self.next = self.next, None
            else:
                break
        return self.current


class Packer:
    """Packs the tiles' frames in one frame and encodes it:
    appsrc (one per tile) → compositor → NVENC → on_frame(data, pts, keyframe)."""

    def __init__(self, rects, on_frame):
        self.on_frame = on_frame
        self.pipeline = Gst.Pipeline.new()
        mixer = make("compositor", background="black")
        caps = make("capsfilter", caps=Gst.Caps.from_string(
            f"video/x-raw,format=NV12,width={FRAME_W},height={FRAME_H},framerate={FPS}/1"))
        self.encoder = encoder()
        parse, out_caps = h264_output()
        self.sink = make("appsink", sync=False, max_buffers=8, drop=False)
        for element in (mixer, caps, self.encoder, parse, out_caps, self.sink):
            self.pipeline.add(element)
        chain = (mixer, caps, self.encoder, parse, out_caps, self.sink)
        for a, b in zip(chain, chain[1:], strict=False):
            a.link(b)
        self.sources = []
        for x, y, w, h in rects:
            source = make(
                "appsrc", format="time", is_live=False, block=True, max_bytes=w * h * 3,
                caps=Gst.Caps.from_string(
                    f"video/x-raw,format=NV12,width={w},height={h},"
                    f"pixel-aspect-ratio=1/1,framerate={FPS}/1"))
            self.pipeline.add(source)
            pad = mixer.request_pad_simple("sink_%u")
            for name, value in (("xpos", x), ("ypos", y), ("width", w), ("height", h)):
                pad.set_property(name, value)
            source.get_static_pad("src").link(pad)
            self.sources.append(source)
        self.pipeline.set_state(Gst.State.PLAYING)
        self._reader = threading.Thread(target=self._read, daemon=True)
        self._reader.start()

    def push(self, samples, pts):
        """One output frame: each tile's sample, shown at pts (nanoseconds)."""
        for source, sample in zip(self.sources, samples, strict=True):
            buffer = sample.get_buffer().copy()  # shares the picture, takes our times
            buffer.pts = pts
            buffer.dts = Gst.CLOCK_TIME_NONE
            buffer.duration = Gst.SECOND // FPS
            source.emit("push-buffer", buffer)

    def keyframe(self):
        """The next frame will be a keyframe (after a seek: the phone starts clean)."""
        event = GstVideo.video_event_new_upstream_force_key_unit(Gst.CLOCK_TIME_NONE, True, 0)
        self.encoder.get_static_pad("src").send_event(event)

    def _read(self):
        while True:
            sample = self.sink.try_pull_sample(Gst.SECOND)
            if sample is None:
                if self.sink.is_eos():
                    return
                continue
            buffer = sample.get_buffer()
            keyframe = not buffer.has_flags(Gst.BufferFlags.DELTA_UNIT)
            # NVENC moves its timestamps an hour on (so that decoding times never go
            # below zero), and says so in its segment: the running time is ours again.
            pts = sample.get_segment().to_running_time(Gst.Format.TIME, buffer.pts)
            self.on_frame(buffer_bytes(buffer), pts, keyframe)

    def close(self):
        for source in self.sources:
            source.emit("end-of-stream")
        self._reader.join(5)
        self.pipeline.set_state(Gst.State.NULL)


class AudioEncoder:
    """The enlarged tile's sound to AAC-LC frames (raw, without ADTS headers):
    appsrc → AAC encoder → on_audio(data, pts in ns on the grid's clock)."""

    def __init__(self, on_audio):
        self.on_audio = on_audio
        self.pipeline = Gst.Pipeline.new()
        self.source = make("appsrc", format="time", is_live=False, block=False,
                           caps=Gst.Caps.from_string(RAW_AUDIO))
        try:
            aac = make("fdkaacenc", bitrate=128_000)
        except RuntimeError:
            aac = make("avenc_aac", bitrate=128_000)
        caps = make("capsfilter", caps=Gst.Caps.from_string(
            "audio/mpeg,mpegversion=4,stream-format=raw"))
        self.sink = make("appsink", sync=False, max_buffers=0, drop=False)
        chain = (self.source, aac, caps, self.sink)
        for element in chain:
            self.pipeline.add(element)
        for a, b in zip(chain, chain[1:], strict=False):
            a.link(b)
        self.pipeline.set_state(Gst.State.PLAYING)
        self.next_pts = 0  # where the sound pushed so far ends: never pushed backwards
        self._reader = threading.Thread(target=self._read, daemon=True)
        self._reader.start()

    def push(self, buffer, pts, discont=False):
        buffer = buffer.copy()
        pts = max(pts, self.next_pts)
        buffer.pts = pts
        buffer.dts = Gst.CLOCK_TIME_NONE
        if discont:
            buffer.set_flags(Gst.BufferFlags.DISCONT)
        if buffer.duration != Gst.CLOCK_TIME_NONE:
            self.next_pts = pts + buffer.duration
        self.source.emit("push-buffer", buffer)

    def _read(self):
        while True:
            sample = self.sink.try_pull_sample(Gst.SECOND)
            if sample is None:
                if self.sink.is_eos():
                    return
                continue
            buffer = sample.get_buffer()
            pts = sample.get_segment().to_running_time(Gst.Format.TIME, buffer.pts)
            self.on_audio(buffer_bytes(buffer), pts)

    def close(self):
        self.source.emit("end-of-stream")
        self._reader.join(5)
        self.pipeline.set_state(Gst.State.NULL)


@dataclass
class Frame:
    """One encoded frame, as the phone gets it."""

    data: bytes  # H.264 access unit, Annex B
    pts: int  # nanoseconds, on the stream's clock
    keyframe: bool
    tiles: list  # [(video time, (x, y, w, h))], in tile order
    still: bool = False  # made while paused: a seek or a frame step


class Grid:
    """The parts of one video in a rows x cols grid, played in step.

    position is the point within the parts, from 0 to `part` (like mosaic's time bar).
    Call tick() for each output frame, or run() to play in real time.

    offsets and part, when given, choose other stretches of the video than the parts
    of the grid: an enlarged tile is a 1x1 grid with its part's offset and length."""

    def __init__(self, path, rows, cols, on_frame, info=None, offsets=None,
                 part=None, on_audio=None):
        self.info = info or probe(path)
        self.parts = rows * cols
        self.part = part if part is not None else self.info.duration / self.parts
        if offsets is None:
            offsets = [n * self.part for n in range(self.parts)]
        self.offsets = offsets
        if len(self.offsets) != self.parts:
            raise ValueError("one offset per tile")
        self.rects = tile_rects(rows, cols)
        self.on_frame = on_frame
        # Sound only for an enlarged tile (a grid of one), when someone takes it.
        sound = on_audio is not None and self.parts == 1
        self.tiles = [Tile(path, w, h, sound) for _x, _y, w, h in self.rects]
        self.on_audio = on_audio
        self.audio = AudioEncoder(self._audio_encoded) if sound else None
        self._audio_discont = True
        self.position = 0.0
        self.playing = False
        self.loop = True  # at the end of the parts: from their start again, or stop (ended)
        self.ended = False
        self._pts = 0
        self._shown = {}  # pts → the tiles' video times, until the frame is encoded
        self._lock = threading.Lock()
        self.packer = Packer(self.rects, self._encoded)

    def offset(self, n):
        return self.offsets[n]

    def open(self, position=0.0):
        """Opens every tile at its point, in parallel (each waits for its decoder)."""
        self.position = position
        threads = [threading.Thread(target=tile.open, args=(self.offset(n) + position,))
                   for n, tile in enumerate(self.tiles)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

    def seek(self, position):
        self.ended = False
        # The part's own last frame at most: the next part's start is the end of the
        # file for the last tile, where there is no frame to show.
        last = max(self.part - 1 / self.info.fps, 0.0)
        self.position = min(max(position, 0.0), last)
        for n, tile in enumerate(self.tiles):
            tile.seek(self.offset(n) + self.position)
        self._audio_discont = True
        self.packer.keyframe()

    def tick(self):
        """Makes one output frame, then moves on by one frame if playing."""
        frames = [tile.frame_at(self.offset(n) + self.position)
                  for n, tile in enumerate(self.tiles)]
        if any(frame is None for frame in frames):
            return False
        with self._lock:
            times = [at for _sample, at in frames]
            self._shown[frame_number(self._pts)] = (times, not self.playing)
        self.packer.push([sample for sample, _at in frames], self._pts)
        if self.audio is not None and self.playing:
            self._push_audio()
        self._pts += Gst.SECOND // FPS
        if self.playing:
            self.position += TICK
            if self.position >= self.part - TICK / 2:
                if self.loop:
                    self.position = 0.0
                    self.seek(0.0)
                else:
                    self.position = max(self.part - TICK, 0.0)
                    self.playing = False
                    self.ended = True  # the server goes on to the next video or part
        return True

    def run(self, seconds, paced=True):
        """Plays for `seconds` of output (real time when paced). Returns the frames made
        and the ticks that started late."""
        self.playing = True
        start, made, late = time.monotonic(), 0, 0
        while made < seconds * FPS:
            if paced:
                due = start + made * TICK
                wait = due - time.monotonic()
                if wait > 0:
                    time.sleep(wait)
                elif wait < -TICK:
                    late += 1
            if not self.tick():
                break
            made += 1
        self.playing = False
        return made, late

    def _push_audio(self):
        """The sound of this frame's time, on the same clock as the picture."""
        now = self.offset(0) + self.position
        for buffer, at in self.tiles[0].audio_until(now + TICK):
            if at < now - 0.25:
                continue  # left from a pause: too late to be heard with this picture
            self.audio.push(buffer, max(self._pts + int((at - now) * Gst.SECOND), 0),
                            self._audio_discont)
            self._audio_discont = False

    def _audio_encoded(self, data, pts):
        if self.on_audio is not None:
            self.on_audio(data, pts)

    def _encoded(self, data, pts, keyframe):
        with self._lock:
            # The compositor puts its frames on its own grid of times, a nanosecond or
            # so from ours: frames are matched by their number.
            times, still = self._shown.pop(frame_number(pts), (None, False))
        tiles = list(zip(times or [], self.rects, strict=False))
        self.on_frame(Frame(data, pts, keyframe, tiles, still))

    def close(self):
        self.packer.close()
        if self.audio is not None:
            self.audio.close()
        for tile in self.tiles:
            tile.close()

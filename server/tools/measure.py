"""Measures the grid engine on a video: python tools/measure.py VIDEO [ROWSxCOLS] [OUT_DIR]

Prints how long the grid takes to open and to seek, how fast it can go, what playing in
real time costs, and how exactly each tile shows its point. It also writes the stream
(grid.h264) and one frame after a seek (after-seek.png, through ffmpeg), so the tiles
can be checked by eye: with a video that shows its own clock, tile n shows n x part + t.
"""

import os
import random
import resource
import subprocess
import sys
import threading
import time

from mosaic_remote.engine import FPS, Grid, probe


def cpu():
    usage = resource.getrusage(resource.RUSAGE_SELF)
    return usage.ru_utime + usage.ru_stime


class Collector:
    def __init__(self):
        self.frames = []
        self.arrived = threading.Condition()

    def __call__(self, frame):
        with self.arrived:
            self.frames.append((time.monotonic(), frame))
            self.arrived.notify_all()

    def mark(self):
        return len(self.frames)

    def wait_for(self, test, since, timeout=10):
        """The arrival time of the first frame from index `since` on that passes test."""
        start = since
        deadline = time.monotonic() + timeout
        with self.arrived:
            while True:
                for at, frame in self.frames[start:]:
                    if test(frame):
                        return at, frame
                start = len(self.frames)
                left = deadline - time.monotonic()
                if left <= 0 or not self.arrived.wait(left):
                    return None, None


def main():
    path = sys.argv[1]
    rows, cols = (int(n) for n in (sys.argv[2] if len(sys.argv) > 2 else "3x3").split("x"))
    out = sys.argv[3] if len(sys.argv) > 3 else "."
    info = probe(path)
    frame_time = 1 / info.fps
    print(f"video: {info.duration:.1f} s at {info.fps:.3f} fps; grid {rows}x{cols}")

    got = Collector()
    started = time.monotonic()
    grid = Grid(path, rows, cols, got, info)
    grid.open(0.0)
    grid.tick()
    at, _ = got.wait_for(lambda f: True, 0)
    print(f"open: first encoded frame after {at - started:.2f} s")

    def landed(position):
        """A frame where every tile shows its own point, to within one source frame."""
        def test(frame):
            return len(frame.tiles) == grid.parts and all(
                abs(t - (grid.offset(n) + position)) <= frame_time * 1.01
                for n, (t, _rect) in enumerate(frame.tiles))
        return test

    # As fast as possible: the headroom over real time.
    c0, w0 = cpu(), time.monotonic()
    made, _ = grid.run(10, paced=False)
    wall = time.monotonic() - w0
    print(f"unpaced: {made} frames in {wall:.2f} s = {made / wall / FPS:.2f}x real time, "
          f"{(cpu() - c0) / wall:.1f} cores")

    # In real time: the cost of playing, and whether it keeps up.
    c0, w0 = cpu(), time.monotonic()
    made, late = grid.run(10)
    wall = time.monotonic() - w0
    print(f"real time: {made} frames in {wall:.2f} s, {late} late, "
          f"{(cpu() - c0) / wall * 100:.0f}% of one core")

    # Every tile shows its own point: the worst gap over the frames encoded so far.
    worst = 0.0
    for _at, frame in got.frames[-made:]:
        times = [t for t, _rect in frame.tiles]
        base = times[0]
        worst = max(worst, *(abs(t - grid.offset(n) - base) for n, t in enumerate(times)))
    print(f"in step: tiles differ by at most {worst * 1000:.1f} ms "
          f"(one source frame is {frame_time * 1000:.1f} ms)")

    # Seeks, paused like the phone's time bar while dragging: until every tile has landed.
    delays = []
    rng = random.Random(1)
    for _ in range(8):
        position = round(rng.uniform(0, grid.part - 1), 3)
        mark = got.mark()
        t0 = time.monotonic()
        grid.seek(position)
        grid.tick()
        at, frame = got.wait_for(landed(position), mark)
        if at is None:
            print(f"seek to {position}: the tiles didn't land")
            continue
        delays.append(at - t0)
        if not frame.keyframe:
            print(f"seek to {position}: landed on a frame that isn't a keyframe")
    if delays:
        print(f"seek: every tile landed after {min(delays) * 1000:.0f}–{max(delays) * 1000:.0f} ms "
              f"(median {sorted(delays)[len(delays) // 2] * 1000:.0f} ms)")

    # The picture: a seek to a known point, then one second of play, written out.
    position = round(min(12.5, grid.part * 0.6), 3)
    first = got.mark()
    grid.seek(position)
    grid.tick()
    got.wait_for(landed(position), first)
    grid.run(1)
    time.sleep(0.5)
    grid.close()
    stream = os.path.join(out, "grid.h264")
    with open(stream, "wb") as f:
        for _at, frame in got.frames[first:]:
            f.write(frame.data)
    png = os.path.join(out, "after-seek.png")
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", stream,
                    "-frames:v", "1", "-update", "1", png], check=True)
    print(f"wrote {stream} and {png}: tile n should show {position} s + n x {grid.part:.3f} s")
    for n, (t, rect) in enumerate(got.frames[first][1].tiles):
        print(f"  tile {n} at {rect}: {t:.3f} s (expected {grid.offset(n) + position:.3f})")


if __name__ == "__main__":
    main()
    sys.stdout.flush()
    os._exit(0)  # GStreamer's threads would keep the process alive

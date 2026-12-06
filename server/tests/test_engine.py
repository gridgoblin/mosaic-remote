"""The whole server with the real engine: decoding on the GPU, the grid composed and
encoded, sent over TLS to the test phone. Skipped without NVIDIA's GStreamer elements."""

import asyncio
import json
import subprocess

import pytest
from client import Client

gi = pytest.importorskip("gi")
gi.require_version("Gst", "1.0")
from gi.repository import Gst  # noqa: E402

Gst.init(None)
if not all(Gst.ElementFactory.find(name) for name in ("nvh264enc", "nvh264dec")):
    pytest.skip("needs NVIDIA's GStreamer elements", allow_module_level=True)

from mosaic_remote import certs  # noqa: E402
from mosaic_remote.controller import Controller  # noqa: E402
from mosaic_remote.devices import Devices  # noqa: E402
from mosaic_remote.engine import probe  # noqa: E402
from mosaic_remote.library import Library  # noqa: E402
from mosaic_remote.markers import MarkerBook  # noqa: E402
from mosaic_remote.server import Server  # noqa: E402
from mosaic_remote.stream import Stream  # noqa: E402

FRAME = 1 / 30


@pytest.fixture(scope="module")
def clip(tmp_path_factory):
    folder = tmp_path_factory.mktemp("videos")
    path = folder / "clip.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi",
         "-i", "testsrc2=size=640x360:rate=30:duration=90",
         "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100:duration=90",
         "-c:v", "libx264", "-preset", "ultrafast", "-g", "30", "-bf", "0",
         "-pix_fmt", "yuv420p", "-c:a", "aac", "-ac", "1", str(path)],
        check=True,
    )  # fmt: skip
    return folder


def decodes(data):
    """Whether ffmpeg decodes this H.264 without errors: the number of frames."""
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-f", "h264", "-count_frames",
         "-show_entries", "stream=nb_read_frames", "-of", "json", "-"],
        input=data, capture_output=True, check=True,
    )  # fmt: skip
    return int(json.loads(out.stdout)["streams"][0]["nb_read_frames"])


def decodes_aac(frames):
    """Whether ffmpeg decodes these raw AAC-LC frames (48 kHz stereo, wrapped in ADTS
    headers here): the number of frames."""
    adts = b""
    for data in frames:
        size = len(data) + 7
        # ADTS: sync, MPEG-4, no CRC; LC (1), 48 kHz (3), 2 channels; the frame's size.
        header = bytes([0xFF, 0xF1, (1 << 6) | (3 << 2), (2 << 6) | (size >> 11),
                        (size >> 3) & 0xFF, ((size & 7) << 5) | 0x1F, 0xFC])
        adts += header + data
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-f", "aac", "-count_frames",
         "-show_entries", "stream=nb_read_frames", "-of", "json", "-"],
        input=adts, capture_output=True, check=True,
    )  # fmt: skip
    return int(json.loads(out.stdout)["streams"][0]["nb_read_frames"])


def test_the_phone_gets_the_grid_and_the_enlarged_tile(clip, tmp_path):
    async def go():
        markers = MarkerBook(str(tmp_path / "markers.json"))
        library = Library([str(clip)], markers, str(tmp_path / "durations.json"))
        streams = []

        def stream(on_frame, on_end, on_audio):
            streams.append(Stream(on_frame, on_end, on_audio=on_audio))
            return streams[-1]

        controller = Controller(library, markers, stream, probe)
        devices = Devices(str(tmp_path / "devices.json"))
        cert, key = certs.ensure(str(tmp_path / "remote"))
        server = Server(controller, devices, certs.server_context(cert, key))
        port = await server.start("127.0.0.1", 0)
        phone = await Client().connect(port, certs.fingerprint(cert))
        assert "secret" in await phone.hello(token=devices.new_token())

        async def frames_where(test, timeout=15):
            start = len(phone.videos)
            await phone.until(lambda: any(test(v) for v in phone.videos[start:]), timeout)
            return next(v for v in phone.videos[start:] if test(v))

        def times(video):
            return [t / 1e6 for t, _rect in video[2]]

        try:
            await phone.ok("grid", rows=3, cols=3)
            await phone.ok("open", video="0/clip.mp4")
            first = await frames_where(lambda v: True)
            assert first[0] & 1  # a keyframe to start with
            await phone.ok("pause")
            await phone.ok("seek", position=5.0)
            still = await frames_where(
                lambda v: v[0] & 2 and len(v[2]) == 9 and abs(times(v)[0] - 5.0) < FRAME
            )
            assert times(still) == pytest.approx([5.0 + 10 * n for n in range(9)], abs=FRAME)
            assert still[2][4][1] == (640, 360, 640, 360)  # tile 4 in the middle

            await phone.ok("enlarge", tile=4)
            big = await frames_where(lambda v: len(v[2]) == 1)
            assert big[0] & 1 and times(big)[0] == pytest.approx(45.0, abs=FRAME)
            assert big[2][0][1] == (0, 0, 1920, 1080)
            assert phone.audios == []  # the grid is silent
            assert phone.state["audio"]["config"] == "EZA="
            await phone.ok("play")
            await asyncio.sleep(1.5)
            heard = list(phone.audios)
            await phone.ok("shrink")
            back = await frames_where(lambda v: len(v[2]) == 9)
            assert back[0] & 1 and times(back)[0] == pytest.approx(
                5.0, abs=FRAME
            )  # where the grid was

            pts = [v[1] for v in phone.videos]
            assert pts == sorted(pts) and len(set(pts)) == len(pts)  # one clock, going up
            stream_bytes = b"".join(v[3] for v in phone.videos)
            assert decodes(stream_bytes) >= len(phone.videos) - 2

            # The enlarged tile's sound: about a second of AAC, on the picture's clock.
            assert len(heard) > 25
            audio_pts = [p for p, _data in heard]
            assert audio_pts == sorted(audio_pts)
            video_pts = [v[1] for v in phone.videos if len(v[2]) == 1]
            assert video_pts[0] - 500_000 < audio_pts[0] < video_pts[-1] + 500_000
            assert decodes_aac([data for _p, data in heard]) >= len(heard) - 2

            phone.close()
            await phone.closed.wait()
            for _ in range(50):  # pipelines closed: the GPU rests
                if streams[0].wait_idle() and not streams[0].grids:
                    break
                await asyncio.sleep(0.1)
            assert not streams[0].grids
        finally:
            await server.close()
            for s in streams:
                s.close()

    asyncio.run(go())

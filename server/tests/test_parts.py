"""The server's parts on their own: the wire format, pairing, browsing, markers."""

import asyncio
import json
import os
import stat
import time

import pytest

from mosaic_remote import certs
from mosaic_remote.devices import Devices
from mosaic_remote.library import Library, NotAllowed
from mosaic_remote.markers import MarkerBook
from mosaic_remote.protocol import (
    MAX_PAYLOAD,
    PING,
    ProtocolError,
    frame,
    parse_video,
    read_frame,
    video_frame,
)  # fmt: skip


def read(data):
    async def go():
        reader = asyncio.StreamReader()
        reader.feed_data(data)
        reader.feed_eof()
        return await read_frame(reader)

    return asyncio.run(go())


def test_frames_go_through_whole():
    assert read(frame(PING, b"12345678")) == (PING, b"12345678")
    with pytest.raises(ProtocolError):
        read(bytes([PING]) + (MAX_PAYLOAD + 1).to_bytes(4, "big"))


def test_a_video_frame_says_where_each_tile_is_and_what_it_shows():
    tiles = [(1.5, (0, 0, 640, 360)), (31.5, (640, 0, 640, 360))]
    kind, payload = read(video_frame(b"\0\0\0\1data", 33_333_333, tiles, keyframe=True, still=True))
    flags, pts, got, data = parse_video(payload)
    assert (flags, pts, data) == (0b11, 33_333, b"\0\0\0\1data")
    assert got == [(1_500_000, (0, 0, 640, 360)), (31_500_000, (640, 0, 640, 360))]


def test_a_pairing_code_works_once_and_not_for_long(tmp_path):
    now = [0.0]
    devices = Devices(str(tmp_path / "devices.json"), clock=lambda: now[0])
    token = devices.new_token()
    secret = devices.pair(token, "phone-1", "My phone")
    assert secret and devices.allowed("phone-1", secret)
    assert devices.pair(token, "phone-2", "Another") is None  # used
    late = devices.new_token()
    now[0] += 301
    assert devices.pair(late, "phone-2", "Another") is None  # expired
    assert not devices.allowed("phone-1", "wrong") and not devices.allowed("phone-9", secret)


def test_only_a_hash_of_the_secret_is_kept(tmp_path):
    path = tmp_path / "devices.json"
    devices = Devices(str(path))
    secret = devices.pair(devices.new_token(), "phone-1", "My phone")
    text = path.read_text()
    assert secret not in text and "My phone" in text
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert Devices(str(path)).allowed("phone-1", secret)  # remembered
    Devices(str(path)).remove("phone-1")
    assert not Devices(str(path)).allowed("phone-1", secret)


def test_the_certificate_is_made_once(tmp_path):
    cert, key = certs.ensure(str(tmp_path / "remote"))
    assert stat.S_IMODE(os.stat(key).st_mode) == 0o600
    fingerprint = certs.fingerprint(cert)
    assert len(fingerprint) == 64
    assert certs.ensure(str(tmp_path / "remote")) == (cert, key)
    assert certs.fingerprint(cert) == fingerprint


@pytest.fixture
def library(tmp_path):
    videos = tmp_path / "Videos"
    for name in ("Show/Episode 10.mkv", "Show/Episode 2.mkv", "Show/notes.txt", "film.mp4",
                 "Show/Season 2/a.mp4", ".hidden/x.mkv"):  # fmt: skip
        (videos / name).parent.mkdir(parents=True, exist_ok=True)
        (videos / name).write_bytes(b"")
    secret = tmp_path / "Private"
    secret.mkdir()
    (secret / "private.mkv").write_bytes(b"")
    (videos / "escape").symlink_to(secret)
    markers = tmp_path / "markers.json"
    markers.write_text(
        json.dumps(
            {
                "videos": {
                    str(videos / "film.mp4"): {
                        "oshash": "0",
                        "markers": [{"start": 1.0, "end": 2.0, "tags": ["intro"]}],
                    }
                }
            }
        )
    )
    return Library([str(videos)], MarkerBook(str(markers)), str(tmp_path / "durations.json"))


def test_browsing_lists_folders_then_videos_in_name_order(library):
    assert library.browse() == {"folders": ["0"], "videos": []}
    root = library.browse("0")
    assert root["folders"] == ["0/Show"]  # hidden folders and links out are left out
    assert root["videos"] == [
        {"id": "0/film.mp4", "name": "film.mp4", "duration": None, "markers": 1}
    ]
    show = library.browse("0/Show")
    assert show["folders"] == ["0/Show/Season 2"]
    assert [v["name"] for v in show["videos"]] == ["Episode 2.mkv", "Episode 10.mkv"]
    assert library.playlist("0/Show/Episode 10.mkv") == (
        ["0/Show/Episode 2.mkv", "0/Show/Episode 10.mkv"],
        1,
    )


@pytest.mark.parametrize(
    "bad",
    [
        "1",
        "0/../Private/private.mkv",
        "0/escape/private.mkv",
        "/etc/passwd",
        "0//film.mp4",
        "0/./film.mp4",
        "0/nothing.mkv",
        "x/film.mp4",
        "",
        None,
        3,
    ],
)
def test_nothing_outside_the_chosen_folders(library, bad):
    with pytest.raises(NotAllowed):
        library.video(bad)


def test_a_folder_is_not_a_video_and_a_video_not_a_folder(library):
    with pytest.raises(NotAllowed):
        library.video("0/Show")
    with pytest.raises(NotAllowed):
        library.browse("0/film.mp4")


def test_durations_are_measured_once(tmp_path):
    import subprocess

    video = tmp_path / "v" / "clip.mp4"
    video.parent.mkdir()
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi",
                    "-i", "testsrc2=size=64x36:rate=10:duration=3",
                    "-pix_fmt", "yuv420p", str(video)], check=True)  # fmt: skip
    library = Library([str(video.parent)], None, str(tmp_path / "durations.json"))
    assert library.browse("0")["videos"][0]["duration"] == pytest.approx(3.0, abs=0.1)
    assert str(video) in json.loads((tmp_path / "durations.json").read_text())


def test_markers_are_read_never_written(tmp_path):
    path = tmp_path / "markers.json"
    data = {
        "videos": {
            "/v.mkv": {
                "oshash": "0",
                "markers": [
                    {"start": 5.0, "end": None, "tags": ["b"]},
                    {"start": 1.0, "end": 3.0, "tags": ["a", "b"]},
                ],
            }
        },
        "tags": ["spare"],
    }
    path.write_text(json.dumps(data))
    before = path.stat().st_mtime_ns
    book = MarkerBook(str(path))
    found = book.markers("/v.mkv")
    assert [m["start"] for m in found] == [5.0, 1.0]
    assert found[0]["id"] == MarkerBook(str(path)).markers("/v.mkv")[0]["id"]  # stable
    assert book.tags() == ["b", "a", "spare"]
    assert book.markers("/other.mkv") == []
    time.sleep(0.01)
    data["videos"]["/v.mkv"]["markers"].pop()
    path.write_text(json.dumps(data))
    assert len(book.markers("/v.mkv")) == 1  # read again once changed
    assert path.read_text() == json.dumps(data)  # never written by the server
    assert path.stat().st_mtime_ns != before

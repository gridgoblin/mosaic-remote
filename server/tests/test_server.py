"""The server over the network, with a fake stream: pairing, state, commands, and the
phone going away."""

import asyncio
import json

import pytest
from client import Client
from fakes import FakeStream, Info

from mosaic_remote import certs
from mosaic_remote.controller import Controller
from mosaic_remote.devices import Devices
from mosaic_remote.library import Library
from mosaic_remote.markers import MarkerBook
from mosaic_remote.server import Server


class Setup:
    def __init__(self, tmp_path, ping_timeout=5.0):
        videos = tmp_path / "Videos"
        (videos / "Show").mkdir(parents=True)
        for name in ("Show/Episode 1.mkv", "Show/Episode 2.mkv", "film.mp4"):
            (videos / name).write_bytes(b"")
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
        book = MarkerBook(str(markers))
        self.library = Library([str(videos)], book, str(tmp_path / "durations.json"))
        self.streams = []

        def stream(on_frame, on_end, on_audio):
            s = FakeStream(on_frame, on_end, on_audio)
            self.streams.append(s)
            return s

        info = Info()  # made here: a lazy import can't be resolved on the probing thread
        self.controller = Controller(self.library, book, stream, lambda path: info)
        self.devices = Devices(str(tmp_path / "devices.json"))
        cert, key = certs.ensure(str(tmp_path / "remote"))
        self.fingerprint = certs.fingerprint(cert)
        self.server = Server(
            self.controller, self.devices, certs.server_context(cert, key), ping_timeout
        )

    @property
    def stream(self):
        return self.streams[0]

    async def start(self):
        self.port = await self.server.start("127.0.0.1", 0)
        return self

    async def phone(self, device="phone-1"):
        """A paired phone, connected."""
        client = await Client().connect(self.port, self.fingerprint)
        if not hasattr(self, "secrets"):
            self.secrets = {}
        if device not in self.secrets:
            welcome = await client.hello(device=device, token=self.devices.new_token())
            self.secrets[device] = welcome["secret"]
        else:
            welcome = await client.hello(device=device, secret=self.secrets[device])
        assert "error" not in welcome, welcome
        await client.until(lambda: "folders" in client.state)
        return client


def run(test, ping_timeout=5.0):
    def wrapper(tmp_path):
        async def go():
            setup = await Setup(tmp_path, ping_timeout).start()
            try:
                await test(setup)
            finally:
                await setup.server.close()

        asyncio.run(go())

    wrapper.__name__ = test.__name__
    return wrapper


@run
async def test_pairing_then_coming_back_with_the_secret(s):
    token = s.devices.new_token()
    phone = await Client().connect(s.port, s.fingerprint)
    welcome = await phone.hello(token=token)
    assert welcome["protocol"] == 1 and welcome["secret"]
    phone.close()
    again = await Client().connect(s.port, s.fingerprint)
    assert "error" in await again.hello(device="phone-2", token=token)  # used once already
    back = await Client().connect(s.port, s.fingerprint)
    welcome = await back.hello(secret=welcome["secret"])
    assert "error" not in welcome and "secret" not in welcome
    await back.until(lambda: back.state.get("folders") == ["Videos"])


@run
async def test_strangers_are_refused(s):
    for fields in (
        {"secret": "guess"},
        {"token": "guess"},
        {"protocol": 2, "token": s.devices.new_token()},
    ):
        phone = await Client().connect(s.port, s.fingerprint)
        welcome = await phone.hello(**fields)
        assert "error" in welcome
        await asyncio.wait_for(phone.reader.read(), 5)  # then it closes the connection


@run
async def test_the_first_state_is_whole(s):
    phone = await s.phone()
    state = phone.states[0]
    assert {
        "folders",
        "playlist",
        "video",
        "grid",
        "part",
        "position",
        "enlarged",
        "playing",
        "volume",
        "muted",
        "audio",
        "markers",
        "tags",
    } <= set(state)
    assert state["tags"] == ["intro"] and state["video"] is None


@run
async def test_browsing_and_opening(s):
    phone = await s.phone()
    assert await phone.ok("browse") == {"folders": ["0"], "videos": []}
    root = await phone.ok("browse", folder="0")
    assert root["folders"] == ["0/Show"] and root["videos"][0]["markers"] == 1
    error = await phone.cmd("browse", folder="0/../..")
    assert not error["ok"]
    await phone.ok("open", video="0/Show/Episode 2.mkv")
    await phone.until(lambda: phone.state["video"] is not None)
    assert phone.state["video"]["name"] == "Episode 2.mkv" and phone.state["playing"]
    assert phone.state["playlist"] == {
        "folder": "0/Show",
        "videos": ["0/Show/Episode 1.mkv", "0/Show/Episode 2.mkv"],
        "index": 1,
    }
    assert phone.state["part"] == pytest.approx(90 / 4)  # 2x2 to start with
    view = s.stream.view
    assert (view.rows, view.cols, view.playing) == (2, 2, True)
    assert view.offsets == pytest.approx([0, 22.5, 45, 67.5])
    await phone.until(lambda: phone.videos)
    flags, _pts, tiles, data = phone.videos[-1]
    assert len(tiles) == 4 and data.startswith(b"\0\0\0\1")
    await phone.ok("next")
    await phone.until(lambda: phone.state["playlist"]["index"] == 0)  # after the last, the first


@run
async def test_playing_seeking_and_the_grid(s):
    phone = await s.phone()
    await phone.ok("open", video="0/film.mp4")
    await phone.until(
        lambda: phone.state["markers"] and phone.state["markers"][0]["tags"] == ["intro"]
    )
    await phone.ok("pause")
    await phone.until(lambda: phone.state["playing"] is False)
    await phone.ok("seek", position=10.0, exact=True)
    await phone.until(lambda: phone.state["position"] == 10.0)
    assert s.stream.view.position == 10.0 and not s.stream.view.playing
    await phone.ok("seek", position=1000)
    await phone.until(lambda: phone.state["position"] < 22.5)  # within the part
    await phone.ok("seek", position=11.25)
    await phone.ok("grid", rows=3, cols=3)
    await phone.until(lambda: phone.state["grid"] == {"rows": 3, "cols": 3})
    assert phone.state["position"] == pytest.approx(5.0)  # halfway stays halfway
    assert not (await phone.cmd("grid", rows=4, cols=3))["ok"]  # a phone takes 3x3 at most
    await phone.ok("skip", seconds=-10)
    await phone.until(lambda: phone.state["position"] == 0.0)
    await phone.ok("volume", level=30)
    await phone.ok("mute", muted=True)
    await phone.until(lambda: phone.state["volume"] == 30 and phone.state["muted"])
    assert not (await phone.cmd("volume", level=101))["ok"]
    assert not (await phone.cmd("nonsense"))["ok"]


@run
async def test_enlarging_a_tile_and_coming_back(s):
    phone = await s.phone()
    await phone.ok("open", video="0/film.mp4")
    await phone.ok("seek", position=4.0)
    await phone.ok("enlarge", tile=2)
    await phone.until(lambda: phone.state["enlarged"] == 2)
    view = s.stream.view
    assert (view.rows, view.cols, view.offsets) == (1, 1, [45.0]) and view.position == 4.0
    await phone.ok("seek", position=8.0)  # the enlarged tile's own time bar
    await phone.ok("part", step=1)
    await phone.until(lambda: phone.state["enlarged"] == 3 and phone.state["position"] == 0.0)
    assert not (await phone.cmd("part", step=1))["ok"]  # no part after the last
    await phone.ok("shrink")
    await phone.until(lambda: phone.state["enlarged"] is None)
    assert phone.state["position"] == 4.0  # the grid goes on from where it was
    assert len(s.stream.view.offsets) == 4


@run
async def test_frames_and_steps_for_precise_markers(s):
    phone = await s.phone()
    await phone.ok("open", video="0/film.mp4")
    await phone.ok("enlarge", tile=1)
    await phone.ok("frame", time=30.0)  # video time: 7.5 s into part 1 (from 22.5)
    await phone.until(lambda: not phone.state["playing"] and phone.state["position"] == 7.5)
    await phone.ok("step", frames=3)
    await phone.until(lambda: phone.state["position"] == pytest.approx(7.6))
    assert phone.videos[-1][0] & 0b10  # a still frame


@run
async def test_adding_editing_and_deleting_markers(s):
    phone = await s.phone()
    await phone.ok("open", video="0/film.mp4")
    await phone.until(lambda: len(phone.state["markers"]) == 1)
    added = (await phone.ok("marker_add", start=5.0, end=None, tags=["kiss", " Kiss", "night out"]))
    assert added["tags"] == ["kiss", "night out"] and added["end"] is None and added["id"]
    await phone.until(lambda: len(phone.state["markers"]) == 2)
    assert "night out" in phone.state["tags"]
    edited = await phone.ok("marker_edit", marker=added["id"], end=9.5)
    assert edited == {**added, "end": 9.5}  # the same id
    for bad in ({"start": 3.0, "end": 2.0, "tags": ["a"]}, {"start": -1, "tags": ["a"]},
                {"start": 1.0, "tags": []}, {"start": "x", "tags": ["a"]}):
        reply = await phone.cmd("marker_add", **bad)
        assert not reply["ok"] and reply["error"].endswith(".")
    assert not (await phone.cmd("marker_delete", marker="nope"))["ok"]
    await phone.ok("marker_delete", marker=added["id"])
    await phone.until(lambda: len(phone.state["markers"]) == 1)
    with open(s.controller.markers.store.path) as f:
        saved = json.load(f)  # saved at once
    film = next(v for p, v in saved["videos"].items() if p.endswith("film.mp4"))
    assert [m["tags"] for m in film["markers"]] == [["intro"]]


def test_the_server_refuses_to_start_while_mosaic_holds_the_markers(tmp_path):
    from mosaic_tagger.markers import MarkerStore

    from mosaic_remote.markers import MarkersLocked

    path = str(tmp_path / "markers.json")
    mosaic = MarkerStore(path, lock="mosaic")
    with pytest.raises(MarkersLocked):
        MarkerBook(path)
    mosaic.close()
    MarkerBook(path).close()


@run
async def test_pings_are_answered(s):
    phone = await s.phone()
    await phone.ping(b"abcdefgh")
    await phone.until(lambda: phone.pongs == [b"abcdefgh"])


def test_a_silent_phone_pauses_everything(tmp_path):
    async def test(s):
        phone = await s.phone()
        await phone.ok("open", video="0/film.mp4")
        assert phone.state["playing"] or await phone.until(lambda: phone.state["playing"]) is None
        await asyncio.wait_for(phone.closed.wait(), 5)  # no pings: gone after 0.5 s
        assert s.stream.stops >= 1 and s.controller.state["playing"] is False
        back = await s.phone()
        await back.until(lambda: back.state.get("video") is not None)
        assert back.state["playing"] is False  # paused until it says play
        assert s.stream.view is not None and not s.stream.view.playing

    run(test, ping_timeout=0.5)(tmp_path)


@run
async def test_a_new_phone_replaces_the_old_one(s):
    first = await s.phone("phone-1")
    second = await s.phone("phone-2")
    await asyncio.wait_for(first.closed.wait(), 5)
    await second.ok("browse")

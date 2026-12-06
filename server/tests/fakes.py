"""Stand-ins for the pipelines, so the server's tests need no GPU."""

from dataclasses import dataclass

from mosaic_remote.protocol import video_frame


@dataclass
class Info:
    duration: float = 90.0
    fps: float = 30.0


class FakeStream:
    def __init__(self, on_frame, on_end, on_audio=None):
        self.on_frame, self.on_end, self.on_audio = on_frame, on_end, on_audio
        self.views = []
        self.stops = 0
        self.refreshes = 0
        self.view = None

    def apply(self, view):
        self.views.append(view)
        self.view = view
        tiles = [(o + view.position, (0, 0, 10, 10)) for o in view.offsets]
        self.on_frame(
            video_frame(b"\0\0\0\1frame", len(self.views), tiles, True, not view.playing), True
        )

    def refresh(self):
        self.refreshes += 1

    def stop(self):
        self.stops += 1
        self.view = None

    def position(self):
        return None if self.view is None else self.view.position

    def close(self):
        pass

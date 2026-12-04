"""The videos the phone may see: only inside the folders chosen in the settings.

The phone names folders and videos by ids, never by paths: `<folder number>/<path
inside that folder>`, with `/` between names (`0` alone is the first chosen folder).
Every id is checked to lead inside its folder, links included, before it is used.
"""

import json
import os
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor

from mosaic.plugins import expand, is_video, natural_key

from .paths import cache_dir


class NotAllowed(ValueError):
    """An id that names nothing, or leads outside the chosen folders."""


def inside(path, folder):
    path, folder = os.path.realpath(path), os.path.realpath(folder)
    return path == folder or os.path.commonpath([path, folder]) == folder


class Library:
    def __init__(self, folders, markers=None, durations_path=None):
        self.folders = [os.path.abspath(f) for f in folders]
        self.markers = markers  # a MarkerBook, for the marker counts
        self.durations = Durations(durations_path or os.path.join(cache_dir(), "durations.json"))

    def names(self):
        """The chosen folders' names, as the phone lists them."""
        return [os.path.basename(f.rstrip(os.sep)) or f for f in self.folders]

    # Ids and paths

    def resolve(self, item_id):
        """The path an id names, checked to be inside its chosen folder."""
        if not isinstance(item_id, str) or not item_id or "\0" in item_id:
            raise NotAllowed("no such id")
        number, _, rest = item_id.partition("/")
        if not number.isdigit() or int(number) >= len(self.folders):
            raise NotAllowed("no such folder")
        folder = self.folders[int(number)]
        names = rest.split("/") if rest else []
        if any(name in ("", ".", "..") or os.sep in name for name in names):
            raise NotAllowed("not a valid id")
        path = os.path.join(folder, *names)
        if not inside(path, folder) or not os.path.exists(path):
            raise NotAllowed("no such file or folder")
        return path

    def id_of(self, path):
        """The id of a path inside one of the chosen folders, or None."""
        path = os.path.abspath(path)
        for number, folder in enumerate(self.folders):
            if inside(path, folder):
                rest = os.path.relpath(path, folder)
                return str(number) if rest == "." else f"{number}/" + rest.replace(os.sep, "/")
        return None

    def video(self, video_id):
        path = self.resolve(video_id)
        if not (os.path.isfile(path) and is_video(path)):
            raise NotAllowed("not a video")
        return path

    def folder(self, folder_id):
        path = self.resolve(folder_id)
        if not os.path.isdir(path):
            raise NotAllowed("not a folder")
        return path

    # Browsing

    def browse(self, folder_id=None):
        """The browse command's result: the chosen folders, or a folder's subfolders and
        videos, each with its duration and marker count."""
        if folder_id in (None, ""):
            return {"folders": [str(n) for n in range(len(self.folders))], "videos": []}
        path = self.folder(folder_id)
        try:
            entries = sorted(os.listdir(path), key=natural_key)
        except OSError as error:
            raise NotAllowed(f"can't be read: {error.strerror}") from None
        folders, videos = [], []
        for name in entries:
            if name.startswith("."):
                continue
            full = os.path.join(path, name)
            if not inside(full, self.folders[int(folder_id.partition("/")[0])]):
                continue  # a link out of the chosen folder
            if os.path.isdir(full):
                folders.append(f"{folder_id}/{name}")
            elif os.path.isfile(full) and is_video(name):
                videos.append(full)
        durations = self.durations.of(videos)
        return {
            "folders": folders,
            "videos": [
                {"id": f"{folder_id}/{os.path.basename(v)}", "name": os.path.basename(v),
                 "duration": durations.get(v), "markers": self.marker_count(v)}
                for v in videos
            ],
        }  # fmt: skip

    def marker_count(self, path):
        return len(self.markers.markers(path)) if self.markers is not None else 0

    def playlist(self, video_id):
        """The videos of the video's folder, as mosaic opens a folder: their ids, and
        where the video is among them."""
        path = self.video(video_id)
        ids = [self.id_of(v) for v in expand([os.path.dirname(path)])]
        ids = [i for i in ids if i is not None]
        return ids, ids.index(video_id) if video_id in ids else 0


def probe_duration(path):
    """The video's duration in seconds, or None if ffprobe can't tell."""
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", path],
            capture_output=True, text=True, timeout=20, check=True,
        ).stdout  # fmt: skip
        return round(float(json.loads(out)["format"]["duration"]), 3)
    except (OSError, subprocess.SubprocessError, ValueError, KeyError):
        return None


class Durations:
    """Video durations, measured once and kept while the file's size and date stay the same."""

    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()
        try:
            with open(path, encoding="utf-8") as f:
                self.known = json.load(f)
        except (OSError, ValueError):
            self.known = {}

    def of(self, paths):
        def stamp(path):
            try:
                info = os.stat(path)
            except OSError:
                return None
            return [info.st_size, int(info.st_mtime)]

        result, missing = {}, []
        with self.lock:
            for path in paths:
                entry = self.known.get(path)
                if entry and entry[:2] == stamp(path):
                    result[path] = entry[2]
                else:
                    missing.append(path)
        if missing:
            with ThreadPoolExecutor(8) as pool:
                found = dict(zip(missing, pool.map(probe_duration, missing), strict=True))
            with self.lock:
                for path, duration in found.items():
                    result[path] = duration
                    if duration is not None:
                        self.known[path] = [*(stamp(path) or [0, 0]), duration]
                self.save()
        return result

    def save(self):
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            with open(self.path + ".tmp", "w", encoding="utf-8") as f:
                json.dump(self.known, f)
            os.replace(self.path + ".tmp", self.path)
        except OSError:
            pass  # only a cache

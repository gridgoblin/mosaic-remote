"""The markers of the videos, read from the tagger's file.

For now the server only reads them (to show them on the time bar, and count them in the
picker), and never writes the file: writing waits for mosaic-tagger's store API and its
lock, so that mosaic and the server can never overwrite each other's markers (see
DESIGN.md, "What the other repositories need"). The file is read again whenever it
changes on disk.
"""

import hashlib
import json
import os

from mosaic_tagger.markers import markers_path


class MarkerBook:
    def __init__(self, path=None):
        self.path = path or markers_path()
        self.stamp = None
        self.videos = {}
        self.spare_tags = []

    def _refresh(self):
        try:
            info = os.stat(self.path)
        except OSError:
            self.stamp, self.videos, self.spare_tags = None, {}, []
            return
        stamp = (info.st_mtime_ns, info.st_size)
        if stamp == self.stamp:
            return
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
            self.videos = data.get("videos", {})
            self.spare_tags = list(data.get("tags", []))
            self.stamp = stamp
        except (OSError, ValueError, AttributeError):
            pass  # being replaced: read it next time, keep what was read

    def markers(self, path):
        """The video's markers, as the protocol sends them: {"id", "start", "end", "tags"}."""
        self._refresh()
        found = []
        for m in self.videos.get(path, {}).get("markers", []):
            tags = list(m.get("tags", []))
            key = json.dumps([m.get("start"), m.get("end"), tags])
            found.append({
                "id": hashlib.sha1(key.encode()).hexdigest()[:12],
                "start": m.get("start"), "end": m.get("end"), "tags": tags,
            })  # fmt: skip
        return found

    def tags(self):
        """Every tag, the most used first, then those on no marker yet."""
        self._refresh()
        counts = {}
        for entry in self.videos.values():
            for m in entry.get("markers", []):
                for tag in m.get("tags", []):
                    counts[tag] = counts.get(tag, 0) + 1
        ordered = sorted(counts, key=lambda tag: (-counts[tag], tag.lower()))
        known = {tag.lower() for tag in ordered}
        return ordered + [tag for tag in self.spare_tags if tag.lower() not in known]

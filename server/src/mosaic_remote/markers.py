"""The markers of the videos, through mosaic-tagger's store.

The server opens the store with its lock, so mosaic and the server never change the
markers at the same time: while mosaic runs, the server doesn't start ("Close mosaic
first"), and while the server runs, mosaic shows the markers read-only. Every change
is saved at once, by the store (which also keeps backups of markers.json).
"""

from mosaic_tagger.markers import MarkersLocked, MarkerStore, markers_path, split_tags

__all__ = ["MarkerBook", "MarkersLocked"]

HOLDER = "mosaic-remote serve"


class MarkerBook:
    def __init__(self, path=None, store=None):
        """Opens the markers, holding the lock (MarkersLocked if mosaic holds it)."""
        self.store = store or MarkerStore(path or markers_path(), lock=HOLDER)

    def close(self):
        self.store.close()

    def markers(self, path):
        """The video's markers, as the protocol sends them: {"id", "start", "end", "tags"}."""
        return [marker_out(m) for m in self.store.markers(path)]

    def tags(self):
        """Every tag, the most used first, then those on no marker yet."""
        return self.store.tags()

    def add(self, path, start, end, tags):
        marker = self.store.add(path, checked(start, end, tags))
        return marker_out(marker)

    def edit(self, path, marker_id, changes):
        index = self.store.index(path, marker_id)
        if index is None:
            raise ValueError("That marker isn't there any more.")
        old = self.store.markers(path)[index]
        start = changes.get("start", old["start"])
        end = changes["end"] if "end" in changes else old.get("end")
        tags = changes.get("tags", old["tags"])
        self.store.update(path, index, checked(start, end, tags))
        return marker_out(self.store.markers(path)[self.store.index(path, marker_id)])

    def delete(self, path, marker_id):
        index = self.store.index(path, marker_id)
        if index is None:
            raise ValueError("That marker isn't there any more.")
        self.store.remove(path, [index])


def checked(start, end, tags):
    """A marker as the store keeps it, or ValueError with a sentence for the phone."""
    try:
        start = round(float(start), 3)
        end = None if end is None else round(float(end), 3)
    except (TypeError, ValueError):
        raise ValueError("The times must be numbers of seconds.") from None
    if start < 0:
        raise ValueError("The start can't be before the video's start.")
    if end is not None and end <= start:
        raise ValueError("The end must be after the start.")
    if isinstance(tags, str):
        tags = split_tags(tags)
    if not isinstance(tags, list) or not all(isinstance(t, str) for t in tags):
        raise ValueError("The tags must be a list of words.")
    tags = split_tags(", ".join(tags))
    if not tags:
        raise ValueError("A marker needs at least one tag.")
    return {"start": start, "end": end, "tags": tags}


def marker_out(m):
    return {"id": m.get("id"), "start": m.get("start"), "end": m.get("end"),
            "tags": list(m.get("tags", []))}

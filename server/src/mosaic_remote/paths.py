"""Where mosaic-remote keeps its files: its certificate and paired phones next to
mosaic's settings, and what it measured of videos in the cache."""

import os


def config_dir():
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.join(base, "mosaic", "remote")


def cache_dir():
    base = os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache")
    return os.path.join(base, "mosaic", "remote")


def private_dir(path):
    """Makes the folder, readable by its owner only (it holds keys and secrets)."""
    os.makedirs(path, mode=0o700, exist_ok=True)
    os.chmod(path, 0o700)
    return path


def write_private(path, data):
    """Writes a file readable by its owner only, all at once (never half written)."""
    temporary = path + ".tmp"
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    os.replace(temporary, path)

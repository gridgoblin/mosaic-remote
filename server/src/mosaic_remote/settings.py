"""The server's settings: the folders the phone may browse, the address and the port.

They live in mosaic's settings file, in the group mosaic-remote's settings page uses
(`plugins/remote`, as `context.settings("remote")` gives it), so the server reads them
without mosaic running. The command line can override each.
"""

import os
import socket
from dataclasses import dataclass, field

from .protocol import DEFAULT_PORT

GROUP = "plugins/remote"


@dataclass
class Settings:
    folders: list = field(default_factory=list)
    address: str = ""  # empty: the computer's address on the local network
    port: int = DEFAULT_PORT


def load():
    from PySide6.QtCore import QSettings  # no application needed to read them

    settings = QSettings("mosaic", "mosaic")
    settings.beginGroup(GROUP)
    folders = settings.value("folders", [], type=list) or []
    address = str(settings.value("address", "") or "")
    try:
        port = int(settings.value("port", DEFAULT_PORT))
    except (TypeError, ValueError):
        port = DEFAULT_PORT
    return Settings([str(f) for f in folders if str(f)], address, port)


def local_address():
    """The address other machines on the local network reach this one at: the one the
    computer would send from towards a private address (nothing is sent)."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            probe.connect(("192.168.0.1", 9))
            return probe.getsockname()[0]
        except OSError:
            return "127.0.0.1"


def check(settings):
    """Problems that keep the server from starting, as sentences."""
    problems = []
    if not settings.folders:
        problems.append(
            "No folder to browse: choose some in mosaic's Configuration, Remote page, "
            "or give --folder."
        )
    for folder in settings.folders:
        if not os.path.isdir(folder):
            problems.append(f"{folder}: no such folder.")
    if not 1 <= settings.port <= 65535:
        problems.append(f"{settings.port}: not a port.")
    return problems

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(__file__))  # the test client and fakes


@pytest.fixture(autouse=True)
def private_folders(tmp_path, monkeypatch):
    """Settings, certificates, phones, markers and caches in a temporary folder: never
    the user's."""
    for name in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME"):
        path = tmp_path / name.lower()
        path.mkdir()
        monkeypatch.setenv(name, str(path))
    return tmp_path

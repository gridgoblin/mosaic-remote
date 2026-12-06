"""The Remote page of mosaic's Configuration: what it saves is what the server reads."""

import os

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")  # never on the user's screen
from PySide6.QtCore import QSettings  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from mosaic_remote import settings as remote_settings  # noqa: E402
from mosaic_remote.devices import Devices  # noqa: E402
from mosaic_remote.plugin import RemotePage  # noqa: E402


@pytest.fixture
def qt_settings(tmp_path):
    """Qt's settings files in tmp_path: never the user's mosaic.conf."""
    app = QApplication.instance() or QApplication([])
    QSettings.setPath(QSettings.NativeFormat, QSettings.UserScope, str(tmp_path / "qt"))
    assert QSettings("mosaic", "mosaic").fileName().startswith(str(tmp_path))
    yield app


def test_the_page_saves_what_the_server_reads(qt_settings, tmp_path):
    group = QSettings("mosaic", "mosaic")
    group.beginGroup(remote_settings.GROUP)
    devices = Devices(str(tmp_path / "devices.json"))
    devices.pair(devices.new_token(), "phone-1", "Test phone")
    page = RemotePage(None, group, devices)
    assert page.phones.count() == 1 and page.phones.item(0).text().startswith("Test phone")
    page.folders.addItem(str(tmp_path))
    page.address.setText(" 10.0.0.5 ")
    page.port.setValue(47400)
    page.save()
    loaded = remote_settings.load()
    assert (loaded.folders, loaded.address, loaded.port) == ([str(tmp_path)], "10.0.0.5", 47400)
    page.phones.item(0).setSelected(True)
    page.forget_phone()
    assert page.phones.count() == 0 and Devices(str(tmp_path / "devices.json")).devices == {}

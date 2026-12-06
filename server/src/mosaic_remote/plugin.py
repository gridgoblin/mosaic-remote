"""The mosaic plugin: only a Remote page in File > Configuration, with the folders the
phone may browse, the address and port the server listens on, and the paired phones.
The server (`mosaic-remote serve`) reads these settings; mosaic itself streams nothing."""

import os

from mosaic.plugins import Plugin
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from .devices import Devices
from .protocol import DEFAULT_PORT


class RemotePlugin(Plugin):
    """Settings for mosaic-remote: watching mosaic's grid on an iPhone."""

    name = "Remote"

    def setup(self, context):
        self.context = context
        context.add_settings_page(
            "Remote", lambda parent: RemotePage(parent, context.settings("remote")))


class RemotePage(QWidget):
    def __init__(self, parent, settings, devices=None):
        super().__init__(parent)
        self.settings = settings
        self.devices = devices or Devices()

        self.folders = QListWidget()
        self.folders.setToolTip(
            "The phone sees these folders, their subfolders and videos, and nothing else")
        for folder in settings.value("folders", [], type=list) or []:
            self.folders.addItem(str(folder))
        add = QPushButton("Add folder…")
        add.clicked.connect(self.add_folder)
        remove = QPushButton("Remove")
        remove.clicked.connect(lambda: [self.folders.takeItem(self.folders.row(i))
                                        for i in self.folders.selectedItems()])
        folder_buttons = QHBoxLayout()
        folder_buttons.addWidget(add)
        folder_buttons.addWidget(remove)
        folder_buttons.addStretch(1)

        self.address = QLineEdit(str(settings.value("address", "") or ""))
        self.address.setPlaceholderText("this computer's address on the home network (automatic)")
        self.address.setToolTip("Give the computer a fixed address in your router, and put it here")
        self.port = QSpinBox()
        self.port.setRange(1024, 65535)
        try:
            self.port.setValue(int(settings.value("port", DEFAULT_PORT)))
        except (TypeError, ValueError):
            self.port.setValue(DEFAULT_PORT)

        self.phones = QListWidget()
        self.phones.setToolTip("Phones paired with this computer. Remove one to stop it connecting")
        self.show_phones()
        forget = QPushButton("Remove phone")
        forget.clicked.connect(self.forget_phone)

        how = QLabel(
            "Start the server with <b>mosaic-remote serve</b> (mosaic must be closed: only one "
            "of them changes the markers at a time). The first time, <b>mosaic-remote serve "
            "--pair</b> shows a QR code to scan with the Mosaic app on the phone."
        )
        how.setWordWrap(True)
        how.setTextFormat(Qt.RichText)

        form = QFormLayout()
        form.addRow("Address", self.address)
        form.addRow("Port", self.port)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Folders the phone may browse"))
        layout.addWidget(self.folders, 1)
        layout.addLayout(folder_buttons)
        layout.addLayout(form)
        layout.addWidget(QLabel("Paired phones"))
        layout.addWidget(self.phones)
        layout.addWidget(forget, 0, Qt.AlignLeft)
        layout.addWidget(how)

    def add_folder(self):
        folder = QFileDialog.getExistingDirectory(
            self, "A folder the phone may browse", os.path.expanduser("~"))
        if folder and not self.folders.findItems(folder, Qt.MatchExactly):
            self.folders.addItem(folder)

    def show_phones(self):
        self.phones.clear()
        for device, entry in self.devices.devices.items():
            name, paired = entry.get("name", "Phone"), entry.get("paired", "")
            item = QListWidgetItem(f"{name}, paired {paired}")
            item.setData(Qt.UserRole, device)
            self.phones.addItem(item)

    def forget_phone(self):
        for item in self.phones.selectedItems():
            self.devices.remove(item.data(Qt.UserRole))
        self.show_phones()

    def save(self):
        folders = [self.folders.item(i).text() for i in range(self.folders.count())]
        self.settings.setValue("folders", folders)
        self.settings.setValue("address", self.address.text().strip())
        self.settings.setValue("port", self.port.value())
        self.settings.sync()

"""Key explanation and hex entry; all validation and persistence belong to the CLI."""

import json
import re

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QFormLayout, QLineEdit, QSpinBox, QVBoxLayout)

from .style import set_tone
from .widgets import label

NAMES = {"app": "Game key", "pup": "Firmware key"}
PURPOSE = {"app": "Decrypts the game program (EBOOT.BIN). Also called the APP key.",
           "pup": "Decrypts the PS3 firmware on the disc (PS3UPDAT.PUP). Also called the PUP key."}
KEY_EXPLANATION = (
    "Both are PS3 system keys: the same for everyone, not specific to your disc. They are not included with AnyPS3. "
    "You can take them from your own console, or from published sources such as RPCS3 (rpcs3/Crypto/key_vault.h and .cpp).\n"
    "The game key has revisions; it must have the revision the game asks for (1 for Ratchet & Clank: A Crack in Time).\n"
    "Keys are checked against the disc image and firmware you selected. Without them only the format can be checked, and the "
    "result says so."
)
FIELDS = {"erk": ("ERK", 64), "riv": ("RIV", 32), "pup_hmac": ("HMAC key", 128)}


class KeyEntry(QDialog):
    def __init__(self, kind, parent=None):
        super().__init__(parent)
        self.kind = kind
        self.saving = False
        self.setWindowTitle(f"Enter the {NAMES[kind].lower()}")
        self.resize(640, 360)
        layout = QVBoxLayout(self)
        label(PURPOSE[kind] + " Paste the values exactly as published, without 0x or spaces.", None, layout)
        form = QFormLayout()
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.values = {}
        for name in ("erk", "riv", "pup_hmac") if kind == "pup" else ("erk", "riv"):
            title, size = FIELDS[name]
            edit = QLineEdit()
            edit.setPlaceholderText(f"{size} hexadecimal digits")
            edit.setEchoMode(QLineEdit.EchoMode.Password)
            edit.textChanged.connect(self.check)
            self.values[name] = edit
            form.addRow(f"{title} ({name})", edit)
        self.revision = QSpinBox()
        self.revision.setRange(0, 32767)
        self.revision.setValue(1)
        if kind == "app":
            self.revision.setToolTip("Must match the revision in the game's EBOOT.BIN. The key type is always 4 (APP).")
            form.addRow("Revision", self.revision)
        layout.addLayout(form)
        self.status = label("", None, layout)
        layout.addStretch()
        fields = ", ".join(f'"{name}":"<{FIELDS[name][1]} hex digits>"' for name in self.values)
        example = label("The values are stored privately in your library, readable only by you.\n"
                        "The same values can be kept in a JSON file: {" + ('"type":4, "revision":1, ' if kind == "app" else "") + fields + "}", "muted", layout)
        example.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.check()

    def check(self):
        """Say what is wrong while typing instead of after a round trip."""
        problems = []
        for name, edit in self.values.items():
            text, (title, size) = edit.text().strip(), FIELDS[name]
            if text and not re.fullmatch(r"[0-9a-fA-F]*", text):
                problems.append(f"{title}: only digits 0–9 and letters A–F are allowed.")
            elif text and len(text) != size:
                problems.append(f"{title}: {len(text)} of {size} digits.")
        self.show_status("\n".join(problems), "warning")
        self.buttons.button(QDialogButtonBox.StandardButton.Save).setEnabled(
            not problems and all(edit.text().strip() for edit in self.values.values()))

    def show_status(self, text, tone=None):
        self.status.setText(text)
        set_tone(self.status, tone)

    def reject(self):
        if not self.saving:
            super().reject()

    def closeEvent(self, event):
        if self.saving:
            event.ignore()
        else:
            super().closeEvent(event)

    def payload(self):
        spec = {name: edit.text().strip() for name, edit in self.values.items()}
        if self.kind == "app":
            spec.update(type=4, revision=self.revision.value())
        return json.dumps(spec).encode("utf-8")

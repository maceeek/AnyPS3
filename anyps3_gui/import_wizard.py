"""Import preflight and key selection; the manager owns every write."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QGridLayout, QHBoxLayout, QLineEdit,
                              QMessageBox, QProgressBar, QScrollArea, QVBoxLayout, QWidget, QWizard, QWizardPage)

from . import texts
from .keys import KEY_EXPLANATION, NAMES, PURPOSE, KeyEntry
from .style import set_tone
from .widgets import button, label

GIB = 1024**3


def wording(error):
    """Headline and advice for people, then the manager's own code and message."""
    headline, advice, _ = texts.error(error)
    return f"{headline}. {advice}".strip() + f"\n({error['code']}: {error['message']})"


class ScanPage(QWizardPage):
    def __init__(self, client, iso, parent=None):
        super().__init__(parent)
        self.client, self.iso = client, iso
        self.ready = False
        self.setTitle("Check the game")
        layout = QVBoxLayout(self)
        self.name = label("", "title", layout)
        self.busy = QProgressBar()
        self.busy.setRange(0, 0)
        self.busy.setTextVisible(False)
        layout.addWidget(self.busy)
        self.summary = label("", None, layout)
        self.space = label("", None, layout)
        self.again = button("Check again", self.initializePage)
        layout.addWidget(self.again, 0, Qt.AlignmentFlag.AlignLeft)
        layout.addStretch()
        self.note = label("", "muted", layout)

    def initializePage(self):
        self.ready = False
        self.name.hide()
        self.busy.show()
        self.again.hide()
        self.summary.setText("Reading the disc image…")
        set_tone(self.summary, None)
        self.space.setText("")
        self.note.setText("")
        self.completeChanged.emit()
        self.client.call(["inspect-iso", self.iso.text()], self.scanned, error=self.failed)

    def scanned(self, data):
        self.ready = data["space_ok"]
        needed, free = data["estimated_required_bytes"]/GIB, data["free_bytes"]/GIB
        self.busy.hide()
        self.name.setText(data["title"])
        self.name.show()
        self.summary.setText(f"{data['id']} · version {data['version']}")
        if self.ready:
            self.space.setText(f"✔ Enough disk space: about {needed:.0f} GiB needed, {free:.0f} GiB free.")
        else:
            self.space.setText(f"✖ Not enough disk space: about {needed:.0f} GiB needed, {free:.0f} GiB free. "
                               f"Free at least {max(1, needed-free+.5):.0f} GiB on the disk that holds the library, then check again.")
        set_tone(self.space, "success" if self.ready else "error")
        self.again.setVisible(not self.ready)
        self.note.setText("Whether this game works is known only after the import. Ratchet & Clank: A Crack in Time (BCES00511) is the "
                          "only game AnyPS3 is developed for so far; other games are expected to stop early.")
        self.wizard().scan = data
        self.completeChanged.emit()

    def failed(self, error):
        self.busy.hide()
        self.summary.setText(wording(error))
        set_tone(self.summary, "error")
        self.again.show()
        self.completeChanged.emit()

    def isComplete(self):
        return self.ready


class SourcesPage(QWizardPage):
    def isComplete(self):
        return not self.wizard() or not self.wizard().missing_keys()


class ImportWizard(QWizard):
    submitted = Signal(dict)

    def __init__(self, client, parent=None, iso="", titles=()):
        super().__init__(parent)
        self.client = client
        self.titles = {title["id"]: title for title in titles}
        self.scan = {}
        self.firmware_id = ""
        self.key_busy = False
        self.import_busy = False
        self.setWindowTitle("Import a PS3 game")
        self.setOption(QWizard.WizardOption.NoBackButtonOnStartPage)
        self.setButtonText(QWizard.WizardButton.FinishButton, "Start import")
        self.resize(780, 540)
        self.disc_page(iso)
        self.addPage(ScanPage(client, self.iso))
        self.keys_page()
        self.confirm_page()
        self.currentIdChanged.connect(self.page_shown)

    def disc_page(self, iso):
        page = QWizardPage()
        page.setTitle("Choose the game disc image")
        layout = QVBoxLayout(page)
        label("Select an ISO file of a complete PS3 game disc. The file is only read, never changed.", None, layout)
        row = QHBoxLayout()
        layout.addLayout(row)
        self.iso = QLineEdit()
        self.iso.setPlaceholderText("/path/to/game.iso")
        self.iso.setAccessibleName("PS3 disc ISO path")
        self.iso.textChanged.connect(self.iso.setToolTip)
        page.registerField("iso*", self.iso)
        self.iso.setText(iso)
        row.addWidget(self.iso, 1)
        button("Choose ISO…", lambda: self.choose(self.iso, "PS3 disc (*.iso *.ISO);;All files (*)"), row)
        layout.addStretch()
        label("You will also need two decryption keys. The wizard explains them and shows whether they are already set up.\n"
              "The import copies the game into your library and then builds it for this PC.", "muted", layout)
        self.addPage(page)

    def keys_page(self):
        sources = SourcesPage()
        self.sources = sources
        sources.setTitle("Decryption keys")
        outer = QVBoxLayout(sources)
        # Outcome of the last key download/entry, outside the scroll area so it
        # is visible without scrolling: verified, format-only or failed.
        self.key_result = label("", None, outer)
        self.key_result.setVisible(False)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        content = QWidget()
        scroll.setWidget(content)
        outer.addWidget(scroll)
        layout = QVBoxLayout(content)
        self.key_status = label("", None, layout)
        grid = QGridLayout()
        grid.setVerticalSpacing(6)
        grid.setRowMinimumHeight(0, 34)
        grid.setRowMinimumHeight(3, 44)
        layout.addLayout(grid)
        self.paths, self.path_buttons, self.key_buttons, self.key_marks = {}, {}, {}, {}
        for row, kind in enumerate(("app", "pup")):
            line = QHBoxLayout()
            line.setSpacing(12)
            line.addWidget(label(NAMES[kind], "state"))
            self.key_marks[kind] = label("")
            line.addWidget(self.key_marks[kind], 1)
            grid.addLayout(line, row*3, 0, 1, 3)
            grid.addWidget(label(PURPOSE[kind], "muted"), row*3+1, 0, 1, 3)
            self.add_path(grid, row*3+2, kind, "Key file (JSON)", f"{NAMES[kind]} file")
            self.key_buttons[kind] = button("Enter by hand…", lambda k=kind: self.enter_key(k))
            grid.addWidget(self.key_buttons[kind], row*3+2, 2)
        fetch = QHBoxLayout()
        layout.addLayout(fetch)
        self.fetch_button = button("Download from RPCS3…", self.fetch_keys, fetch, "Shows exactly what is downloaded and asks before starting.")
        fetch.addWidget(label("Gets both keys from the public RPCS3 source code.", "muted"), 1)
        # Rarely needed parts stay folded so the page reads as "two keys".
        self.more = QCheckBox("More options and explanation")
        layout.addWidget(self.more)
        self.extra = QWidget()
        extra = QGridLayout(self.extra)
        extra.setContentsMargins(0, 0, 0, 0)
        extra.addWidget(label(KEY_EXPLANATION, "muted"), 0, 0, 1, 3)
        extra.addWidget(label("Firmware is taken from the library, or else from the disc. If you choose another file, do so before setting the keys."), 1, 0, 1, 3)
        self.firmware_choice = QComboBox()
        self.firmware_choice.setAccessibleName("Firmware in the library")
        self.firmware_choice.currentIndexChanged.connect(self.show_keys)
        extra.addWidget(self.firmware_choice, 2, 0, 1, 3)
        self.add_path(extra, 3, "firmware", "Other firmware file (PS3UPDAT.PUP), optional", "Firmware file")
        self.extra.setVisible(False)
        self.more.toggled.connect(self.extra.setVisible)
        layout.addWidget(self.extra)
        layout.addStretch()
        self.addPage(sources)

    def add_path(self, grid, row, name, placeholder, accessible):
        edit = QLineEdit()
        edit.setPlaceholderText(placeholder)
        edit.setAccessibleName(accessible)
        edit.textChanged.connect(edit.setToolTip)
        edit.textChanged.connect(self.show_keys)
        grid.addWidget(edit, row, 0)
        self.paths[name] = edit
        self.path_buttons[name] = button("Browse…", lambda: self.choose(
            edit, "Firmware (*.PUP *.pup);;All files (*)" if name == "firmware" else "Key files (*.json);;All files (*)"))
        grid.addWidget(self.path_buttons[name], row, 1)

    def confirm_page(self):
        confirm = QWizardPage()
        confirm.setTitle("Ready to import")
        layout = QVBoxLayout(confirm)
        self.plan = label("", None, layout)
        self.no_build = QCheckBox("Import only; I will build the game later")
        self.no_build.toggled.connect(self.show_plan)
        layout.addWidget(self.no_build)
        self.replace = QCheckBox("Replace the existing disc of this game; saved games are kept")
        self.replace.setToolTip("Needed only when a different disc image of the same game is already in the library.")
        layout.addWidget(self.replace)
        self.import_status = label("", None, layout)
        layout.addStretch()
        self.addPage(confirm)

    def page_shown(self, page):
        if page == 2:
            self.configure_sources(page)
        elif page == 3:
            self.import_status.setText("")
            existing = self.titles.get(self.scan.get("id"))
            # Without library knowledge the option stays available.
            self.replace.setVisible(not self.titles or bool(existing and existing.get("status") != "incomplete"))
            self.show_plan()

    def show_plan(self, *_):
        steps = [f"“{self.scan.get('title', 'The game')}” is copied into your library and decrypted."]
        if not self.no_build.isChecked():
            steps.append("The game is built for this PC. The first build can take half an hour or more and uses a lot of processor time and memory.")
        self.plan.setText("\n".join(f"{i}. {step}" for i, step in enumerate(steps, 1))
                          + "\n\nProgress is shown on the game's page. You can close AnyPS3 meanwhile; the work continues.")

    def configure_sources(self, page):
        if page != 2:
            return
        chosen = self.firmware_choice.currentData()
        self.firmware_choice.blockSignals(True)
        self.firmware_choice.clear()
        self.firmware_choice.addItem("Firmware: automatic (library, then disc)", "")
        for name in self.scan.get("firmware", []):
            self.firmware_choice.addItem(f"Firmware: {name} (in the library)", name)
        self.firmware_choice.setCurrentIndex(max(0, self.firmware_choice.findData(chosen)))
        self.firmware_choice.blockSignals(False)
        if self.scan.get("disc_firmware") is False and not self.scan.get("firmware"):
            self.more.setChecked(True)
        self.show_keys()

    def needs_firmware_key(self):
        """The firmware key is used only to unpack a firmware that is not in the library yet."""
        return bool(self.paths["firmware"].text()) or not self.scan.get("firmware")

    def missing_keys(self):
        configured = self.scan.get("keys", {})
        needed = ["app"] + (["pup"] if self.needs_firmware_key() else [])
        missing = [NAMES[kind].lower() for kind in needed if not configured.get(kind) and not self.paths[kind].text()]
        if self.scan.get("disc_firmware") is False and not self.scan.get("firmware") and not self.paths["firmware"].text():
            missing.append("firmware file (under More options)")
        return missing

    def show_keys(self, *_):
        if not hasattr(self, "extra"):
            return
        configured = self.scan.get("keys", {})
        for kind, mark in self.key_marks.items():
            if self.paths[kind].text():
                mark.setText("File chosen; checked when the import starts")
                set_tone(mark, "info")
            elif configured.get(kind):
                mark.setText("✔ Set up")
                set_tone(mark, "success")
            elif kind == "pup" and not self.needs_firmware_key():
                mark.setText("Not needed, the firmware is already in the library")
                set_tone(mark, None)
            else:
                mark.setText("Missing")
                set_tone(mark, "warning")
        if not self.key_busy:
            missing = self.missing_keys()
            self.key_status.setText("PS3 games are encrypted. Still needed: " + " and ".join(missing) + "." if missing else
                                    "Configured: everything needed is set up. Choose Next, or replace a key below.")
        self.sources.completeChanged.emit()

    def choose(self, edit, filter_text):
        path, _ = QFileDialog.getOpenFileName(self, "Choose file", "", filter_text)
        if path:
            edit.setText(path)

    def target_args(self):
        args = ["--iso", self.iso.text()] if self.iso.text() else []
        if self.paths["firmware"].text():
            args += ["--pup", self.paths["firmware"].text()]
        return args

    def busy_keys(self, busy):
        self.key_busy = busy
        self.fetch_button.setEnabled(not busy)
        for item in self.key_buttons.values():
            item.setEnabled(not busy)
        for name in ("pup", "app", "firmware"):
            self.paths[name].setEnabled(not busy)
            self.path_buttons[name].setEnabled(not busy)
        for role in (QWizard.WizardButton.BackButton, QWizard.WizardButton.FinishButton):
            self.button(role).setEnabled(not busy)
        self.button(QWizard.WizardButton.NextButton).setEnabled(not busy and not self.missing_keys())

    def show_key_result(self, state, headline, detail="", popup=False):
        marks = {"verified": "✔", "format": "⚠", "failed": "✖"}
        self.key_result.setText(f"{marks[state]} {headline}")
        set_tone(self.key_result, {"verified": "success", "format": "warning", "failed": "error"}[state])
        self.key_result.setVisible(True)
        if popup:
            # Non-blocking: the result stays on the page as well.
            box = QMessageBox(QMessageBox.Icon.Information if state == "verified" else
                              QMessageBox.Icon.Warning if state == "format" else QMessageBox.Icon.Critical,
                              "RPCS3 key download", headline, QMessageBox.StandardButton.Ok, self)
            box.setInformativeText(detail)
            box.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            box.open()

    def keys_saved(self, result, downloaded=False):
        lines = []
        format_only = []
        for kind, record in result["keys"].items():
            self.scan.setdefault("keys", {})[kind] = True
            self.paths[kind].clear()
            lines.append(f"{NAMES[kind]}: {record['validation']}")
            if record["validation"].startswith("Format only"):
                format_only.append(NAMES[kind].lower())
        detail = "\n".join(lines)
        kinds = " and ".join(NAMES[kind].lower() for kind in result["keys"]).capitalize()
        action = "downloaded from RPCS3 and saved" if downloaded else "saved"
        if format_only:
            self.show_key_result("format", f"{kinds} {action}. The {' and '.join(format_only)} could only be format-checked "
                                 "(no matching file selected); the import checks it against the disc.", detail, downloaded)
        else:
            self.show_key_result("verified", f"{kinds} {action} and verified against the selected files.", detail, downloaded)
        self.busy_keys(False)
        self.show_keys()
        self.key_status.setText(self.key_status.text() + "\n" + detail)

    def enter_key(self, kind):
        if self.key_busy:
            return
        dialog = KeyEntry(kind, self)

        def save():
            self.busy_keys(True)
            dialog.saving = True
            dialog.buttons.setEnabled(False)
            dialog.show_status("Checking the key…")

            def saved(result):
                dialog.saving = False
                self.keys_saved(result)
                dialog.accept()

            def failed(error):
                dialog.saving = False
                self.busy_keys(False)
                dialog.buttons.setEnabled(True)
                dialog.show_status(error["code"] + ": " + error["message"], "error")

            self.client.call(["keys", "set", kind, "--stdin", *self.target_args()], saved,
                             error=failed, input_data=dialog.payload())

        dialog.buttons.accepted.connect(save)
        dialog.exec()
        dialog.deleteLater()

    def fetch_keys(self):
        if self.key_busy:
            return
        answer = QMessageBox.question(self, "Download public PS3 keys from RPCS3?",
            "Fetch rpcs3/Crypto/key_vault.h and key_vault.cpp over HTTPS from "
            "https://raw.githubusercontent.com/RPCS3/rpcs3/ at pinned commit "
            "ffba2bf09ef3980638f9327b25240d81414034ab.\n\n"
            "The manager checks both SHA-256 hashes, extracts the firmware (PUP) and matching game (APP) keys locally, "
            "validates them against the selected files and saves them privately in your library. "
            "Without selected files only the format is checked (the game key defaults to Ratchet revision 1).\n\n"
            "You are responsible for complying with local law. Download and replace configured keys?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.busy_keys(True)
        self.key_status.setText("Downloading the RPCS3 source files and checking the keys…")
        self.key_result.setVisible(False)

        def failed(error):
            self.show_key_result("failed", "Key download failed; no keys were changed.",
                                 error["code"] + ": " + error["message"], True)
            self.busy_keys(False)
            self.key_status.setText(error["code"] + ": " + error["message"])

        self.client.call(["keys", "fetch-rpcs3", *self.target_args()],
                         lambda result: self.keys_saved(result, downloaded=True), error=failed)

    def reject(self):
        # A running key download/validation would otherwise finish unseen and replace configured keys.
        if self.key_busy:
            self.key_status.setText("The key check is still running; wait for its result before closing.")
            return
        super().reject()

    def closeEvent(self, event):
        if self.key_busy:
            self.key_status.setText("The key check is still running; wait for its result before closing.")
            event.ignore()
            return
        super().closeEvent(event)

    def show_import_status(self, text, tone=None):
        self.import_status.setText(text)
        set_tone(self.import_status, tone)

    def accept(self):
        if self.key_busy or self.import_busy:
            return
        self.import_busy = True
        for role in (QWizard.WizardButton.FinishButton, QWizard.WizardButton.BackButton):
            self.button(role).setEnabled(False)
        self.show_import_status("Checking the keys and preparing the import…")
        self.firmware_id = self.firmware_choice.currentData() or ""
        operations = []
        for name in ("pup", "app"):
            if self.paths[name].text():
                operations.append(["keys", "set", name, self.paths[name].text(), *self.target_args()])
        if self.paths["firmware"].text():
            operations.append(["firmware", "add", self.paths["firmware"].text()])

        def next_operation(_=None):
            if operations:
                self.client.call(operations.pop(0), saved, error=failed)
            else:
                args = ["import", self.iso.text()]
                if self.no_build.isChecked():
                    args.append("--no-build")
                if self.replace.isChecked():
                    args += ["--replace-disc", self.scan["id"]]
                if self.firmware_id:
                    args += ["--firmware", self.firmware_id]
                self.client.call(args, complete, error=failed)

        def saved(result):
            if result.get("job") and result.get("event") != "result":
                self.client.call(["jobs", "follow", result["job"]], saved, error=failed)
            else:
                if result.get("validation"):
                    self.show_import_status(f"{NAMES[result['kind']]}: {result['validation']}")
                if result.get("firmware"):
                    self.firmware_id = result["firmware"]
                next_operation()

        def failed(error):
            self.import_busy = False
            self.button(QWizard.WizardButton.BackButton).setEnabled(True)
            self.show_import_status(wording(error) + "\nUse Back to correct the keys or files, then try again.", "error")
            self.button(QWizard.WizardButton.FinishButton).setEnabled(True)

        def complete(result):
            self.submitted.emit(result)
            super(ImportWizard, self).accept()

        next_operation()

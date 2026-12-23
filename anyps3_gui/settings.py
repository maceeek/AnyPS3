"""Settings rendered from the manager's schema. Changes are saved as they are made.

The form has no knowledge of individual keys: names, help, sections and what counts
as advanced all come from the schema.
"""

import json

from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtWidgets import (QCheckBox, QComboBox, QHBoxLayout, QLineEdit, QPushButton, QScrollArea, QSpinBox,
    QVBoxLayout, QWidget)

from .style import set_tone
from .widgets import label


class Row(QWidget):
    """One setting: name and help on the left, editor on the right."""

    def __init__(self, form, key, spec):
        super().__init__()
        self.form, self.key, self.spec = form, key, spec
        self.value = None
        self.name = spec.get("label", key)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 5, 0, 5)
        words = QVBoxLayout()
        words.setSpacing(2)
        layout.addLayout(words, 1)
        label(self.name, None, words)
        label(spec["description"], "muted", words)
        self.manual_help = label(spec.get("manual_help", ""), "muted", words)
        self.manual_help.hide()
        if spec.get("status"):   # What the manager found out about this PC.
            label(spec["status"], None, words)
        self.note = label("", None, words)
        words.addStretch()
        side = QVBoxLayout()
        layout.addLayout(side)
        self.editor = self.make_editor()
        self.editor.setFixedWidth(230)
        self.editor.setAccessibleName(self.name)
        self.editor.setAccessibleDescription(spec["description"])
        side.addWidget(self.editor)
        self.reset = QPushButton("Use global setting" if form.title else "Reset to default")
        self.reset.setAutoDefault(False)
        self.reset.setAccessibleName(f"{self.reset.text()}: {self.name}")
        self.reset.clicked.connect(self.reset_value)
        side.addWidget(self.reset)
        side.addStretch()
        self.editable = spec.get("editable", True) and spec.get("available", True) and not (form.title and spec.get("global_only"))
        self.editor.setEnabled(self.editable)
        self.reason = ""
        if not spec.get("available", True):
            self.reason = ("Not available in the active build of this game; rebuild the game to use it." if spec.get("supported", True)
                           else "Not implemented by this AnyPS3 version.")
        elif form.title and spec.get("global_only"):
            self.reason = "This can only be changed in the global settings."
        elif not spec.get("editable", True):
            self.reason = "This cannot be changed here."
        self.show_note(self.reason, "warning")
        self.setToolTip("\n".join(filter(None, (self.reason, f"Setting: {key}", f"Default: {spec['default']}" if "default" in spec else ""))))

    def make_editor(self):
        spec = self.spec
        if spec["type"] == "boolean":
            editor = QCheckBox("Off")
            editor.toggled.connect(lambda on: editor.setText("On" if on else "Off"))
            editor.clicked.connect(self.commit)
        elif spec.get("choices"):
            editor = QComboBox()
            for choice in spec["choices"]:
                editor.addItem(spec.get("choice_labels", {}).get(str(choice), str(choice)), choice)
                if choice in spec.get("unavailable_choices", ()):
                    index = editor.count()-1
                    editor.setItemText(index, editor.itemText(index)+" – rebuild the game")
                    editor.model().item(index).setEnabled(False)
            editor.activated.connect(self.commit)
        elif spec["type"] == "integer" and spec.get("maximum", 2**63) < 2**31:
            editor = QSpinBox()
            editor.setRange(spec.get("minimum", 0), spec["maximum"])
            editor.setSuffix(" "+spec["unit"] if spec.get("unit") else "")
            editor.setKeyboardTracking(False)
            editor.valueChanged.connect(self.commit)
        else:
            editor = QLineEdit()
            editor.setPlaceholderText(spec.get("automatic", ""))
            editor.editingFinished.connect(self.commit)
        if isinstance(editor, (QComboBox, QSpinBox)):
            # Scrolling the page must not change whatever is under the pointer.
            editor.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            editor.installEventFilter(self)
        return editor

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.Wheel and not watched.hasFocus():
            event.ignore()
            return True
        return super().eventFilter(watched, event)

    def current(self):
        """The edited value; ValueError when the text is not a number."""
        editor = self.editor
        if isinstance(editor, QCheckBox):
            return editor.isChecked()
        if isinstance(editor, QComboBox):
            return editor.currentData()
        if isinstance(editor, QSpinBox):
            return editor.value()
        return int(editor.text()) if self.spec["type"] == "integer" else editor.text()

    def show_value(self, value, overridden):
        self.value = value
        self.reset.setVisible(overridden)
        self.reset.setEnabled(self.editable)
        editor = self.editor
        editor.blockSignals(True)
        if isinstance(editor, QCheckBox):
            editor.setChecked(value)
            editor.setText("On" if value else "Off")
        elif isinstance(editor, QComboBox):
            editor.setCurrentIndex(editor.findData(value))
        elif isinstance(editor, QSpinBox):
            editor.setValue(value)
        else:
            editor.setText(str(value))
        editor.blockSignals(False)
        self.show_note(self.reason, "warning")

    def show_note(self, text, tone):
        self.note.setText(text)
        self.note.setVisible(bool(text))
        set_tone(self.note, tone)

    def show_manual(self, advanced):
        """A setting the manager decides itself is read-only until advanced settings are shown."""
        if self.spec.get("automatic"):
            self.manual_help.setVisible(advanced)
            self.editor.setReadOnly(not advanced)

    def changed(self):
        try:
            return self.current() != self.value
        except ValueError:
            return True

    def commit(self, *_):
        if self.value is None or not self.editable or not self.changed():
            return
        try:
            value = self.current()
        except ValueError:
            self.show_note("Enter a whole number. Not saved.", "error")
            return
        self.form.save(self.key, value)

    def reset_value(self):
        self.form.request(self.key, ["reset"], [self.key])

    def matches(self, words):
        text = f"{self.name} {self.spec['description']} {self.key} {self.spec.get('group_label', self.spec['group'])}".lower()
        return all(word in text for word in words)


class Settings(QWidget):
    def __init__(self, client, title=None, parent=None):
        super().__init__(parent)
        self.client, self.title = client, title
        self.schema, self.values, self.overrides = None, None, {}
        self.rows, self.editors, self.sections = {}, {}, []
        self.pending = {}   # key -> CLI arguments; written one at a time, in order
        self.active = None  # (key, Call)
        self.ram = None
        self.attempts = 0
        layout = QVBoxLayout(self)
        label("These settings apply to this game only. Anything you leave alone follows the global settings." if title else
              "These settings apply to every game, unless a game has its own.", "muted", layout)
        bar = QHBoxLayout()
        layout.addLayout(bar)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search settings")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.filter)
        bar.addWidget(self.search, 1)
        self.advanced = QCheckBox("Show advanced settings")
        self.advanced.setToolTip("Also shows memory and processor limits, compiler, diagnostic and unavailable settings.")
        self.advanced.toggled.connect(self.filter)
        bar.addWidget(self.advanced)
        self.warning = label("", None, layout)
        set_tone(self.warning, "warning")
        self.warning.hide()
        self.area = QScrollArea()
        self.area.setWidgetResizable(True)
        layout.addWidget(self.area, 1)
        self.status = label("Loading…", "muted", layout)
        self.retry = QTimer(self)
        self.retry.setSingleShot(True)
        self.retry.setInterval(250)
        self.retry.timeout.connect(self.write)
        self.load()
        self.client.call(["doctor"], self.got_host)

    def args(self):
        return ["--title", self.title] if self.title else ["--global"]

    def load(self, _result=None):
        self.client.call(["settings", "schema", *self.args()], self.got_schema)
        self.client.call(["settings", "get", *self.args()], self.got_values)

    def got_host(self, data):
        self.ram = data["checks"]["ram_bytes"]
        self.memory_warning()

    def got_schema(self, data):
        if data["settings"] != self.schema:
            self.schema = data["settings"]
            self.render_fields()

    def got_values(self, data):
        self.values, self.overrides = data["settings"], data.get("overrides", {})
        self.show_values()

    def memory_warning(self):
        if not self.values or self.ram is None:
            return
        def size(value):
            return int(value[:-1])*1024**(3 if value[-1] == "G" else 2)
        # Which limits apply at the same time is schema metadata, not key names.
        total = sum(size(self.values[k]) for k, spec in (self.schema or {}).items() if spec.get("concurrent_memory"))
        self.warning.setText(f"The memory limits for building and playing add up to {total/1024**3:.0f} GiB, but this PC has "
                             f"{self.ram/1024**3:.0f} GiB. Avoid playing while a build runs, or lower them.")
        self.warning.setVisible(total > self.ram)

    def render_fields(self):
        self.rows, self.editors, self.sections = {}, {}, []
        content = QWidget()
        form = QVBoxLayout(content)
        form.setContentsMargins(12, 4, 12, 12)
        for key, spec in self.schema.items():
            if spec.get("applies") is False:
                continue
            heading = spec.get("group_label", spec["group"])
            section = next((s for s in self.sections if s[0].text() == heading), None)
            if section is None:
                section = (label(heading, "section"), QVBoxLayout(), [])
                section[1].setSpacing(0)
                form.addWidget(section[0])
                form.addLayout(section[1])
                self.sections.append(section)
            row = Row(self, key, spec)
            section[1].addWidget(row)
            section[2].append(row)
            self.rows[key], self.editors[key] = row, row.editor
        self.nothing = label("No setting matches your search.", "muted", form)
        form.addStretch()
        scroll = self.area.verticalScrollBar().value()
        self.area.setWidget(content)
        self.show_values()
        self.filter()
        self.area.verticalScrollBar().setValue(scroll)

    def show_values(self):
        if self.schema is None or self.values is None:
            return
        for key, row in self.rows.items():
            # Never overwrite something the user is typing or that is still being saved.
            typing = isinstance(row.editor, QLineEdit) and row.value is not None and row.changed()
            if key in self.values and key not in self.pending and not (self.active and self.active[0] == key) and not typing:
                row.show_value(self.values[key], key in self.overrides)
        if not self.active and self.status.text() == "Loading…":
            self.status.setText("Changes are saved immediately and used the next time you play or build.")
        self.memory_warning()

    def filter(self, *_):
        words = self.search.text().lower().split()
        for heading, _, rows in self.sections:
            for row in rows:
                basic = not row.spec.get("advanced") and row.spec.get("supported", True)
                row.show_manual(self.advanced.isChecked())
                row.setVisible(row.matches(words) if words else basic or self.advanced.isChecked())
            heading.setVisible(any(not row.isHidden() for row in rows))
        if self.sections:
            self.nothing.setVisible(all(heading.isHidden() for heading, _, _ in self.sections))

    def save(self, key, value):
        self.request(key, ["set"], [key, json.dumps(value)])

    def request(self, key, action, values):
        if getattr(self.client, "closing", False):
            return
        self.pending[key] = ["settings", *action, *self.args(), *values]
        self.attempts = 0
        self.write()

    def write(self):
        if self.active or not self.pending or getattr(self.client, "closing", False):
            return
        key = next(iter(self.pending))
        self.command = self.pending.pop(key)
        self.status.setText("Saving…")
        self.active = (key, None)
        self.active = (key, self.client.call(self.command, self.saved, error=self.failed))

    def saved(self, _result):
        key = self.active[0]
        self.active = None
        if row := self.rows.get(key):
            # A reset value is only known after reloading.
            row.value = json.loads(self.command[-1]) if self.command[1] == "set" else None
            row.show_note(row.reason, "warning")
        self.status.setText(f"Saved: {row.name if row else key}")
        if self.pending:
            self.attempts = 0
            self.write()
        else:
            self.load()

    def failed(self, error):
        key = self.active[0]
        self.active = None
        if error.get("code") == "lock-busy" and self.attempts < 8:
            # The library index is locked for moments at a time by running jobs.
            self.attempts += 1
            self.pending = {key: self.command, **self.pending}
            self.retry.start()
            return
        self.status.setText("Not saved.")
        if row := self.rows.get(key):
            if not isinstance(row.editor, QLineEdit) and self.values:
                row.show_value(self.values[key], key in self.overrides)
            row.show_note("Not saved: " + error.get("message", error.get("code", "")), "error")
            self.area.ensureWidgetVisible(row)
        else:
            self.client.error.emit(error)
        self.attempts = 0
        self.write()

    def flush(self):
        """Finish writing before the window and its manager clients go away."""
        for row in self.rows.values():
            row.commit()
        for _ in range(len(self.pending)+1):
            process = getattr(self.active[1], "process", None) if self.active else None
            if process is None or not process.waitForFinished(2000):
                break

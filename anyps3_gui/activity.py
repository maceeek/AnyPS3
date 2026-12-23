"""Background tasks: history, progress log, cancel and clean-up."""

from collections import deque
from datetime import datetime
import json

from PySide6.QtWidgets import (QCheckBox, QDialog, QDialogButtonBox, QHBoxLayout, QPlainTextEdit, QTableWidget, QVBoxLayout)

from . import texts
from .widgets import Table, button, label

ACTIVE = {"queued", "running"}
FINISHED = {"succeeded", "failed", "cancelled"}


class Activity(QDialog):
    """A view for Window, which owns every request to the manager."""

    def __init__(self, window):
        super().__init__(window)
        self.setWindowTitle("Activity")
        self.resize(820, 520)
        layout = QVBoxLayout(self)
        label("Imports, builds and games run in the background and continue when AnyPS3 is closed.", "muted", layout)
        self.table = Table([("operation", "Task", lambda r: texts.OPERATIONS.get(r.get("operation"), r.get("operation"))),
                            ("title", "Game", window.game_name),
                            ("state", "State", lambda r: texts.JOB_STATES.get(r.get("state"), r.get("state"))),
                            ("stage", "Last step", lambda r: texts.stage(r.get("stage"))),
                            ("created", "Started", lambda r: texts.when(r.get("created")))],
                           stretch=1, empty="Nothing has been done yet.")
        self.table.setSelectionMode(QTableWidget.SelectionMode.ExtendedSelection)
        self.table.itemSelectionChanged.connect(self.update_actions)
        layout.addWidget(self.table, 1)
        row = QHBoxLayout()
        layout.addLayout(row)
        self.follow_button = button("Show progress log", window.follow_selected, row, "Writes all steps of the selected task to the log below.")
        self.log_button = button("Open log file", window.job_log, row, "Opens the output of the selected task's worker process.")
        self.cancel_button = button("Cancel task…", window.cancel_job, row, "Select one waiting or running task.")
        row.addStretch()
        self.remove_button = button("Remove from list", window.remove_jobs, row, "Removes the selected finished tasks and their logs from this list.")
        self.clear_button = button("Clear finished", window.clear_jobs, row, "Removes all finished tasks and their logs from this list. Games and builds stay.")
        self.lines = deque(maxlen=2000)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(2000)
        self.log.setPlaceholderText("Progress of running tasks appears here.")
        layout.addWidget(self.log, 1)
        self.raw = QCheckBox("Show raw events")
        self.raw.toggled.connect(self.show_log)
        layout.addWidget(self.raw)
        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close.rejected.connect(self.close)
        layout.addWidget(close)
        self.update_actions()

    def add(self, operation, event):
        moment = texts.parse_time(event.get("time"))
        stamp = (moment.astimezone() if moment else datetime.now()).strftime("%H:%M:%S")
        if event.get("event") == "error":
            words = f"{event.get('code')}: {event.get('message')}"
        else:
            words = texts.progress(operation, event) if event.get("stage") else "Finished"
        name = texts.OPERATIONS.get(operation, operation or "Task")
        self.lines.append((f"{stamp}  {name}: {words}", json.dumps(event, ensure_ascii=False)))
        self.log.appendPlainText(self.lines[-1][self.raw.isChecked()])

    def show_log(self):
        self.log.setPlainText("\n".join(line[self.raw.isChecked()] for line in self.lines))

    def update_actions(self):
        selected = self.table.selected_records()
        one = len(selected) == 1
        self.follow_button.setEnabled(one)
        self.log_button.setEnabled(one)
        self.cancel_button.setEnabled(one and selected[0].get("state") in ACTIVE)
        self.remove_button.setEnabled(bool(selected) and all(r.get("state") in FINISHED for r in selected))
        self.clear_button.setEnabled(any(r.get("state") in FINISHED for r in self.table.records))

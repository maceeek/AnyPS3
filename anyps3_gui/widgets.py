"""Small shared widgets: action buttons, tables, progress, message banner."""

import json

from PySide6.QtCore import QItemSelectionModel, Qt, Signal
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QHeaderView, QLabel, QPlainTextEdit, QProgressBar, QPushButton,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from . import texts
from .style import set_tone


def button(text, action, layout=None, tip="", primary=False):
    item = QPushButton(text)
    item.clicked.connect(lambda checked=False: action())
    item.setToolTip(tip)
    item.setAutoDefault(False)
    if primary:
        item.setObjectName("primary")
    if layout is not None:
        layout.addWidget(item)
    return item


def label(text="", name=None, layout=None):
    item = QLabel(text)
    item.setWordWrap(True)
    item.setIndent(0)
    item.setTextFormat(Qt.TextFormat.PlainText)
    if name:
        item.setObjectName(name)
    if layout is not None:
        layout.addWidget(item)
    return item


class Table(QTableWidget):
    """Rows of records. A column is (key, heading[, function(record) -> text])."""

    def __init__(self, columns, stretch=0, empty=""):
        super().__init__(0, len(columns))
        self.columns = [(*column, None)[:3] for column in columns]
        self.setHorizontalHeaderLabels([column[1] for column in self.columns])
        header = self.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(stretch, QHeaderView.ResizeMode.Stretch)
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        header.setHighlightSections(False)
        self.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.setTabKeyNavigation(False)  # Tab leaves the table instead of walking its cells.
        self.setShowGrid(False)
        self.records = []
        self.actions = {}
        self.verticalHeader().hide()
        self.setAlternatingRowColors(True)
        self.empty = QLabel(empty, self.viewport())
        self.empty.setObjectName("muted")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty.setWordWrap(True)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.empty.setGeometry(self.viewport().rect().adjusted(12, 0, -12, 0))

    def fill(self, records):
        self.empty.setVisible(not records)
        if records == self.records and self.rowCount() == len(records):
            return
        selected = {r.get("id") for r in self.selected_records()}
        self.blockSignals(True)
        self.clearSelection()
        self.records = records
        self.setRowCount(len(records))
        for row, record in enumerate(records):
            for col, (key, heading, show) in enumerate(self.columns):
                value = show(record) if show else record.get(key)
                item = QTableWidgetItem("" if value is None else str(value))
                item.setToolTip(item.text())
                self.setItem(row, col, item)
            if record.get("id") in selected:
                self.selectionModel().select(self.model().index(row, 0), QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows)
        self.blockSignals(False)
        self.itemSelectionChanged.emit()

    def selected_records(self):
        return [self.records[i.row()] for i in self.selectionModel().selectedRows() if i.row() < len(self.records)]

    def selected(self):
        records = self.selected_records()
        return records[0] if records else None


class Progress(QWidget):
    """What a job is doing. The bar shows a share only where the manager counts something."""

    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setMaximumHeight(14)
        layout.addWidget(self.bar)
        self.line = label("", "muted", layout)

    def show_event(self, operation, event, started=None):
        if event.get("total"):
            self.bar.setRange(0, event["total"])
            self.bar.setValue(event.get("done", 0))
        else:
            self.bar.setRange(0, 0)
        line = texts.progress(operation, event)
        self.line.setText(line + (f" · started {texts.when(started).lower()}" if started else ""))


class Banner(QFrame):
    """An error in plain words with one way forward; the exact record is under Details."""
    action = Signal(str, object)

    def __init__(self):
        super().__init__()
        self.record = None
        self.setObjectName("banner")
        set_tone(self, "error")
        layout = QVBoxLayout(self)
        row = QHBoxLayout()
        layout.addLayout(row)
        words = QVBoxLayout()
        row.addLayout(words, 1)
        self.headline = label("", "state", words)
        self.advice = label("", None, words)
        self.message = label("", None, words)
        self.message.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.action_button = button("", self.act, row)
        self.details_button = button("Details", self.toggle, row, "Show the exact error code and data.")
        button("Dismiss", self.hide, row)
        for i in range(1, row.count()):
            row.setAlignment(row.itemAt(i).widget(), Qt.AlignmentFlag.AlignTop)
        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        self.details.setMaximumHeight(140)
        layout.addWidget(self.details)
        self.hide()

    def show_record(self, record):
        self.record = record
        headline, advice, action = texts.error(record)
        detail, message = record.get("detail", {}), str(record.get("message", ""))
        self.headline.setText(headline)
        self.advice.setText(advice)
        self.advice.setVisible(bool(advice))
        # Long messages (key formats, tool output) stay complete under Details.
        self.message.setText(message if len(message) <= 200 else message[:200].rsplit(" ", 1)[0] + " …")
        self.message.setVisible(bool(message))
        names = {texts.KEYS: "Set up keys…", texts.GAME_SETTINGS: "Open settings", texts.SESSION: "Session details…",
                 texts.LOG: "Open log", texts.IMPORT: "Choose disc image…"}
        self.action_button.setText(names.get(action, ""))
        self.action_button.setVisible(action is not None and not (action == texts.SESSION and not detail.get("run"))
                                      and not (action == texts.LOG and not detail.get("log")))
        self.details.setPlainText(f"{record.get('code', 'error')}: {message}\n" + (json.dumps(detail, indent=2) if detail else ""))
        self.details.hide()
        self.details_button.setText("Details")
        self.show()

    def toggle(self):
        visible = self.details.isHidden()
        self.details.setVisible(visible)
        self.details_button.setText("Hide details" if visible else "Details")

    def act(self):
        self.action.emit(texts.error(self.record)[2], self.record)

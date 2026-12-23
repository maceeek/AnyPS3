"""AnyPS3 desktop library. The CLI is the sole owner of library state."""

import argparse
from datetime import datetime, timezone
import json
import sys

from PySide6.QtCore import QSettings, QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QIcon, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (QApplication, QDialog, QDialogButtonBox, QFileDialog, QFrame, QHBoxLayout, QInputDialog,
    QListWidget, QListWidgetItem, QMainWindow, QMenu, QMessageBox, QPlainTextEdit, QSplitter, QStackedWidget, QTabWidget,
    QToolButton, QVBoxLayout, QWidget)

from . import texts
from .activity import ACTIVE, FINISHED, Activity
from .client import Client
from .controllers import Controllers
from .import_wizard import ImportWizard
from .settings import Settings
from .style import apply_style, set_tone
from .widgets import Banner, Progress, Table, button, label

ART = QSize(176, 99)
YES, NO = QMessageBox.StandardButton.Yes, QMessageBox.StandardButton.No


def menu_button(text, tip=""):
    item = QToolButton()
    item.setObjectName("menu")
    item.setText(text+" ▾")
    item.setToolTip(tip)
    item.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
    item.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    item.setMenu(QMenu(item))
    return item


class Window(QMainWindow):
    def __init__(self, client):
        super().__init__()
        self.client = client
        self.closing = False
        self.titles = []
        self.title_id = None
        self.title_record = None
        self.followers = {}
        self.job_states = {}
        self.job_records = {}
        self.job_progress = {}   # job ID -> its latest stage/progress event
        self.failed_log = None
        self.dialogs = []
        self.polling = False
        self.titles_polling = False
        self.titles_again = False
        self.reload_details = False
        self.last_poll_error = None
        self.error_title = None
        self.setWindowTitle("AnyPS3")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.resize(1120, 760)
        self.preferences = QSettings("AnyPS3", "Manager")
        geometry = self.preferences.value("geometry")
        if geometry:
            self.restoreGeometry(geometry)
        self.client.error.connect(self.show_error)
        main = QWidget()
        self.setCentralWidget(main)
        layout = QVBoxLayout(main)
        self.make_toolbar(layout)
        self.banner = Banner()
        self.banner.action.connect(self.error_action)
        self.error_box = self.banner.details
        layout.addWidget(self.banner)
        self.pages = QStackedWidget()
        layout.addWidget(self.pages, 1)
        self.pages.addWidget(self.make_welcome())
        split = QSplitter()
        split.setChildrenCollapsible(False)
        self.pages.addWidget(split)
        self.library = QListWidget()
        self.library.setMinimumWidth(200)
        self.library.setIconSize(QSize(64, 36))
        self.library.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.library.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.library.setAccessibleName("Games")
        self.library.currentItemChanged.connect(self.select_title)
        split.addWidget(self.library)
        split.addWidget(self.make_title_page())
        split.setStretchFactor(1, 1)
        split.setSizes([300, 820])
        self.make_status_bar()
        for keys, action in ((QKeySequence.StandardKey.Open, self.import_iso), (QKeySequence.StandardKey.Refresh, self.refresh),
                             ("Ctrl+,", self.global_settings), ("Ctrl+J", self.show_jobs), ("Ctrl+P", self.play.click)):
            QShortcut(QKeySequence(keys), self, activated=action)
        self.timer = QTimer(self)
        self.timer.setInterval(2500)
        self.timer.timeout.connect(self.refresh_jobs)
        self.timer.start()
        self.select_title(None)
        self.client.call(["init"], lambda _: self.refresh())

    # Layout ---------------------------------------------------------------

    def make_toolbar(self, layout):
        top = QHBoxLayout()
        layout.addLayout(top)
        top.addWidget(label("Games", "heading"), 1)
        self.import_button = button("Import game…", self.import_iso, top, "Add a PS3 game from a disc image (Ctrl+O)")
        button("Controllers", lambda: self.dialog(Controllers(self.client, self)), top, "See and test connected controllers")
        button("Settings", self.global_settings, top, "Settings for all games (Ctrl+,)")
        more = menu_button("More")
        more.menu().addAction("Use an existing Ratchet setup…", self.adopt)
        more.menu().addAction("Activity…\tCtrl+J", self.show_jobs)
        more.menu().addAction("Refresh\tF5", self.refresh)
        top.addWidget(more)

    def make_welcome(self):
        page = QWidget()
        outer = QVBoxLayout(page)
        outer.addStretch(2)
        row = QHBoxLayout()
        outer.addLayout(row)
        outer.addStretch(3)
        card = QFrame()
        card.setObjectName("card")
        card.setMaximumWidth(620)
        row.addStretch(1)
        row.addWidget(card, 6)
        row.addStretch(1)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(12)
        self.welcome_title = label("", "title", layout)
        self.welcome_text = label("", None, layout)
        self.welcome_progress = Progress()
        layout.addWidget(self.welcome_progress)
        self.welcome_actions = QWidget()
        actions = QHBoxLayout(self.welcome_actions)
        actions.setContentsMargins(0, 6, 0, 0)
        self.welcome_import = button("Import game…", self.import_iso, actions, primary=True)
        self.welcome_adopt = button("Use an existing Ratchet setup…", self.adopt, actions,
               "Copies the disc, firmware, saves and keys from a developer's local/ratchet directory. The directory is not changed.")
        actions.addStretch()
        layout.addWidget(self.welcome_actions)
        self.welcome_job = None
        self.welcome_cancel = button("Cancel…", lambda: self.cancel(self.welcome_job), layout)
        layout.setAlignment(self.welcome_cancel, Qt.AlignmentFlag.AlignLeft)
        return page

    def make_title_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(12, 0, 0, 0)
        header = QHBoxLayout()
        header.setSpacing(14)
        layout.addLayout(header)
        self.background = label("")
        self.background.setFixedSize(ART)
        self.background.hide()
        header.addWidget(self.background)
        words = QVBoxLayout()
        header.addLayout(words, 1)
        words.addStretch()
        self.title_label = label("No title selected", "title", words)
        self.status = label("", "muted", words)
        words.addStretch()
        self.game_menu = menu_button("Game", "More actions for this game")
        self.game_menu.menu().addAction("Technical details…", self.technical_details)
        self.remove_action = self.game_menu.menu().addAction("Remove from library…", self.remove_title)
        header.addWidget(self.game_menu, 0, Qt.AlignmentFlag.AlignTop)

        # The one place that says what state the game is in and what to do next.
        self.card = QFrame()
        self.card.setObjectName("card")
        layout.addWidget(self.card)
        card = QVBoxLayout(self.card)
        card.setContentsMargins(16, 12, 16, 12)
        self.state_label = label("", "state", card)
        self.action_hint = label("", None, card)
        self.progress = Progress()
        card.addWidget(self.progress)
        self.problem = label("", None, card)
        set_tone(self.problem, "warning")
        controls = QHBoxLayout()
        card.addLayout(controls)
        self.play = button("Play", self.run, controls, primary=True)
        self.stop = button("Stop game…", self.stop_run, controls)
        self.setup_keys = button("Set up what is missing…", lambda: self.import_iso(self.known_iso(self.title_id)), controls, primary=True)
        self.resume = button("Continue import", self.resume_title, controls, primary=True)
        self.rebuild = button("Build", self.build, controls)
        self.cancel_title_button = button("Cancel…", lambda: self.cancel(self.current_job()), controls)
        self.failure_log_button = button("Open log", self.failure_log, controls, "Shows the last messages of the step that failed.")
        self.remove_title_button = button("Remove…", self.remove_title, controls)
        controls.addStretch()

        self.tabs = QTabWidget()
        layout.addWidget(self.tabs, 1)
        self.filler = QWidget()   # Keeps the page at the top while there are no tabs.
        layout.addWidget(self.filler, 1)
        self.saves = Table([("title", "Saved game", lambda r: r.get("subtitle") or r.get("title") or r["id"]),
                            ("detail", "Details", lambda r: (r.get("detail") or "").replace("\n", " ")),
                            ("modified", "Saved", self.modified), ("size", "Size", lambda r: texts.size(r.get("size"))), ("id", "Folder")],
                           empty="No saved games yet. They appear here after you save in the game.")
        self.add_table_tab("Saved games", self.saves, [
            ("Back up now", self.backup, "Copies all saved games of this game."),
            ("Restore backup…", self.restore, "Replaces the current saved games with a backup. They are backed up first."),
            ("Export…", self.export_save, "Writes the selected saved game to a ZIP file."),
            ("Import…", self.import_save, "Adds a saved game from a ZIP file made with Export. The current ones are backed up first.")])
        self.runs = Table([("started", "Started", lambda r: texts.when(r.get("started") or r["id"])),
                           ("play_seconds", "Played", lambda r: texts.duration(r.get("play_seconds"))),
                           ("fps_mean", "Average FPS", lambda r: "" if r.get("fps_mean") is None else f"{r['fps_mean']:.1f}"),
                           ("stop", "Result", texts.session_result), ("build", "Build", lambda r: texts.when(r.get("build")))],
                          stretch=3, empty="You have not played this game yet.")
        self.add_table_tab("Play history", self.runs, [("Session details…", self.run_log, "Shows the result and the log of the selected session.")])
        self.runs.doubleClicked.connect(lambda _: self.run_log())
        self.builds = Table([("id", "Created", lambda r: texts.when(r["id"])), ("status", "State", self.build_state),
                             ("reason", "Note"), ("duration_seconds", "Build time", lambda r: texts.duration(r.get("duration_seconds")))],
                            stretch=2, empty="No builds yet.")
        self.add_table_tab("Builds", self.builds, [
            ("Use this build", self.activate, "Play with the selected build. Saved games are kept."),
            ("Protect", self.pin, "Protected builds are never deleted by “Delete old builds”."),
            ("Open logs", self.build_logs, "Opens the folder with the logs of the selected build."),
            ("Delete old builds…", self.prune, "Frees disk space. The build in use and protected builds are kept.")])
        self.title_settings = None
        self.title_settings_build = None
        for table in (self.builds, self.saves, self.runs):
            table.itemSelectionChanged.connect(self.update_table_actions)
        return page

    def make_status_bar(self):
        self.jobs_dialog = Activity(self)
        self.jobs = self.jobs_dialog.table
        self.log = self.jobs_dialog.log
        self.cancel_button = self.jobs_dialog.cancel_button
        self.remove_jobs_button = self.jobs_dialog.remove_button
        self.clear_jobs_button = self.jobs_dialog.clear_button
        self.activity_button = button("Activity", self.show_jobs, tip="Running and finished tasks (Ctrl+J)")
        self.activity_button.setFlat(True)
        self.statusBar().addPermanentWidget(self.activity_button)

    def add_table_tab(self, name, table, actions):
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.addWidget(table)
        row = QHBoxLayout()
        for text, action, tip in actions:
            table.actions[text] = button(text, action, row, tip)
        row.addStretch()
        layout.addLayout(row)
        self.tabs.addTab(widget, name)

    # Wording of records -----------------------------------------------------

    @staticmethod
    def modified(record):
        value = record.get("modified")
        return "" if value is None else texts.when(datetime.fromtimestamp(value, timezone.utc).isoformat())

    def build_state(self, record):
        words = [texts.BUILD_STATES.get(record.get("status"), record.get("status"))]
        if record.get("in_use"):
            words.insert(0, "In use")
        if record.get("protected"):
            words.append("protected")
        return " · ".join(map(str, words))

    def fill_builds(self, records):
        """Join what the title says about a build, so the table redraws when that changes."""
        title = self.title_record or {}
        self.builds.fill([dict(r, in_use=r["id"] == title.get("active_build"), protected=r["id"] in title.get("pinned_builds", [])) for r in records])

    def game_name(self, job):
        title = job.get("title") or job.get("arguments", {}).get("title")
        name = next((t["title"] for t in self.titles if t["id"] == title), None)
        source = job.get("arguments", {}).get("iso") or job.get("arguments", {}).get("path")
        return name or title or (source.rsplit("/", 1)[-1] if source else "")

    # Dialogs and messages ----------------------------------------------------

    def dialog(self, dialog):
        self.dialogs.append(dialog)
        dialog.finished.connect(lambda: self.dialogs.remove(dialog))
        dialog.show()

    def show_text(self, heading, text):
        dialog = QDialog(self)
        dialog.setWindowTitle(heading)
        dialog.resize(820, 560)
        layout = QVBoxLayout(dialog)
        view = QPlainTextEdit()
        view.setReadOnly(True)
        view.setPlainText(text)
        layout.addWidget(view)
        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close.rejected.connect(dialog.close)
        layout.addWidget(close)
        self.dialog(dialog)

    def ask(self, heading, text):
        return QMessageBox.question(self, heading, text, YES | NO, NO) == YES

    def notify(self, text):
        self.statusBar().showMessage(text, 8000)

    def show_error(self, error, title=None):
        self.error_title = title or self.title_id
        self.banner.show_record(error)

    def poll_error(self, error):
        # A persistent problem is reported once, not again every 2.5 seconds.
        if error != self.last_poll_error:
            self.last_poll_error = error
            self.show_error(error)

    def error_action(self, action, record):
        detail = record.get("detail", {})
        self.banner.hide()
        if action in (texts.KEYS, texts.IMPORT):
            self.import_iso(self.known_iso(self.error_title))
        elif action == texts.GAME_SETTINGS:
            self.global_settings(advanced=True)
        elif action == texts.SESSION:
            self.show_session(self.error_title, detail["run"])
        elif action == texts.LOG:
            self.open_path(detail["log"])

    @staticmethod
    def open_path(path):
        QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    def show_jobs(self):
        self.jobs_dialog.show()
        self.jobs_dialog.raise_()
        self.jobs_dialog.activateWindow()

    # Library ----------------------------------------------------------------

    def refresh(self):
        self.reload_details = True
        self.titles_again = self.titles_polling   # The reply under way may predate this request.
        self.refresh_jobs()

    def refresh_titles(self):
        if self.closing or self.titles_polling:
            return
        self.titles_polling = True
        call = self.client.call(["titles", "list"], self.fill_titles, error=self.poll_error)
        call.done.connect(self.titles_done)

    def titles_done(self):
        self.titles_polling = False
        if self.titles_again:
            self.titles_again = False
            self.reload_details = True
            self.refresh_titles()

    def fill_titles(self, data):
        self.last_poll_error = None
        titles, chosen = data["titles"], self.title_id
        changed, reload = titles != self.titles, self.reload_details
        self.reload_details = False
        self.titles = titles
        if changed:
            self.library.blockSignals(True)
            if [t["id"] for t in titles] != [self.library.item(i).data(Qt.ItemDataRole.UserRole)["id"] for i in range(self.library.count())]:
                self.library.clear()
                for _ in titles:
                    self.library.addItem(QListWidgetItem())
            for row, title in enumerate(titles):
                item = self.library.item(row)
                item.setIcon(QIcon(title.get("icon", "")))
                item.setText(f"{title['title']}\n{texts.title_state(title)}")
                item.setToolTip(f"{title['title']} ({title['id']})")
                item.setData(Qt.ItemDataRole.UserRole, title)
                if title["id"] == chosen:
                    self.library.setCurrentItem(item)
            if self.library.currentRow() < 0 and titles:
                self.library.setCurrentRow(0)
            self.library.blockSignals(False)
        if changed or reload:
            self.select_title(self.library.currentItem())
        elif self.title_record and texts.is_running(self.title_record) and self.tabs.currentWidget() is not self.title_settings:
            self.load_details()   # Frame rate and saved games change while playing.

    def select_title(self, item, previous=None):
        self.pages.setCurrentIndex(1 if item else 0)
        if not item:
            self.title_id = self.title_record = None
            self.title_label.setText("No title selected")
            self.status.clear()
            self.background.hide()
            self.tabs.setEnabled(False)
            for table in (self.builds, self.saves, self.runs):
                table.fill([])
            self.update_card()
            self.update_table_actions()
            return
        title = item.data(Qt.ItemDataRole.UserRole)
        changed = self.title_id != title["id"]
        if changed:
            for table in (self.builds, self.saves, self.runs):
                table.fill([])
        self.title_id = title["id"]
        self.title_record = title
        self.title_label.setText(title["title"])
        played = title.get("last_played")
        self.status.setText(f"{title['id']} · version {title.get('version') or 'unknown'}\n"
                            + (f"Last played {texts.when(played).lower()} · {texts.duration(title.get('play_seconds', 0))} in total" if played else "Not played yet"))
        self.show_art(title)
        incomplete = title["status"] == "incomplete"
        self.tabs.setEnabled(not incomplete)
        self.tabs.setVisible(not incomplete)
        self.filler.setVisible(incomplete)
        self.update_card()
        self.update_table_actions()
        if incomplete:
            for table in (self.builds, self.saves, self.runs):
                table.fill([])
            return
        self.load_details()
        if changed or self.title_settings is None or self.title_settings.title != title["id"]:
            showing = self.title_settings is not None and self.tabs.currentWidget() is self.title_settings
            if self.title_settings:
                self.title_settings.flush()
                self.tabs.removeTab(self.tabs.indexOf(self.title_settings))
                self.title_settings.deleteLater()
            self.title_settings = Settings(self.client, title["id"])
            self.tabs.insertTab(1, self.title_settings, "Settings")
            if showing:
                self.tabs.setCurrentWidget(self.title_settings)
        elif self.title_settings_build != title.get("active_build"):
            self.title_settings.load()
        self.title_settings_build = title.get("active_build")

    def show_art(self, title):
        pixmap = QPixmap(title.get("background", ""))
        if pixmap.isNull():
            pixmap = QPixmap(title.get("icon", ""))
        self.background.setVisible(not pixmap.isNull())
        if not pixmap.isNull():
            ratio = self.devicePixelRatioF()
            pixmap = pixmap.scaled(ART*ratio, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
            pixmap.setDevicePixelRatio(ratio)
            self.background.setPixmap(pixmap)

    def load_details(self):
        selected = self.title_id
        for command, fill, key in ((["builds", selected], self.fill_builds, "builds"),
                                   (["saves", "list", selected], self.saves.fill, "saves"),
                                   (["runs", selected], self.runs.fill, "runs")):
            self.client.call(command, lambda data, f=fill, k=key, s=selected: f(data[k]) if self.title_id == s else None)

    def current_job(self):
        """The active job of the selected game, if the manager named one."""
        for job in (self.title_record or {}).get("busy_jobs", []):
            if isinstance(job, dict) and job.get("id"):
                return {**job, **self.job_records.get(job["id"], {})}
        return None

    def last_failure(self, title):
        """The newest finished job of a game, when it failed. Jobs are listed newest first."""
        for job in self.jobs.records:
            if job.get("state") in FINISHED and job.get("operation") != "run" and title in (job.get("title"), job.get("arguments", {}).get("title")):
                return job if job["state"] == "failed" else None
        return None

    def show_progress(self, view, job):
        view.setVisible(job is not None)
        if job:
            event = self.job_progress.get(job["id"]) or dict(stage=job.get("stage") or "queued")
            view.show_event(job.get("operation"), event, job.get("created"))

    def update_card(self):
        """One headline, one explanation and one highlighted action for every state."""
        title = self.title_record
        if not title:
            self.update_welcome()
        title = title or {}
        built, busy, failed = bool(title.get("active_build")), bool(title.get("busy")), title.get("status") == "failed"
        incomplete, running = title.get("status") == "incomplete", texts.is_running(title)
        job = self.current_job() if busy and not running else None
        failure = self.last_failure(self.title_id) if (incomplete or failed) and not busy else None
        problems = []
        if running:
            state, hint = "The game is running", "Save in the game before you stop it."
        elif busy:
            operation = job.get("operation") if job else None
            state = {"build": "Building the game", "import": "Importing the game", "adopt": "Importing the game"}.get(operation, "This game is busy")
            hint = "You can close AnyPS3; the work continues." if job else "Another AnyPS3 command is using this game. Wait until it finishes."
            if operation == "build" and built:
                hint += " You can play again when it is done."
        elif incomplete:
            state = "The import is not finished"
            hint = ("Continue where it stopped; finished steps are not repeated." if title.get("resume_available") else
                    "Choose the original disc image to continue, or remove the entry.") + " Saved games are kept either way."
        elif not built:
            state = "The last build failed" if failed else "One step left: build the game"
            hint = ("You can try again. If it fails again, the log shows why." if failed else
                    "The game is imported. AnyPS3 now translates it for this PC, which can take half an hour or more. Then you can play.")
        else:
            state, hint = "Ready to play", ""
            if title.get("stale"):
                reasons = [texts.STALE.get(reason, reason) for reason in title.get("staleness_reasons", [])]
                state = "Ready to play · rebuild recommended"
                hint = f"Reason: {', '.join(reasons)}. You can keep playing the current build and rebuild when you have time."
            if failed:
                problems.append("The last rebuild failed. You can keep playing the earlier build.")
        if failure:
            error = failure.get("error")
            headline, advice, _ = texts.error(error)
            code = f" ({error.get('code')})" if isinstance(error, dict) else ""
            problems.append(f"{texts.stage(failure.get('stage'))}: {headline[0].lower()+headline[1:]}{code}. {advice}")
        if built and not busy and str(title.get("compatibility", "")).startswith("Untested"):
            problems.append("This game has not been tested with AnyPS3 and is expected to stop early.")
        self.state_label.setText(state)
        self.action_hint.setText(hint)
        self.action_hint.setVisible(bool(hint))
        self.problem.setText("\n".join(problems))
        self.problem.setVisible(bool(problems))
        error = failure.get("error") if failure else None
        self.failed_log = (error.get("detail") or {}).get("log") if isinstance(error, dict) else None
        self.failure_log_button.setVisible(bool(self.failed_log))
        self.show_progress(self.progress, job)
        idle = bool(title) and not incomplete and not busy
        self.enable(self.play, built and idle, "Start the game (Ctrl+P)" if built else "Build this game first.")
        self.enable(self.stop, running, "Stop the game. Save first." if running else "No game is running.")
        self.enable(self.rebuild, idle, "Creates a new build with the installed AnyPS3 version.")
        self.rebuild.setText("Rebuild…" if built else "Try again" if failed else "Build")
        self.highlight(self.rebuild, not built)
        # Continuing without the missing key would only fail again.
        keys_needed = bool(failure) and failure.get("operation") == "import" and texts.error(error)[2] == texts.KEYS
        self.enable(self.setup_keys, keys_needed, "Opens the import with the same disc image to add what is missing.")
        self.enable(self.resume, incomplete and not busy, "")
        self.resume.setText("Continue import" if title.get("resume_available") else "Choose ISO to continue…")
        self.enable(self.remove_title_button, incomplete and not busy, "")
        self.highlight(self.resume, not keys_needed)
        self.remove_action.setEnabled(bool(title) and not busy)
        self.cancel_title_button.setVisible(job is not None)

    @staticmethod
    def enable(item, possible, tip):
        """Impossible actions of the card are hidden, so what remains is what can be done."""
        item.setVisible(possible)
        item.setEnabled(possible)
        item.setToolTip(tip)

    @staticmethod
    def highlight(item, primary):
        name = "primary" if primary else ""
        if item.objectName() != name:
            item.setObjectName(name)
            item.style().unpolish(item)
            item.style().polish(item)

    def update_welcome(self):
        job = self.welcome_job = next((j for j in self.jobs.records if j.get("state") in ACTIVE and j.get("operation") in ("import", "adopt")), None)
        self.welcome_title.setText("Importing your game" if job else "Add your first game")
        self.welcome_text.setText("The game appears here in a moment. You can close AnyPS3; the work continues." if job else
            "1.  Import a disc image (ISO) of your PS3 game.\n2.  AnyPS3 builds it for this PC. The first time this can take half an hour or more.\n3.  Play.")
        self.show_progress(self.welcome_progress, job)
        self.welcome_actions.setVisible(job is None)
        self.welcome_cancel.setVisible(job is not None)

    def update_table_actions(self):
        title = self.title_record or {}
        ready = bool(title) and title.get("status") != "incomplete"
        free = ready and not title.get("busy")
        build = self.builds.selected()
        actions = self.builds.actions
        actions["Use this build"].setEnabled(free and bool(build) and build.get("status") in ("built", "verified-boot", "verified-play")
                                             and build["id"] != title.get("active_build"))
        actions["Protect"].setEnabled(free and bool(build))
        actions["Protect"].setText("Remove protection" if build and build["id"] in title.get("pinned_builds", []) else "Protect")
        actions["Open logs"].setEnabled(ready and bool(build and build.get("logs")))
        actions["Delete old builds…"].setEnabled(free and len(self.builds.records) > 1)
        for name, action in self.saves.actions.items():
            action.setEnabled(free and (name != "Export…" or self.saves.selected() is not None))
        self.runs.actions["Session details…"].setEnabled(ready and self.runs.selected() is not None)

    # Jobs ---------------------------------------------------------------------

    def refresh_jobs(self):
        if self.closing:
            return
        self.refresh_titles()
        if self.polling:
            return
        self.polling = True
        call = self.client.call(["jobs", "list"], self.fill_jobs, error=self.poll_error)
        call.done.connect(lambda: setattr(self, "polling", False))

    def fill_jobs(self, result):
        jobs = result["jobs"]
        states = {job["id"]: job["state"] for job in jobs}
        if states != self.job_states:
            self.job_states = states
            self.reload_details = True
            self.titles_again = self.titles_polling
            self.refresh_titles()
        self.job_records = {job["id"]: job for job in jobs}
        self.job_progress = {key: value for key, value in self.job_progress.items() if key in states}
        self.jobs.fill(jobs)
        self.jobs_dialog.update_actions()
        active = sum(job["state"] in ACTIVE for job in jobs)
        self.activity_button.setText(f"Activity ({active} running)" if active else "Activity")
        self.update_card()
        for job in jobs:
            if job["state"] in ACTIVE and job["id"] not in self.followers:
                self.follow(job["id"])

    def follow(self, job_id):
        if job_id in self.followers:
            return
        replay = self.job_states.get(job_id) in FINISHED
        call = self.client.call(["jobs", "follow", job_id], self.job_finished, lambda event: self.job_event(job_id, event),
                                error=lambda error: self.job_failed(job_id, error, replay))
        self.followers[job_id] = call
        call.done.connect(lambda: self.followers.pop(job_id, None))

    def operation(self, job_id):
        return self.job_records.get(job_id, {}).get("operation")

    def job_event(self, job_id, event):
        self.jobs_dialog.add(self.operation(job_id), event)
        if event.get("event") == "stage":
            self.job_progress[job_id] = {k: event.get(k) for k in ("stage", "index", "count")}
        elif event.get("event") == "progress":
            stage = self.job_progress.get(job_id, {})
            self.job_progress[job_id] = {**(stage if stage.get("stage") == event.get("stage") else {}),
                                         **{k: event.get(k) for k in ("stage", "done", "total")}}
        self.update_card()

    def job_failed(self, job_id, error, replay=False):
        if self.closing:
            return
        self.jobs_dialog.add(self.operation(job_id), dict(error, event="error"))
        if replay:
            return   # An old failure shown again in Activity is not news.
        if error.get("code") == "cancelled":
            # The user asked for this; it is not a problem to report.
            self.notify("The game was stopped." if self.operation(job_id) == "run" else "The task was cancelled.")
        else:
            self.show_error(error, self.job_records.get(job_id, {}).get("title"))
        self.refresh()

    def job_finished(self, result):
        self.jobs_dialog.add(self.operation(result.get("job")), result)
        self.refresh()

    def submitted(self, result):
        if result.get("job"):
            self.follow(result["job"])
        self.refresh()

    def follow_selected(self):
        if record := self.jobs.selected():
            self.follow(record["id"])

    def cancel_job(self):
        self.cancel(self.jobs.selected())

    def cancel(self, job):
        if not job or job.get("state") not in ACTIVE:
            return
        text = {"run": "This stops the game. Anything not saved in the game is lost, and stopping during a save can damage it.",
                "build": "The unfinished build is discarded. Earlier builds and saved games are kept.",
                "import": "You can continue the import later; finished steps are kept.",
                "adopt": "You can start it again later. The original directory is not changed."}.get(job.get("operation"), "The task stops now.")
        if self.ask("Cancel task?", text+"\n\nCancel it now?"):
            self.client.call(["jobs", "cancel", job["id"]], lambda _: self.refresh())

    def remove_jobs(self):
        selected = self.jobs.selected_records()
        if selected and all(r.get("state") in FINISHED for r in selected):
            self.client.call(["jobs", "remove", *[r["id"] for r in selected]], lambda _: self.refresh_jobs())

    def clear_jobs(self):
        self.client.call(["jobs", "clear"], lambda _: self.refresh_jobs())

    def job_log(self):
        if record := self.jobs.selected():
            self.client.call(["jobs", "show", record["id"]], lambda data: self.open_path(data["log"]))

    def failure_log(self):
        if self.failed_log:
            self.open_path(self.failed_log)

    # Actions --------------------------------------------------------------------

    def known_iso(self, title_id):
        title = next((t for t in self.titles if t["id"] == title_id), {})
        jobs = [j for j in self.jobs.records if j.get("operation") == "import" and (not title_id or j.get("title") == title_id)]
        return title.get("iso_path") or next((j["arguments"]["iso"] for j in jobs if j.get("arguments", {}).get("iso")), "")

    def import_iso(self, iso=""):
        wizard = ImportWizard(self.client, self, iso or "", self.titles)
        wizard.submitted.connect(self.imported)
        self.dialog(wizard)

    def imported(self, result):
        self.banner.hide()
        self.submitted(result)

    def adopt(self):
        path = QFileDialog.getExistingDirectory(self, "Choose the existing local/ratchet directory")
        if path:
            self.client.call(["adopt-ratchet", path], self.submitted)

    def global_settings(self, advanced=False):
        dialog = QDialog(self)
        dialog.setWindowTitle("Settings for all games")
        dialog.resize(760, 620)
        layout = QVBoxLayout(dialog)
        form = Settings(self.client)
        form.advanced.setChecked(advanced)
        layout.addWidget(form)
        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close.rejected.connect(dialog.close)
        layout.addWidget(close)

        def closed():
            form.flush()
            if self.title_settings and not self.closing:
                self.title_settings.load()   # It shows inherited global values.
        dialog.finished.connect(closed)
        self.dialog(dialog)

    def title_call(self, prefix, suffix=(), done=None):
        if self.title_id:
            def finished(_):
                if done:
                    self.notify(done)
                self.refresh()
            self.client.call([*prefix, self.title_id, *suffix], finished)

    def resume_title(self):
        if self.title_record and not self.title_record.get("busy"):
            if self.title_record.get("resume_available"):
                self.banner.hide()
                self.client.call(["titles", "resume", self.title_id], self.submitted)
            else:
                self.import_iso(self.known_iso(self.title_id))

    def remove_title(self):
        title = self.title_record
        if not title or title.get("busy"):
            return
        what = "This removes the unfinished import." if title.get("status") == "incomplete" else (
            "This deletes the imported copy of the game, its builds, play history and settings. To play again you must import and build it again.")
        if self.ask("Remove from library?", f"Remove “{title['title']}”?\n\n{what}\n\nSaved games and backups are kept, and so is your disc image."):
            self.banner.hide()
            self.title_call(["titles", "remove"], done="The game was removed. Its saved games are kept.")

    def technical_details(self):
        title = self.title_record
        if title:
            names = (("Title ID", "id"), ("Version", "version"), ("Status", "status"), ("Active build", "active_build"), ("Protected builds", "pinned_builds"),
                     ("Compatibility profile status", "compatibility"), ("Profile", "profile_path"), ("Firmware", "firmware"), ("Disc image", "iso_path"),
                     ("Copied from", "adopted_from"), ("Disc SHA-256", "iso_sha256"), ("Program SHA-256", "elf_sha256"), ("Rebuild reasons", "staleness_reasons"))
            lines = [f"{name}: {', '.join(map(str, title[key])) if isinstance(title[key], list) else title[key]}" for name, key in names if title.get(key)]
            self.show_text(f"Technical details: {title['title']}", "\n".join(lines))

    def build(self):
        if not self.title_id:
            return
        note = ""
        if self.title_record.get("active_build"):
            note, ok = QInputDialog.getText(self, "Rebuild the game?",
                "AnyPS3 creates a new build and switches to it when it is finished.\nYou cannot play this game meanwhile. It can take half an hour "
                "or more, but is often much faster than the first build.\nSaved games and the current build are kept.\n\nNote for the list of builds (optional):")
            if not ok:
                return
        self.banner.hide()
        self.client.call(["build", self.title_id, "--reason", note], self.submitted)

    def run(self):
        if self.title_id:
            self.banner.hide()
            self.client.call(["run", self.title_id, "--detach"], self.submitted)

    def stop_run(self):
        if self.title_id and QMessageBox.warning(self, "Stop the game?", "Save in the game first. Anything not saved is lost, and stopping during a "
                                                  "save can damage it.\n\nStop now?", YES | NO, NO) == YES:
            self.title_call(["stop"])

    def activate(self):
        if record := self.builds.selected():
            self.title_call(["activate"], [record["id"]], "The selected build is now used.")

    def pin(self):
        if record := self.builds.selected():
            pinned = record["id"] in self.title_record.get("pinned_builds", [])
            self.title_call(["unpin" if pinned else "pin"], [record["id"]])

    def prune(self):
        count, ok = QInputDialog.getInt(self, "Delete old builds", "How many of the newest builds do you want to keep?\n"
                                        "The build in use and protected builds are always kept.", 3, 0, 1000)
        if not ok or not self.title_record:
            return
        kept = {self.title_record.get("active_build"), *self.title_record.get("pinned_builds", [])}
        old = [r for r in self.builds.records[count:] if r["id"] not in kept]
        if not old:
            self.notify("There are no older builds to delete.")
        elif self.ask("Delete old builds?", "These builds will be deleted permanently:\n\n" + "\n".join(
                f"• {texts.when(r['id'])}  {r.get('reason') or ''}" for r in old[:12]) + (f"\n… and {len(old)-12} more" if len(old) > 12 else "")
                + "\n\nSaved games are not affected."):
            self.title_call(["prune"], ["--keep", str(count)], "Old builds were deleted.")

    def build_logs(self):
        # The record contains its log directory, supplied by the CLI.
        if (record := self.builds.selected()) and record.get("logs"):
            self.open_path(record["logs"])

    def backup(self):
        self.title_call(["saves", "backup"], done="Backup created.")

    def restore(self):
        if not self.title_id:
            return
        title = self.title_id

        def choose(result):
            names = {texts.backup_name(r): r["id"] for r in result["backups"]}
            if len(names) < len(result["backups"]):   # Two backups within a minute.
                names = {f"{texts.backup_name(r)} · {r['id']}": r["id"] for r in result["backups"]}
            if not names:
                self.show_error(dict(code="missing-backup", message="No backups yet."))
                return
            choice, ok = QInputDialog.getItem(self, "Restore backup", "All saved games of this game are replaced by the backup.\n"
                                              "The current ones are backed up first, so you can go back.", list(names), 0, False)
            if ok:
                self.client.call(["saves", "restore", title, names[choice]], lambda _: (self.notify("Backup restored."), self.refresh()))
        self.client.call(["saves", "backups", title], choose)

    def export_save(self):
        record = self.saves.selected()
        if record and self.title_id:
            path, _ = QFileDialog.getSaveFileName(self, "Export saved game", record["id"]+".zip", "AnyPS3 saved game (*.zip)")
            if path:
                self.title_call(["saves", "export"], [record["id"], path], "Saved game exported.")

    def import_save(self):
        path, _ = QFileDialog.getOpenFileName(self, "Import saved game", "", "AnyPS3 saved game (*.zip)")
        if path:
            self.title_call(["saves", "import"], [path], "Saved game imported.")

    def run_log(self):
        if (record := self.runs.selected()) and self.title_id:
            self.show_session(self.title_id, record["id"])

    def show_session(self, title, run_id):
        def show(data):
            run = data["run"]
            lines = [f"Result: {texts.session_result(run) or run.get('state', 'unknown')}", f"Started: {texts.when(run.get('started') or run['id'])}"]
            if run.get("play_seconds") is not None:
                lines.append(f"Played: {texts.duration(run['play_seconds'])}")
            if run.get("fps_mean") is not None:
                lines.append(f"Average FPS: {run['fps_mean']:.1f}")
            lines += [f"{name}: {value}" for name, value in (("Stop reason", run.get("stop")), ("Last error", run.get("last_error")),
                                                             ("Full log", data.get("stderr"))) if value]
            self.show_text("Session details", "\n".join(lines) + "\n\n— End of the log —\n" + data["excerpt"]
                           + "\n\n— Complete record —\n" + json.dumps(run, indent=2))
        self.client.call(["runs", "show", title, run_id], show)

    def closeEvent(self, event):
        self.closing = True
        self.preferences.setValue("geometry", self.saveGeometry())
        self.timer.stop()
        for form in self.findChildren(Settings):
            form.flush()
        self.client.close()
        super().closeEvent(event)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--library")
    parser.add_argument("--manager", help="Manager executable override (for integration tests)")
    args = parser.parse_args(argv)
    app = QApplication(sys.argv[:1])
    apply_style(app)
    command = [args.manager] if args.manager else [sys.executable, "-P", "-m", "anyps3_manager"]
    client = Client(command, args.library, app)
    window = Window(client)
    window.show()
    return app.exec()

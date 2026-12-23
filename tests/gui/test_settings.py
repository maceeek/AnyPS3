import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["SDL_AUDIODRIVER"] = "dummy"
os.environ["ANYPS3_AUDIO_SINK"] = "null"

from PySide6.QtCore import QCoreApplication, QEvent, QEventLoop, QTimer
from PySide6.QtWidgets import QApplication, QComboBox, QPushButton
from anyps3_gui.client import Client
from anyps3_gui.settings import Settings
from anyps3_manager import settings
from anyps3_manager.storage import atomic_json, read_json
from tests.manager.render_scale_fixture import BUILD, SOURCE, TITLE, make_library


class SettingsGuiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="anyps3-scale-gui-")
        self.addCleanup(self.temp.cleanup)
        self.lib = make_library(Path(self.temp.name)/"library")
        self.environment = patch.dict(os.environ, PYTHONPATH=str(SOURCE),
                                      SDL_AUDIODRIVER="dummy", ANYPS3_AUDIO_SINK="null")
        self.environment.start()
        self.addCleanup(self.environment.stop)
        self.client = Client([sys.executable, "-P", "-m", "anyps3_manager", "--source", str(SOURCE)],
                             str(self.lib.root), self.app)
        self.errors = []
        self.client.error.connect(self.errors.append)
        self.widgets = []

    def tearDown(self):
        self.client.close()
        self.wait(lambda: not self.client.calls)
        for widget in self.widgets:
            widget.deleteLater()
        self.client.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def wait(self, predicate):
        if not predicate():
            loop = QEventLoop()
            timer = QTimer()
            timer.timeout.connect(lambda: loop.quit() if predicate() else None)
            timer.start(5)
            QTimer.singleShot(8000, loop.quit)
            loop.exec()
            timer.stop()
        self.assertTrue(predicate())

    def widget(self):
        widget = Settings(self.client, TITLE)
        self.widgets.append(widget)
        self.wait(lambda: not self.client.calls and bool(widget.editors))
        self.assertEqual(self.errors, [])
        return widget

    def button(self, editor, text):
        return next(button for button in editor.parentWidget().findChildren(QPushButton) if button.text() == text)

    def apply(self, widget, key, value):
        editor = widget.editors[key]
        self.assertIsInstance(editor, QComboBox)
        index = editor.findData(value)
        self.assertGreaterEqual(index, 0)
        editor.setCurrentIndex(index)
        editor.activated.emit(index)   # What a user's choice emits.
        self.wait(lambda: not self.client.calls and widget.values[key] == value)
        self.assertEqual(self.errors, [])

    def test_scale_selection_persists_reopens_and_reaches_launched_child(self):
        widget = self.widget()
        editor = widget.editors["video.render_scale"]
        self.assertEqual([editor.itemText(i) for i in range(editor.count())], ["Native (720p)", "1080p", "1440p", "4K (2160p)", "2880p"])
        self.assertEqual([editor.itemData(i) for i in range(editor.count())], [1, 1.5, 2, 3, 4])
        self.apply(widget, "video.render_scale", 2)
        stored = read_json(self.lib.title_dir(TITLE)/"settings.json")
        self.assertEqual(stored["video.render_scale"], 2)
        self.assertIs(type(stored["video.render_scale"]), int)
        reopened = self.widget()
        self.assertEqual(reopened.editors["video.render_scale"].currentData(), 2)
        self.assertEqual(reopened.editors["video.render_scale"].currentText(), "1440p")
        results = []
        self.client.call(["run", TITLE, "--unscoped"], results.append)
        self.wait(lambda: not self.client.calls)
        self.assertEqual(self.errors, [])
        self.assertEqual(len(results), 1)
        run_dir = self.lib.title_dir(TITLE)/"runs"/results[0]["id"]
        child = json.loads((run_dir/"stdout.log").read_text())
        self.assertEqual(child["ANYPS3_RENDER_SCALE"], "2")
        self.assertEqual(child["ANYPS3_AUDIO_SINK"], "null")
        self.assertEqual(child["SDL_AUDIODRIVER"], "dummy")
        self.assertEqual(read_json(run_dir/"run.json")["settings"]["video.render_scale"], 2)

    def test_1080p_is_stored_as_a_number_and_disabled_for_a_build_that_cannot_draw_it(self):
        widget = self.widget()
        self.apply(widget, "video.render_scale", 1.5)
        self.assertEqual(read_json(self.lib.title_dir(TITLE)/"settings.json")["video.render_scale"], 1.5)
        self.assertEqual(self.widget().editors["video.render_scale"].currentText(), "1080p")
        build = self.lib.title_dir(TITLE)/"builds"/BUILD/"record.json"
        record = read_json(build)
        record["available_env"] = ["ANYPS3_RENDER_SCALE"]
        atomic_json(build, record)
        editor = self.widget().editors["video.render_scale"]
        self.assertEqual([editor.model().item(i).isEnabled() for i in range(editor.count())], [True, False, True, True, True])
        self.assertEqual(editor.itemText(1), "1080p – rebuild the game")

    def test_inherit_restores_global_scale_and_string_choices_remain_strings(self):
        settings.set_value(self.lib, "video.render_scale", 3)
        widget = self.widget()
        self.assertEqual(widget.editors["video.render_scale"].currentData(), 3)
        self.apply(widget, "video.render_scale", 2)
        self.button(widget.editors["video.render_scale"], "Use global setting").click()
        self.wait(lambda: not self.client.calls and widget.values["video.render_scale"] == 3)
        self.assertNotIn("video.render_scale", read_json(self.lib.title_dir(TITLE)/"settings.json"))
        self.assertEqual(widget.editors["video.render_scale"].currentData(), 3)
        self.apply(widget, "video.present_mode", "mailbox")
        stored = read_json(self.lib.title_dir(TITLE)/"settings.json")
        self.assertEqual(stored["video.present_mode"], "mailbox")
        self.assertIs(type(stored["video.present_mode"]), str)

    def test_skip_intro_shown_only_for_titles_with_a_recipe(self):
        # The fixture title has no recipe: the option is hidden, not just disabled.
        self.assertNotIn("input.skip_intro", self.widget().editors)
        self.lib.register(dict(id="BCES00511", title="Recipe title without a build"))
        widget = Settings(self.client, "BCES00511")
        self.widgets.append(widget)
        self.wait(lambda: not self.client.calls and bool(widget.editors))
        editor = widget.editors["input.skip_intro"]
        self.assertTrue(editor.isEnabled())
        self.assertFalse(editor.isChecked())
        editor.click()
        self.wait(lambda: not self.client.calls and widget.values["input.skip_intro"] is True)
        self.assertEqual(self.errors, [])
        self.assertIs(read_json(self.lib.title_dir("BCES00511")/"settings.json")["input.skip_intro"], True)

    def test_older_active_build_disables_scale_control(self):
        from anyps3_manager.storage import atomic_json
        build = self.lib.title_dir(TITLE)/"builds"/self.lib.title(TITLE)["active_build"]/"record.json"
        record = read_json(build)
        record["available_env"] = []
        atomic_json(build, record)
        widget = self.widget()
        editor = widget.editors["video.render_scale"]
        self.assertFalse(editor.isEnabled())
        note = editor.parentWidget().note
        self.assertFalse(note.isHidden())
        self.assertIn("Not available in the active build", note.text())
        self.assertIn("rebuild", note.text())

    def test_unimplemented_settings_hidden_until_advanced(self):
        # No AnyPS3 runtime reads ANYPS3_WINDOW_MODE: it is noise for a player.
        widget = self.widget()
        hidden = ("video.window_mode", "video.width", "video.height", "performance.timer_slack_ns", "build.extra_flags")
        for key in hidden:
            self.assertTrue(widget.rows[key].isHidden(), key)
        self.assertFalse(widget.rows["video.present_mode"].isHidden())
        widget.advanced.setChecked(True)
        for key in hidden:
            self.assertFalse(widget.rows[key].isHidden(), key)
        for key in ("video.window_mode", "video.width", "video.height"):
            self.assertFalse(widget.editors[key].isEnabled())
            self.assertIn("Not implemented", widget.rows[key].note.text())

    def test_search_finds_advanced_settings_by_name_help_and_key(self):
        widget = self.widget()
        for query, key in (("compiler flags", "build.extra_flags"), ("run.stop", "run.stop_timeout"), ("tearing", None)):
            widget.search.setText(query)
            shown = [k for k, row in widget.rows.items() if not row.isHidden()]
            self.assertEqual(shown, [key] if key else [])
        self.assertFalse(widget.nothing.isHidden())
        widget.search.clear()
        self.assertFalse(widget.rows["audio.enabled"].isHidden())
        self.assertTrue(widget.rows["build.extra_flags"].isHidden())

    def test_editing_one_setting_keeps_unsaved_text_in_another(self):
        widget = self.widget()
        widget.editors["user.name"].setText("Half-typed na")
        self.apply(widget, "video.render_scale", 2)
        self.assertEqual(widget.editors["user.name"].text(), "Half-typed na")
        widget.editors["user.name"].editingFinished.emit()
        self.wait(lambda: not self.client.calls and widget.values["user.name"] == "Half-typed na")
        self.assertEqual(self.errors, [])

    def test_quick_changes_are_written_in_order_without_losing_any(self):
        widget = self.widget()
        for value in (2, 3, 4):
            editor = widget.editors["video.render_scale"]
            editor.setCurrentIndex(editor.findData(value))
            editor.activated.emit(editor.currentIndex())
        widget.editors["saves.backup_before_run"].click()
        widget.editors["saves.keep"].setValue(7)
        self.wait(lambda: not self.client.calls and not widget.pending and not widget.active)
        stored = read_json(self.lib.title_dir(TITLE)/"settings.json")
        self.assertEqual((stored["video.render_scale"], stored["saves.backup_before_run"], stored["saves.keep"]), (4, True, 7))
        self.assertEqual(self.errors, [])

    def test_rejected_value_is_explained_at_the_setting_and_not_stored(self):
        widget = self.widget()
        widget.advanced.setChecked(True)
        editor = widget.editors["run.memory_max"]
        editor.setText("lots")
        editor.editingFinished.emit()
        self.wait(lambda: not self.client.calls and "Not saved" in widget.rows["run.memory_max"].note.text())
        self.assertIn("such as 12G", widget.rows["run.memory_max"].note.text())
        self.assertEqual(editor.text(), "lots")
        self.assertNotIn("run.memory_max", read_json(self.lib.title_dir(TITLE)/"settings.json", {"": 0}))

    def test_change_made_right_before_closing_is_written(self):
        widget = self.widget()
        widget.editors["user.name"].setText("Late")
        widget.editors["saves.backup_before_run"].click()
        widget.flush()
        self.client.close()
        stored = read_json(self.lib.title_dir(TITLE)/"settings.json")
        self.assertEqual((stored["user.name"], stored["saves.backup_before_run"]), ("Late", True))   # The fixture starts with backups off.

    def test_processor_choice_is_automatic_and_manual_only_in_advanced(self):
        widget = self.widget()
        row = widget.rows["run.cpus"]
        self.assertFalse(row.isHidden())
        self.assertEqual(row.editor.text(), "")
        self.assertIn("Automatic", row.editor.placeholderText())
        self.assertTrue(row.editor.isReadOnly())
        self.assertTrue(row.manual_help.isHidden())
        self.assertTrue(row.spec["status"].startswith("Detected: "))
        widget.advanced.setChecked(True)
        self.assertFalse(row.editor.isReadOnly())
        self.assertFalse(row.manual_help.isHidden())
        self.assertNotIn("run.cpus", read_json(self.lib.title_dir(TITLE)/"settings.json", {"": 0}))


if __name__ == "__main__":
    unittest.main()

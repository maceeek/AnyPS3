"""Independent Qt interaction expectations over a synthetic asynchronous CLI."""
import os
os.environ['SDL_AUDIODRIVER'] = 'dummy'
os.environ['ANYPS3_AUDIO_SINK'] = 'null'
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtCore import QItemSelectionModel, QSettings
from PySide6.QtWidgets import QApplication, QFileDialog, QInputDialog, QMessageBox, QWizard, QLineEdit, QPushButton
from anyps3_gui.app import Window, Controllers
from anyps3_gui.import_wizard import ImportWizard
from anyps3_gui.keys import KeyEntry
from tests.gui.guifix_fixture import FixtureClient, Pending, title


class GuiFixTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.temp = tempfile.TemporaryDirectory(prefix='anyps3-guifix-qt-')
        QSettings.setDefaultFormat(QSettings.Format.IniFormat)
        QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, cls.temp.name)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def settle(self):
        for _ in range(25):
            self.app.processEvents()

    def setUp(self):
        self.client = FixtureClient()
        self.window = Window(self.client)
        self.window.timer.stop()
        self.window.show()
        self.settle()

    def tearDown(self):
        self.settle()
        for widget in list(self.app.topLevelWidgets()):
            widget.close()
        self.settle()

    def show_title(self, record=None):
        self.client.titles = [record or title()]
        self.window.refresh()
        self.settle()

    def test_empty_library_gates_actions_and_clears_removed_title(self):
        self.show_title()
        self.client.titles = []
        self.window.refresh()
        self.settle()
        self.assertEqual(self.window.title_label.text(), 'No title selected')
        self.assertEqual(self.window.builds.rowCount(), 0)
        for button in (self.window.play, self.window.stop, self.window.rebuild):
            self.assertFalse(button.isEnabled())
            self.assertTrue(button.toolTip())
        self.assertFalse(self.window.tabs.isEnabled())

    def test_imported_title_explains_build_then_play(self):
        self.show_title(title('imported', None))
        self.assertFalse(self.window.play.isEnabled())
        self.assertIn('Build', self.window.play.toolTip())
        self.assertTrue(self.window.rebuild.isEnabled())
        self.assertEqual(self.window.rebuild.text(), 'Build')
        self.assertIn('build', self.window.state_label.text())
        self.assertEqual(self.window.rebuild.objectName(), 'primary')
        self.assertTrue(self.window.play.isHidden())
        self.window.rebuild.click()
        self.settle()
        self.assertIn(['build', 'BCES00511', '--reason', ''], self.client.commands)

    def test_incomplete_resume_and_remove_preserve_userdata_contract(self):
        self.show_title(dict(title('incomplete', None), resume_available=True))
        self.assertFalse(self.window.play.isEnabled())
        self.assertFalse(self.window.rebuild.isEnabled())
        self.assertFalse(self.window.tabs.isEnabled())
        self.window.resume.click()
        self.settle()
        self.assertIn(['titles', 'resume', 'BCES00511'], self.client.commands)
        with patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.Yes):
            self.window.remove_title_button.click()
        self.settle()
        self.assertIn(['titles', 'remove', 'BCES00511'], self.client.commands)
        self.assertFalse(any('--delete-userdata' in args for args in self.client.commands))

    def test_legacy_incomplete_can_choose_original_iso(self):
        self.show_title(title('incomplete', None))
        self.window.resume.click()
        self.settle()
        self.assertIsInstance(self.window.dialogs[-1], ImportWizard)
        self.assertIn('Choose ISO', self.window.resume.text())

    def test_title_switch_clears_actions_before_delayed_cli_replies(self):
        self.show_title()
        for table in (self.window.builds, self.window.saves, self.window.runs):
            table.selectRow(0)
        original_call = self.client.call
        delayed = []
        def intercept(args, result=None, event=None, error=None, **kwargs):
            if args[0] == 'builds' or args[:2] == ['saves', 'list'] or (args[0] == 'runs' and len(args) == 2):
                delayed.append((list(args), result))
                return Pending(self.client)
            return original_call(args, result, event, error, **kwargs)
        with patch.object(self.client, 'call', side_effect=intercept):
            self.window.refresh()
            self.settle()
            self.show_title(dict(title(), id='BCES99999'))
            self.assertEqual(self.window.title_id, 'BCES99999')
            # Old A responses arriving after the switch must not repopulate B.
            for args, result in delayed:
                if 'BCES00511' in args:
                    key = 'saves' if args[0] == 'saves' else args[0]
                    result({key: [dict(id='OLD-A', status='built')]})
            for table in (self.window.builds, self.window.saves, self.window.runs):
                self.assertEqual(table.rowCount(), 0)
                self.assertIsNone(table.selected())
            self.assertFalse(self.window.builds.actions['Use this build'].isEnabled())
            self.assertFalse(self.window.builds.actions['Protect'].isEnabled())
            self.assertFalse(self.window.saves.actions['Export…'].isEnabled())
            self.assertFalse(self.window.runs.actions['Session details…'].isEnabled())
            command_count = len(self.client.commands)
            self.window.activate()
            self.window.pin()
            self.window.export_save()
            self.window.run_log()
            self.assertEqual(len(self.client.commands), command_count)
            for args, result in delayed:
                if 'BCES99999' in args:
                    key = 'saves' if args[0] == 'saves' else args[0]
                    result({key: [dict(id='NEW-B', status='built')]})
            self.assertEqual(self.window.builds.records[0]['id'], 'NEW-B')
            self.assertIsNone(self.window.builds.selected())

    def test_recovered_title_does_not_inherit_another_titles_settings(self):
        self.show_title()
        self.show_title(dict(title('incomplete', None), id='BCES99999'))
        self.show_title(dict(title(), id='BCES99999'))
        self.assertEqual(self.window.title_settings.title, 'BCES99999')

    def test_busy_title_blocks_conflicts_but_allows_stop_for_run(self):
        self.show_title(dict(title(), busy=True, busy_jobs=[dict(operation='run')]))
        self.assertFalse(self.window.play.isEnabled())
        self.assertFalse(self.window.rebuild.isEnabled())
        self.assertTrue(self.window.stop.isEnabled())
        with patch.object(QMessageBox, 'warning', return_value=QMessageBox.StandardButton.Yes):
            self.window.stop.click()
        self.settle()
        self.assertIn(['stop', 'BCES00511'], self.client.commands)

    def test_foreground_live_run_without_detached_job_enables_stop(self):
        self.show_title(dict(title(), running=True, busy=True, busy_jobs=[]))
        self.assertTrue(self.window.stop.isEnabled())
        self.assertFalse(self.window.play.isEnabled())
        with patch.object(QMessageBox, 'warning', return_value=QMessageBox.StandardButton.Yes):
            self.window.stop.click()
        self.settle()
        self.assertIn(['stop', 'BCES00511'], self.client.commands)

    def test_unchanged_empty_jobs_poll_detects_foreground_run_exit(self):
        self.show_title(dict(title(), running=True, busy=True, busy_jobs=[]))
        self.assertEqual(self.window.job_states, {})
        self.assertTrue(self.window.stop.isEnabled())
        self.assertFalse(self.window.play.isEnabled())
        # A Stop request can return before the supervisor has released its lock.
        self.window.refresh_jobs()
        self.settle()
        self.assertTrue(self.window.stop.isEnabled())
        self.client.titles = [dict(title(), running=False, busy=False, busy_jobs=[])]
        self.window.refresh_jobs()
        self.settle()
        self.assertEqual(self.window.job_states, {})
        self.assertFalse(self.window.stop.isEnabled())
        self.assertTrue(self.window.play.isEnabled())
        self.assertTrue(self.window.rebuild.isEnabled())

    def test_title_polls_do_not_overlap(self):
        before = self.client.commands.count(['titles', 'list'])
        self.window.refresh_jobs()
        self.window.refresh_jobs()
        self.assertEqual(self.client.commands.count(['titles', 'list']), before + 1)
        self.settle()
        self.assertFalse(self.window.titles_polling)
        self.window.refresh_jobs()
        self.settle()
        self.assertEqual(self.client.commands.count(['titles', 'list']), before + 2)

    def test_failed_follower_preserves_error_and_refreshes_title_controls(self):
        self.show_title(dict(title(), busy=True))
        original_call = self.client.call
        callbacks = {}
        pending = Pending(self.client)
        def intercept(args, result=None, event=None, error=None, **kwargs):
            if args[:2] == ['jobs', 'follow']:
                callbacks['error'] = error
                return pending
            return original_call(args, result, event, error, **kwargs)
        with patch.object(self.client, 'call', side_effect=intercept):
            self.window.follow('failed-import')
            self.client.titles = [title()]
            callbacks['error'](dict(code='invalid-key', message='APP key rejected.'))
            pending.done.emit()
            self.settle()
        self.assertIn('invalid-key: APP key rejected.', self.window.error_box.toPlainText())
        self.assertTrue(self.window.play.isEnabled())
        self.assertTrue(self.window.rebuild.isEnabled())
        self.assertNotIn('failed-import', self.window.followers)

    def test_polled_terminal_job_refreshes_title_after_missed_follower(self):
        for terminal in ('failed', 'cancelled'):
            with self.subTest(state=terminal):
                self.show_title(dict(title(), busy=True))
                self.window.job_states = {'external-job': 'running'}
                self.client.titles = [title()]
                self.window.fill_jobs({'jobs': [dict(id='external-job', state=terminal)]})
                self.settle()
                self.assertTrue(self.window.play.isEnabled())
                self.assertTrue(self.window.rebuild.isEnabled())
                self.assertFalse(self.window.cancel_button.isEnabled())

    def test_play_uses_detached_cli_and_idle_stop_is_disabled(self):
        self.show_title(dict(title(), next_action="play"))
        self.assertEqual(self.window.state_label.text(), "Ready to play")
        self.assertTrue(self.window.play.isEnabled())
        self.assertFalse(self.window.stop.isEnabled())
        self.window.play.click()
        self.settle()
        self.assertIn(['run', 'BCES00511', '--detach'], self.client.commands)

    def test_build_activate_pin_prune_and_selection_gates(self):
        self.client.build_records = [dict(id=f'build-00{n}', status='built', reason=f'note {n}') for n in (4, 3, 2, 1)]
        self.show_title(title(active='build-001'))
        actions = self.window.builds.actions
        self.assertFalse(actions['Use this build'].isEnabled())
        self.window.builds.selectRow(3)
        self.assertFalse(actions['Use this build'].isEnabled())   # It is in use already.
        self.window.builds.selectRow(1)
        actions['Use this build'].click()
        actions['Protect'].click()
        self.settle()
        self.show_title(dict(title(active='build-001'), pinned_builds=['build-003']))
        self.assertEqual(actions['Protect'].text(), 'Remove protection')
        self.assertIn('protected', self.window.builds.item(1, 1).text())
        self.assertIn('In use', self.window.builds.item(3, 1).text())
        actions['Protect'].click()
        self.settle()
        for command in (['activate', 'BCES00511', 'build-003'], ['pin', 'BCES00511', 'build-003'], ['unpin', 'BCES00511', 'build-003']):
            self.assertIn(command, self.client.commands)

        def prune(keep, answer):
            with patch.object(QInputDialog, 'getInt', return_value=(keep, True)), \
                    patch.object(QMessageBox, 'question', return_value=answer) as question:
                actions['Delete old builds…'].click()
            self.settle()
            return question
        yes, no = QMessageBox.StandardButton.Yes, QMessageBox.StandardButton.No
        self.assertEqual(prune(3, yes).call_count, 0)   # Everything older is in use or protected.
        text = prune(1, no).call_args.args[2]
        self.assertIn('note 2', text)
        for kept in ('note 1', 'note 3', 'note 4'):
            self.assertNotIn(kept, text)
        self.assertFalse(any(command[0] == 'prune' for command in self.client.commands))
        prune(1, yes)
        self.assertIn(['prune', 'BCES00511', '--keep', '1'], self.client.commands)

    def test_saves_backup_restore_export_import(self):
        self.show_title()
        actions = self.window.saves.actions
        self.assertFalse(actions['Export…'].isEnabled())
        actions['Back up now'].click()
        self.settle()
        with patch.object(QInputDialog, 'getItem', return_value=('backup-001', True)):
            actions['Restore backup…'].click()
            self.settle()
        self.window.saves.selectRow(0)
        with patch.object(QFileDialog, 'getSaveFileName', return_value=('/synthetic/save.zip', '')):
            actions['Export…'].click()
        self.settle()
        with patch.object(QFileDialog, 'getOpenFileName', return_value=('/synthetic/save.zip', '')):
            actions['Import…'].click()
        self.settle()
        for command in (['saves', 'backup', 'BCES00511'], ['saves', 'restore', 'BCES00511', 'backup-001'],
                        ['saves', 'export', 'BCES00511', 'SAVE001', '/synthetic/save.zip'],
                        ['saves', 'import', 'BCES00511', '/synthetic/save.zip']):
            self.assertIn(command, self.client.commands)

    def test_jobs_multiselect_remove_preserves_selection_on_refresh(self):
        jobs = [dict(id='done', state='succeeded'), dict(id='failed', state='failed'), dict(id='live', state='running')]
        self.window.jobs.fill(jobs)
        selection = self.window.jobs.selectionModel()
        flags = QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows
        for row in (0, 1):
            selection.select(self.window.jobs.model().index(row, 0), flags)
        self.window.jobs.fill(jobs)
        self.assertEqual([r['id'] for r in self.window.jobs.selected_records()], ['done', 'failed'])
        self.assertTrue(self.window.remove_jobs_button.isEnabled())
        self.assertFalse(self.window.cancel_button.isEnabled())
        self.window.remove_jobs_button.click()
        self.settle()
        self.assertIn(['jobs', 'remove', 'done', 'failed'], self.client.commands)
        self.window.jobs.fill(jobs)
        selection.select(self.window.jobs.model().index(2, 0), flags)
        self.assertFalse(self.window.remove_jobs_button.isEnabled())
        self.window.jobs.clearSelection()
        self.window.jobs.selectRow(2)
        self.assertTrue(self.window.cancel_button.isEnabled())
        with patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.No):
            self.window.cancel_button.click()
        self.assertNotIn(['jobs', 'cancel', 'live'], self.client.commands)
        with patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.Yes):
            self.window.cancel_button.click()
        self.settle()
        self.assertIn(['jobs', 'cancel', 'live'], self.client.commands)

    def test_clear_finished_jobs_uses_terminal_only_cli(self):
        self.window.jobs.fill([dict(id='done', state='succeeded')])
        self.window.clear_jobs_button.click()
        self.settle()
        self.assertIn(['jobs', 'clear'], self.client.commands)

    def test_settings_audio_rumble_and_advanced_schema(self):
        self.show_title()
        settings = self.window.title_settings
        self.assertFalse(settings.editors['audio.enabled'].isChecked())
        settings.editors['audio.enabled'].click()
        self.settle()
        self.assertIn(['settings', 'set', '--title', 'BCES00511', 'audio.enabled', 'true'], self.client.commands)
        settings.editors['input.rumble'].click()
        self.settle()
        self.assertIn(['settings', 'set', '--title', 'BCES00511', 'input.rumble', 'false'], self.client.commands)
        self.assertTrue(settings.rows['trace.enabled'].isHidden())
        settings.advanced.setChecked(True)
        self.assertFalse(settings.rows['trace.enabled'].isHidden())

    def test_same_title_build_change_refreshes_setting_capabilities(self):
        def available(value):
            self.client.schema = {**self.client.schema, 'input.rumble': dict(self.client.schema['input.rumble'], available=value)}
        available(False)
        self.show_title(dict(title(), active_build='build-no-rumble'))
        settings = self.window.title_settings
        self.assertFalse(settings.editors['input.rumble'].isEnabled())
        available(True)
        self.show_title(dict(title(), active_build='build-with-rumble'))
        self.assertIs(self.window.title_settings, settings)
        self.assertTrue(settings.editors['input.rumble'].isEnabled())
        available(False)
        self.show_title(dict(title(), active_build='build-no-rumble'))
        self.assertFalse(settings.editors['input.rumble'].isEnabled())

    def test_controller_rumble_requires_supported_selected_device(self):
        dialog = Controllers(self.client, self.window)
        self.assertFalse(dialog.rumble_button.isEnabled())
        self.assertFalse(dialog.stop_button.isEnabled())
        self.settle()   # The first controller is selected once the list arrives.
        self.assertTrue(dialog.rumble_button.isEnabled())
        dialog.rumble_button.click()
        self.settle()
        self.assertIn(['pads', 'rumble-test', '0'], self.client.commands)
        dialog.table.fill([dict(id='0', name='No vibration', rumble=False)])
        self.assertFalse(dialog.rumble_button.isEnabled())
        dialog.close()

    def test_wizard_file_selection_scan_all_pages_and_masks_keys(self):
        wizard = ImportWizard(self.client, self.window)
        wizard.show()
        self.settle()
        self.assertFalse(wizard.button(QWizard.WizardButton.NextButton).isEnabled())
        with patch.object(QFileDialog, 'getOpenFileName', return_value=('/synthetic/disc.iso', '')):
            wizard.choose(wizard.iso, 'PS3 disc (*.iso)')
        wizard.next()
        self.settle()
        self.assertEqual(wizard.scan['id'], 'BCES00511')
        wizard.next()
        self.assertEqual(wizard.currentId(), 2)
        # Without the game key the import would fail only after copying the disc.
        self.assertFalse(wizard.button(QWizard.WizardButton.NextButton).isEnabled())
        self.assertIn('game key', wizard.key_status.text())
        self.assertNotIn('firmware key', wizard.key_status.text())
        wizard.scan['keys'] = {'app': True}
        wizard.show_keys()
        self.assertTrue(wizard.button(QWizard.WizardButton.NextButton).isEnabled())
        for kind in ('pup', 'app'):
            entry = KeyEntry(kind, wizard)
            self.assertTrue(all(edit.echoMode() == QLineEdit.EchoMode.Password for edit in entry.values.values()))
            entry.close()
        wizard.next()
        self.assertEqual(wizard.currentId(), 3)
        wizard.no_build.setChecked(True)
        wizard.accept()
        wizard.accept()
        self.settle()
        self.assertEqual(self.client.commands.count(['import', '/synthetic/disc.iso', '--no-build']), 1)
        wizard.close()

    def test_selected_iso_path_expands_instead_of_becoming_a_narrow_label(self):
        wizard = ImportWizard(self.client, self.window)
        wizard.show()
        self.settle()
        path = '/synthetic/owned-disc-backups/Ratchet and Clank A Crack in Time (Europe)/disc.complete.iso'
        with patch.object(QFileDialog, 'getOpenFileName', return_value=(path, '')):
            wizard.choose(wizard.iso, 'PS3 disc (*.iso)')
        self.settle()
        chooser = next(button for button in wizard.page(0).findChildren(QPushButton) if button.text() == 'Choose ISO…')
        self.assertGreater(wizard.iso.width(), chooser.width() * 2)
        self.assertEqual(wizard.iso.toolTip(), path)
        self.assertEqual(wizard.iso.text(), path)
        self.assertTrue(wizard.button(QWizard.WizardButton.NextButton).isEnabled())
        wizard.close()

    def test_error_display_retains_cli_code_and_message(self):
        self.window.show_error(dict(code='invalid-key', message='Selected APP key does not match SELF.'))
        self.assertEqual(self.window.error_box.toPlainText().strip(), 'invalid-key: Selected APP key does not match SELF.')
        self.assertTrue(self.window.error_box.isHidden())
        self.assertIn('key', self.window.banner.headline.text())
        self.assertEqual(self.window.banner.action_button.text(), 'Set up keys…')

    def test_persistent_poll_error_stays_dismissed(self):
        error = dict(code='cli-unavailable', message='No such file')
        self.window.poll_error(error)
        self.assertTrue(self.window.banner.isVisible())
        self.window.banner.hide()
        self.window.poll_error(dict(error))
        self.assertFalse(self.window.banner.isVisible())

    def test_empty_library_shows_only_the_first_step(self):
        self.assertEqual(self.window.pages.currentIndex(), 0)
        self.assertTrue(self.window.welcome_import.isVisible())
        self.window.fill_jobs({'jobs': [dict(id='import-1', operation='import', state='running', stage='extract')]})
        self.assertFalse(self.window.welcome_actions.isVisible())
        self.assertIn('Copying the game', self.window.welcome_progress.line.text())

    def test_build_progress_is_shown_on_the_game_page(self):
        job = dict(id='build-1', operation='build', state='running', stage='compile', title='BCES00511')
        self.show_title(dict(title(), busy=True, busy_jobs=[job]))
        self.window.job_records = {'build-1': job}
        self.window.job_event('build-1', dict(event='stage', stage='compile', index=3, count=4))
        self.assertEqual((self.window.progress.bar.minimum(), self.window.progress.bar.maximum()), (0, 0))
        self.window.job_event('build-1', dict(event='progress', stage='compile', done=5, total=20))
        self.assertEqual((self.window.progress.bar.value(), self.window.progress.bar.maximum()), (5, 20))
        self.assertIn('Step 3 of 4 · Compiling (5 of 20)', self.window.progress.line.text())
        self.assertTrue(self.window.cancel_title_button.isVisible())

    def test_stop_requested_by_the_user_is_not_an_error(self):
        self.window.job_records = {'run-1': dict(id='run-1', operation='run')}
        self.window.job_failed('run-1', dict(code='cancelled', message='Run stopped by the user.'))
        self.assertFalse(self.window.banner.isVisible())
        self.assertIn('stopped', self.window.statusBar().currentMessage())

    def test_failed_import_explains_why_and_offers_the_same_disc(self):
        self.client.jobs = [dict(id='job', operation='import', state='failed', stage='decrypt', title='BCES00511',
                                 arguments=dict(iso='/synthetic/disc.iso'), error=dict(code='missing-key', message='No key', detail={}))]
        self.show_title(dict(title('incomplete', None), resume_available=True))
        self.assertIn('missing-key', self.window.problem.text())
        self.assertTrue(self.window.setup_keys.isVisible())
        self.window.setup_keys.click()
        self.assertEqual(self.window.dialogs[-1].iso.text(), '/synthetic/disc.iso')

    def test_rebuild_asks_first_and_failed_rebuild_keeps_play(self):
        self.show_title(title('failed'))
        self.assertTrue(self.window.play.isVisible())
        self.assertIn('earlier build', self.window.problem.text())
        with patch.object(QInputDialog, 'getText', return_value=('', False)):
            self.window.rebuild.click()
        self.assertFalse(any(command[0] == 'build' for command in self.client.commands))
        with patch.object(QInputDialog, 'getText', return_value=('after update', True)):
            self.window.rebuild.click()
        self.assertIn(['build', 'BCES00511', '--reason', 'after update'], self.client.commands)

    def test_complete_title_removal_is_confirmed_and_keeps_saves(self):
        self.show_title()
        with patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.No):
            self.window.remove_action.trigger()
        self.assertNotIn(['titles', 'remove', 'BCES00511'], self.client.commands)
        with patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.Yes) as question:
            self.window.remove_action.trigger()
        self.assertIn('Saved games and backups are kept', question.call_args.args[2])
        self.assertIn(['titles', 'remove', 'BCES00511'], self.client.commands)

    def test_idle_poll_does_not_reload_details(self):
        self.show_title()
        before = self.client.commands.count(['builds', 'BCES00511'])
        self.window.refresh_jobs()
        self.settle()
        self.assertEqual(self.client.commands.count(['builds', 'BCES00511']), before)
        self.window.refresh()
        self.settle()
        self.assertEqual(self.client.commands.count(['builds', 'BCES00511']), before+1)

    def test_style_is_readable_in_light_and_dark(self):
        from PySide6.QtGui import QColor, QFont, QPalette
        from anyps3_gui.style import stylesheet
        import re
        def luminance(name):
            parts = [c/255 for c in QColor(name).getRgb()[:3]]
            parts = [c/12.92 if c <= .04045 else ((c+.055)/1.055)**2.4 for c in parts]
            return .2126*parts[0]+.7152*parts[1]+.0722*parts[2]
        for window in ('#efefef', '#323232'):
            palette = QPalette(QColor(window))
            sheet = stylesheet(palette, QFont())
            colours = re.findall(r'(?:QLabel\[tone="\w+"\]|QLabel#muted) \{ color: (#\w+)', sheet)
            self.assertEqual(len(colours), 5)
            for colour in colours:
                light, dark = sorted((luminance(colour), luminance(window)), reverse=True)
                self.assertGreaterEqual((light+.05)/(dark+.05), 4.5, (window, colour))

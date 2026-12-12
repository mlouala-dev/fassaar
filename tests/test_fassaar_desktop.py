import os
import tempfile
import time
import unittest
from pathlib import Path
from threading import Event
from unittest.mock import patch


os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')


def report_for(source, translation=None, *, status=None):
    report = {'source_text': source, 'status': status or 'prepared', 'settings': {}, 'format_version': 2}
    if translation is not None:
        report['translation'] = translation
    return report


class DesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.user_data = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.user_data.cleanup)
        env = patch.dict(os.environ, {'LOCALAPPDATA': cls.user_data.name})
        env.start()
        cls.addClassCleanup(env.stop)
        from PyQt6.QtWidgets import QApplication
        from Fassaar import AdvancedWindow, MinimalWindow

        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)
        cls.windows = (AdvancedWindow, MinimalWindow)

    def open_window(self, window_type):
        window = window_type()
        window.test_errors = []
        window.test_messages = []
        window.errorMessage = window.test_errors.append
        window.displayText = lambda title, text: window.test_messages.append((title, text))
        self.addCleanup(window.close)
        return window

    def wait_for(self, condition):
        deadline = time.monotonic() + 8
        while not condition() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.01)
        self.app.processEvents()
        self.assertTrue(condition(), 'Timed out waiting for the Qt worker.')

    def test_legacy_projects_round_trip_in_both_modes(self):
        from fassaar.fassaar_project import read_project, write_project

        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory, 'old.fsr')
            broken = Path(directory, 'malformed.fsr')
            original = {
                'base_rule': 'Keep the original register.',
                'lines': [['First', 'أول'], {'arabic': 'ثان', 'latin': 'Second', 'stem': 'ثني', 'time': 2.5, 'tokens': 12}],
            }
            write_project(source, original)
            broken.write_text('{broken json', encoding='utf-8')
            for window_type in self.windows:
                with self.subTest(mode=window_type.__name__):
                    window = self.open_window(window_type)
                    self.assertTrue(window.loadFSR(source))
                    self.assertFalse(window.loadFSR(broken))
                    self.assertEqual(len(window.test_errors), 1)
                    self.assertEqual(window.current_file, source)
                    self.assertEqual([line.text(2) for line in window.lines], ['أول', 'ثان'])
                    self.assertTrue(window.loadFSR(source))
                    self.assertEqual(len(window.lines), 2)
                    saved = Path(directory, window_type.__name__ + '.fsr')
                    self.assertTrue(window.saveFSR(saved))
                    content = read_project(saved)
                    self.assertEqual(content['base_rule'], original['base_rule'])
                    self.assertEqual(content['lines'][1], original['lines'][1])
                    self.assertEqual(content['lines'][0]['latin'], 'First')

    def test_batch_is_nonblocking_and_keeps_good_results_in_both_modes(self):
        from fassaar.fassaar_project import read_project, write_project

        for window_type in self.windows:
            with self.subTest(mode=window_type.__name__), tempfile.TemporaryDirectory() as directory:
                path = Path(directory, 'project.fsr')
                write_project(path, {'base_rule': 'Project rules', 'lines': [
                    ['Existing translation', 'المحفوظ'], ['', 'الأول'], ['', 'الثاني'],
                ]})
                window = self.open_window(window_type)
                self.assertTrue(window.loadFSR(path))
                started, release, checkpointed, finish = Event(), Event(), Event(), Event()
                self.addCleanup(release.set)
                self.addCleanup(finish.set)
                submitted = []

                def translate(inputs, options, *, rules, prepare_only, on_result, on_status, stop_event):
                    submitted.append((inputs, rules, prepare_only))
                    started.set()
                    if not release.wait(5):
                        raise TimeoutError('Test worker was never released')
                    on_result(1, report_for('الأول', 'Premier\u00a0résultat\n', status='completed_with_warnings'), None)
                    checkpointed.set()
                    if not finish.wait(5):
                        raise TimeoutError('Test worker was never finished')
                    on_result(2, None, 'Simulated provider failure')

                with patch('fassaar.widgets.fassaar_window.jobs.run_jobs', side_effect=translate):
                    window.run()
                    self.wait_for(started.is_set)
                    self.assertTrue(window.stop_action.isEnabled())
                    self.assertIsNotNone(window.task)
                    release.set()
                    self.wait_for(checkpointed.is_set)
                    self.assertIsNotNone(window.task)
                    self.assertEqual(read_project(path)['lines'][1]['latin'], 'Premier\u00a0résultat\n')
                    finish.set()
                    self.wait_for(lambda: window.task is None)

                self.assertEqual(submitted, [([(1, 'الأول'), (2, 'الثاني')], 'Project rules', False)])
                self.assertEqual(window.lines[0].text(1), 'Existing translation')
                self.assertEqual(window.lines[1].text(1), 'Premier\u00a0résultat\n')
                self.assertEqual(window.lines[2].text(1), '')
                self.assertFalse(window.stop_action.isEnabled())
                self.assertIn('Line 3: Simulated provider failure', window.test_messages[-1][1])
                saved_report = read_project(path)['lines'][1]['report']
                self.assertEqual(saved_report['status'], 'completed_with_warnings')
                self.assertFalse(window.reportMadeStale(window.lines[1], saved_report))

                with patch('fassaar.widgets.fassaar_window.jobs.run_jobs') as run:
                    run.side_effect = lambda inputs, options, **kwargs: kwargs['on_result'](1, None, 'Failed retry')
                    window.runLine(window.lines[1])
                    self.wait_for(lambda: window.task is None)
                self.assertEqual(window.lines[1].report, saved_report)
                self.assertEqual(window.lines[1].text(1), saved_report['translation'])

    def test_preview_keeps_project_translation_and_opens_the_requested_line(self):
        window = self.open_window(self.windows[0])
        window.addTexts(['الأول', 'الثاني'])
        first, second = window.lines
        window.setTranslation(first, 'Translation')
        translation_menu = window.menuBar().actions()[1].menu()
        preview_action = next(action for action in translation_menu.actions() if action.text() == 'Preview prompt for selected line')

        def prepare(inputs, options, **kwargs):
            if not kwargs['prepare_only']:
                raise ValueError('Preview did not use prepare-only mode')
            kwargs['on_result'](1, report_for(inputs[0][1]), None)

        with (
            patch('fassaar.widgets.fassaar_window.jobs.run_jobs', side_effect=prepare),
            patch.object(window, 'showPromptPreview') as open_preview,
        ):
            for line in (first, second, first):
                window.selected_line = line
                preview_action.trigger()
                self.wait_for(lambda: window.task is None)
            self.assertEqual([call.args[0] for call in open_preview.call_args_list], [first, second, first])
        self.assertEqual(first.text(1), 'Translation')
        self.assertNotIn('report', first.export())
        self.assertEqual(window.preview_reports[first]['source_text'], 'الأول')

    def test_manual_edit_keeps_report_and_marks_it_as_an_earlier_version(self):
        window = self.open_window(self.windows[0])
        window.addTexts(['النص'])
        line = window.currentLine()
        report = report_for('النص', 'Translation', status='completed')
        window.applyReport(line, report)
        self.assertFalse(window.reportMadeStale(line, line.report))
        line.t1.setPlainText('Edited translation')
        self.assertTrue(window.reportMadeStale(line, line.report))
        self.assertEqual(line.export()['report'], report)

    def test_batch_keeps_source_rows_readonly(self):
        from PyQt6.QtCore import Qt
        from PyQt6.QtGui import QTextCursor
        from PyQt6.QtTest import QTest

        window = self.open_window(self.windows[0])
        window.addTexts(['الأول', 'الثاني'])
        editor = window.lines[1].t2
        window.setWorking(True)
        self.assertTrue(editor.isReadOnly())
        editor.moveCursor(QTextCursor.MoveOperation.Start)
        QTest.keyClick(editor, Qt.Key.Key_Backspace)
        QTest.keyClick(editor, Qt.Key.Key_Return)
        self.assertEqual([line.text(2) for line in window.lines], ['الأول', 'الثاني'])

    def test_compact_completion_action_requires_a_persisted_batch(self):
        window = self.open_window(self.windows[1])
        window.addTexts(['النص'])

        def translate(inputs, options, **kwargs):
            kwargs['on_result'](1, report_for('النص', 'Translation', status='completed'), None)

        with (
            patch('fassaar.widgets.fassaar_window.jobs.run_jobs', side_effect=translate),
            patch.object(window, 'saveAs', return_value=False),
            patch.object(window, 'batchCompleted') as completed,
        ):
            window.run()
            self.wait_for(lambda: window.task is None)
            completed.assert_not_called()
        self.assertEqual(window.lines[0].latin, 'Translation')

    def test_atomic_save_leaves_previous_project_in_place_on_failure(self):
        from fassaar.fassaar_project import read_project, write_project

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory, 'project.fsr')
            original = {'base_rule': 'Original', 'lines': []}
            write_project(path, original)
            with patch('fassaar.fassaar_project.os.replace', side_effect=PermissionError('locked file')):
                with self.assertRaises(PermissionError):
                    write_project(path, {'base_rule': 'Changed', 'lines': []})
            self.assertEqual(read_project(path), original)
            self.assertEqual(list(Path(directory).iterdir()), [path])


if __name__ == '__main__':
    unittest.main()

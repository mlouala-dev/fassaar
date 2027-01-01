"""Project, translation, and report actions shared by both desktop modes."""

import json
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from uuid import uuid4

from PyQt6.QtCore import QSettings, QThread, pyqtSignal
from PyQt6.QtGui import QAction, QGuiApplication, QIcon, QKeySequence
from PyQt6.QtWidgets import (
    QDialog, QFileDialog, QInputDialog, QMainWindow, QMessageBox, QProgressDialog,
    QPlainTextEdit, QVBoxLayout,
)

from fassaar import fassaar_jobs as jobs
from fassaar.config import Config
from fassaar.fassaar_project import edited_translations, read_project, write_project
from fassaar.widgets.fassaar_dialogs import (
    FassaarOptionsDialog, export_report, export_reports, load_report, open_saved_html,
)


class FassaarTask(QThread):
    status = pyqtSignal(str)
    value = pyqtSignal(object)
    failure = pyqtSignal(str)
    job = pyqtSignal(int, object, object)

    def __init__(self, work, parent):
        super().__init__(parent)
        self.work = work

    def run(self):
        try:
            self.value.emit(self.work(self))
        except Exception as error:
            self.failure.emit(jobs.error_message(error))


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.current_file = None
        self.lines = []
        self.selected_line = None
        self.opened_report = None
        self.preview_reports = {}
        self.input_paths = set()
        self.task = None
        self.stop_event = None
        self.report_directory = None
        self.project_fields = {}

        self.preferences = QSettings(Config.getAppDataPath('desktop.ini'), QSettings.Format.IniFormat)
        self.options = jobs.default_options()
        try:
            stored = json.loads(self.preferences.value('translation/options', '{}', type=str))
            if isinstance(stored, dict):
                self.options.update({key: stored[key] for key in self.options.keys() & stored.keys()})
        except (TypeError, ValueError):
            pass

        self.setTitle()
        self.setWindowIcon(QIcon(Config.getLocalPath('rsc', 'splash.png')))
        self.makeMenus()

    def makeMenus(self):
        self.ready_actions = []

        def action(menu, name, handler, shortcut=None, *, ready=True):
            item = QAction(name, self)
            item.triggered.connect(lambda: handler())
            if shortcut:
                item.setShortcut(shortcut)
            menu.addAction(item)
            if ready:
                self.ready_actions.append(item)
            return item

        files = self.menuBar().addMenu('&File')
        action(files, '&Open project…', self.loadFSR, QKeySequence.StandardKey.Open)
        action(files, '&Save project', self.saveFSR, QKeySequence.StandardKey.Save)
        action(files, 'Save project &as…', self.saveAs, QKeySequence.StandardKey.SaveAs)
        files.addSeparator()
        action(files, 'Import UTF-8 text…', self.importText)
        action(files, 'Paste text…', self.pasteText)

        translation = self.menuBar().addMenu('&Translation')
        action(translation, 'Select a line…', self.selectLine)
        action(translation, 'Translate selected line', self.runLine)
        action(translation, 'Translate remaining lines', self.run)
        action(translation, 'Preview prompt for selected line', self.prepareLine)
        action(translation, 'Preview prompts for remaining lines', self.prepareRemaining)
        self.stop_action = action(translation, 'Stop queuing lines', self.stopBatch, ready=False)
        self.stop_action.setEnabled(False)
        translation.addSeparator()
        action(translation, 'Project rules…', self.editRules)
        action(translation, 'Options…', self.editOptions)
        action(translation, 'Effective configuration…', self.showConfig)

        lexicons = self.menuBar().addMenu('&Lexicons')
        action(lexicons, 'List installed sources…', self.listLexicons)
        action(lexicons, 'Lookup options…', self.editOptions)
        action(lexicons, 'Setup and indexes…', self.configureIndexes)
        action(lexicons, 'Rebuild search index', self.rebuildIndex)

        reports = self.menuBar().addMenu('&Reports')
        action(reports, 'View selected line’s report', self.showLineReport)
        action(reports, 'Export selected line’s report…', self.exportLineReport)
        action(reports, 'Export project reports…', self.exportProjectReports)
        reports.addSeparator()
        action(reports, 'View selected line’s prompt preview', self.showPromptPreview)
        action(reports, 'Export selected line’s prompt preview…', self.exportPromptPreview)
        action(reports, 'Export prompt previews…', self.exportPreviews)
        reports.addSeparator()
        action(reports, 'Open and revalidate a saved report…', self.openSavedReport)
        action(reports, 'Export opened report…', self.exportOpenedReport)
        action(reports, 'View saved HTML including showcase…', self.viewSavedHtml)

    def setTitle(self):
        name = f'Fassaar - {self.current_file.name}' if self.current_file else 'Fassaar'
        self.setWindowTitle(name)

    def status(self, message):
        self.statusBar().showMessage(message)

    def errorMessage(self, error):
        QMessageBox.warning(self, 'Fassaar', str(error))

    def displayText(self, title, text):
        dialog = QDialog(self)
        dialog.setWindowTitle(title)
        dialog.resize(640, 450)
        layout = QVBoxLayout(dialog)
        content = QPlainTextEdit(text, dialog)
        content.setReadOnly(True)
        layout.addWidget(content)
        dialog.exec()

    def loadFSR(self, file_path=None):
        if self.task:
            return False
        if not isinstance(file_path, (str, Path)):
            file_path, _ = QFileDialog.getOpenFileName(
                self, 'Open Fassaar project', str(self.current_file or ''), 'Fassaar projects (*.fsr)',
            )
        if not file_path:
            return False
        path = Path(file_path).resolve()
        try:
            project = read_project(path)
        except (OSError, ValueError) as error:
            self.errorMessage(error)
            return False
        self.replaceLines(project['lines'])
        self.setRules(project['base_rule'])
        self.project_fields = {key: value for key, value in project.items() if key not in ('base_rule', 'lines')}
        self.preview_reports.clear()
        self.opened_report = None
        self.input_paths.clear()
        self.current_file = path
        self.setTitle()
        self.status(f'Loaded {path.name} · {len(project["lines"])} lines')
        self.projectChanged()
        return True

    def getExportData(self):
        return {**self.project_fields, 'base_rule': self.getRules(), 'lines': [line.export() for line in self.lines]}

    def saveAs(self):
        path, _ = QFileDialog.getSaveFileName(
            self, 'Save Fassaar project', str(self.current_file or ''), 'Fassaar projects (*.fsr)',
        )
        if not path:
            return False
        return self.saveFSR(Path(path) if Path(path).suffix else Path(path).with_suffix('.fsr'))

    def saveFSR(self, file_path=None):
        path = Path(file_path).resolve() if isinstance(file_path, (str, Path)) else self.current_file
        if path is None:
            return self.saveAs()
        protected = self.protectedPaths() - {self.current_file}
        if path in protected:
            self.errorMessage('The project destination is used by a Fassaar input or setting.')
            return False
        data = self.getExportData()
        try:
            edits = edited_translations(read_project(path), data) if path.is_file() else {}
            write_project(path, data)
        except (OSError, ValueError) as error:
            self.errorMessage(error)
            return False
        self.current_file = path
        self.setTitle()
        if edits:
            try:
                self.recordEdits(edits)
            except sqlite3.Error as error:
                self.status(f'Project saved. Could not record manual edits: {error}')
        return True

    def recordEdits(self, edits):
        configured = Config.General.get('finetune_db')
        path = Path(configured) if configured else None
        if path is None or not path.is_file():
            legacy = Path(Config.getLocalPath('finetune.db'))
            path = legacy if legacy.is_file() else Path(Config.getAppDataPath('finetune.db'))
        with closing(sqlite3.connect(path)) as connection, connection:
            connection.execute('CREATE TABLE IF NOT EXISTS finetune (id INTEGER PRIMARY KEY, arabic TEXT UNIQUE, latin TEXT)')
            for arabic, latin in edits.items():
                if latin:
                    connection.execute(
                        'INSERT INTO finetune (arabic, latin) VALUES (?, ?) '
                        'ON CONFLICT(arabic) DO UPDATE SET latin=excluded.latin', (arabic, latin),
                    )
                else:
                    connection.execute('DELETE FROM finetune WHERE arabic=?', (arabic,))

    def importText(self):
        path, _ = QFileDialog.getOpenFileName(self, 'Import UTF-8 text', '', 'Text files (*.txt);;All files (*)')
        if not path:
            return
        try:
            text = Path(path).read_text(encoding='utf-8-sig')
        except (OSError, UnicodeError) as error:
            self.errorMessage(error)
            return
        if self.chooseTextSplit(text):
            self.input_paths.add(Path(path).resolve())

    def pasteText(self):
        self.chooseTextSplit(QGuiApplication.clipboard().text())

    def chooseTextSplit(self, text):
        if not text.strip():
            self.status('There is no source text to add.')
            return False
        modes = ['One passage', 'One entry per non-empty line']
        mode, accepted = QInputDialog.getItem(self, 'Add Arabic text', 'Input mode', modes, editable=False)
        if not accepted:
            return False
        self.addTexts(text.splitlines() if mode == modes[1] else [text])
        self.projectChanged()
        return True

    def selectLine(self):
        candidates = [line for line in self.lines if line.text(2).strip()]
        if not candidates:
            self.status('Add Arabic text first.')
            return
        choices = [f'{self.lines.index(line) + 1}. {" ".join(line.text(2).split())[:110]}' for line in candidates]
        current = candidates.index(self.selected_line) if self.selected_line in candidates else 0
        selected, accepted = QInputDialog.getItem(self, 'Select a line', 'Source line', choices, current, False)
        if accepted:
            self.selected_line = candidates[choices.index(selected)]
            self.revealLine(self.selected_line)

    def currentLine(self):
        if self.selected_line in self.lines and self.selected_line.text(2).strip():
            return self.selected_line
        return next((line for line in self.lines if line.text(2).strip()), None)

    def editRules(self):
        text, accepted = QInputDialog.getMultiLineText(self, 'Project rules', 'Translation rules', self.getRules())
        if accepted:
            self.setRules(text)

    def editOptions(self):
        dialog = FassaarOptionsDialog(self.options, self)
        lookup_task = None

        def list_sources(options):
            nonlocal lookup_task
            if lookup_task:
                return
            lookup_task = FassaarTask(lambda _: jobs.list_lexicons(options), dialog)
            lookup_task.value.connect(dialog.set_lexicons)
            lookup_task.failure.connect(dialog.lexicon_error)

            def cleanup():
                nonlocal lookup_task
                lookup_task.deleteLater()
                lookup_task = None

            lookup_task.finished.connect(cleanup)
            lookup_task.start()

        dialog.lexicons_requested.connect(list_sources)
        accepted = dialog.exec()
        if lookup_task:
            lookup_task.wait()
        if accepted != QDialog.DialogCode.Accepted:
            return
        self.options = dialog.options()
        self.saveOptions()

    def saveOptions(self):
        defaults = jobs.default_options()
        overrides = {key: value for key, value in self.options.items() if value != defaults.get(key)}
        self.preferences.setValue('translation/options', json.dumps(overrides, ensure_ascii=False))

    def setWorking(self, working):
        for action in self.ready_actions:
            action.setEnabled(not working)
        self.stop_action.setEnabled(working and self.stop_event is not None)

    def startTask(self, work, *, status, on_value=None, on_finished=None, on_error=None):
        if self.task:
            return False
        task = FassaarTask(work, self)
        self.task = task
        self.setWorking(True)
        self.status(status)
        task.status.connect(self.status)
        task.failure.connect(on_error or self.errorMessage)
        if on_value:
            task.value.connect(on_value)

        def finish():
            self.task = None
            self.setWorking(False)
            task.deleteLater()
            if on_finished:
                on_finished()

        task.finished.connect(finish)
        task.job.connect(self.receiveJob)
        task.start()
        return True

    def run(self):
        self.startBatch([line for line in self.lines if line.text(2).strip() and not line.text(1).strip()])

    def runLine(self, line=None):
        selected = line if line in self.lines else self.currentLine()
        self.startBatch([selected] if selected else [])

    def prepareLine(self):
        line = self.currentLine()
        self.startBatch([line] if line else [], prepare_only=True)

    def prepareRemaining(self):
        self.startBatch([line for line in self.lines if line.text(2).strip() and not line.text(1).strip()], prepare_only=True)

    def startBatch(self, lines, *, prepare_only=False):
        if self.task:
            return
        self.batch_lines = {index: line for index, line in enumerate(lines, 1) if line.text(2).strip()}
        inputs = [(index, line.text(2)) for index, line in self.batch_lines.items()]
        if not inputs:
            self.status('There are no eligible lines.')
            return
        if not prepare_only and self.autosaveEnabled() and self.current_file is None:
            self.saveAs()
        self.batch_total = len(inputs)
        self.batch_done = 0
        self.batch_successes = 0
        self.batch_warnings = 0
        self.batch_errors = []
        self.batch_save_error = None
        self.batch_preview = prepare_only
        self.stop_event = Event()
        rules = self.getRules()
        project_path = self.current_file if not prepare_only and self.autosaveEnabled() else None
        project = self.getExportData() if project_path else None
        row_numbers = {id(line): index for index, line in enumerate(self.lines)}
        project_rows = {number: row_numbers[id(line)] for number, line in self.batch_lines.items()}
        self.updateProgress(0, self.batch_total)

        def work(task):
            edits = None
            save_error = None

            def receive(identifier, report, error):
                nonlocal edits, save_error
                if project is not None and report is not None and error is None:
                    row = project['lines'][project_rows[identifier]]
                    if report['source_text'] == row['arabic']:
                        try:
                            if edits is None:
                                edits = edited_translations(read_project(project_path), project) if project_path.is_file() else {}
                            row.update(latin=report['translation'], report=report)
                            if 'total_seconds' in report.get('timings', {}):
                                row['time'] = report['timings']['total_seconds']
                            write_project(project_path, project)
                            if edits:
                                self.recordEdits(edits)
                                edits = {}
                            save_error = None
                        except (OSError, sqlite3.Error, ValueError) as failure:
                            save_error = jobs.error_message(failure)
                task.job.emit(identifier, report, error)

            jobs.run_jobs(
                inputs, self.options, rules=rules, prepare_only=prepare_only,
                on_result=receive, on_status=task.status.emit, stop_event=self.stop_event,
            )
            return save_error

        def remember_save_error(message):
            self.batch_save_error = message

        self.startTask(
            work, status='Preparing translation…', on_value=remember_save_error,
            on_finished=self.finishBatch, on_error=self.batch_errors.append,
        )

    def stopBatch(self):
        if self.stop_event is not None:
            self.stop_event.set()
            self.stop_action.setEnabled(False)
            self.status('Finishing the active lines. No more lines will be queued.')

    def receiveJob(self, identifier, report, error):
        line = self.batch_lines[identifier]
        self.batch_done += 1
        self.updateProgress(self.batch_done, self.batch_total)
        if error is not None:
            self.batch_errors.append(f'Line {self.lines.index(line) + 1}: {error}')
            return
        if line.text(2) != report['source_text']:
            self.batch_errors.append(f'Line {self.lines.index(line) + 1}: the source changed while it was running.')
            return
        self.batch_successes += 1
        if report['status'] == 'completed_with_warnings':
            self.batch_warnings += 1
        if self.batch_preview:
            self.preview_reports[line] = report
        else:
            self.applyReport(line, report)
        self.status(f'Processed {self.batch_done} of {self.batch_total} lines')

    def finishBatch(self):
        stopped = self.stop_event.is_set()
        self.stop_event = None
        preview_line = next(iter(self.batch_lines.values()), None) if self.batch_total == 1 else None
        self.batch_lines.clear()
        summary = f'{self.batch_successes}/{self.batch_total} lines ' + ('prepared' if self.batch_preview else 'translated')
        if self.batch_warnings:
            summary += f' · {self.batch_warnings} with warnings'
        if self.batch_errors:
            summary += f' · {len(self.batch_errors)} failed'
        if stopped:
            summary += ' · stopped'
        if not self.batch_preview and self.batch_successes:
            self.projectChanged()
        if self.batch_save_error:
            summary += ' · autosave incomplete'
        self.status(summary)
        if self.batch_errors or self.batch_save_error:
            details = list(self.batch_errors)
            if self.batch_save_error:
                details.append(f'Autosave: {self.batch_save_error}')
            self.displayText('Fassaar batch results', summary + '\n\n' + '\n\n'.join(details))
        elif self.batch_preview and preview_line is not None and self.batch_successes:
            self.showPromptPreview(preview_line)
        elif (not self.batch_preview and not stopped and self.batch_successes == self.batch_total
              and (not self.autosaveEnabled() or self.current_file)):
            self.batchCompleted()

    def batchCompleted(self):
        pass

    def showConfig(self):
        self.startTask(
            lambda _: jobs.public_config(self.options), status='Reading configuration…',
            on_value=lambda value: self.displayText('Effective configuration', json.dumps(value, indent=2, ensure_ascii=False)),
        )

    def listLexicons(self):
        self.startTask(
            lambda _: jobs.list_lexicons(self.options), status='Reading lexicon sources…',
            on_value=lambda value: self.displayText('Lexicon sources', '\n'.join(f'{row["slug"]} · {row["name"]}' for row in value)),
        )

    def configureIndexes(self):
        from fassaar.widgets.fassaar_setup import Setup
        from fassaar_engine.indexes import build_local
        from fassaar_engine.report_v2.frequency import default_path
        from fassaar_engine import DEFAULT_INDEX, DEFAULT_LEXICON

        dialog = Setup(self.options, self)
        if not dialog.exec():
            return
        level, device, screening, model = dialog.selection()
        self.preferences.setValue("setup/edition3", True)
        self.options.update(screen_provider=screening, screen_model=model)
        self.saveOptions()
        if level == "later":
            return

        def build(task):
            notify = task.status.emit
            build_local(level if level != "semantic" else "morphology", notify)
            if level == "semantic":
                from fassaar_engine.semantic_setup import shortlist
                shortlist(device, notify)

        def ready(_):
            if Path(self.options["lexicon_db"]) == DEFAULT_LEXICON:
                self.options.update(lexicon_index=str(DEFAULT_INDEX), frequency_list=str(default_path()),
                                    semantic_mode="auto" if level == "semantic" else "off")
                self.saveOptions()
                self.status("Index setup completed.")
            else:
                self.status("Bundled indexes ready. Your custom dictionary is still selected.")

        self.startTask(build, status="Building local indexes…", on_value=ready)

    def rebuildIndex(self):
        self.startTask(
            lambda _: jobs.rebuild_index(self.options), status='Rebuilding search index…',
            on_value=lambda path: self.status(f'Search index rebuilt at {path}'),
        )

    def updateProgress(self, done, total):
        self.progressBar.setMaximum(max(1, total))
        self.progressBar.setValue(done)
        self.progressBar.setFormat(f'{done}/{total} (%p%)')

    def protectedPaths(self):
        configured = {Path(self.options[key]).resolve() for key in ('config', 'lexicon_db', 'lexicon_index', 'frequency_list')}
        return configured | self.input_paths | ({self.current_file} if self.current_file else set())

    @staticmethod
    def reportMadeStale(line, report):
        return report and (report.get('source_text') != line.text(2) or (
            'translation' in report and report['translation'] != line.text(1)
        ))

    def warnIfStale(self, line, report):
        if self.reportMadeStale(line, report):
            QMessageBox.information(self, 'Earlier version', 'This report describes the source or translation before it was edited.')

    def showReport(self, report):
        if self.report_directory is None:
            self.report_directory = TemporaryDirectory(prefix='fassaar-reports-')
        target = Path(self.report_directory.name) / f'fassaar-{uuid4().hex}.html'
        self.startTask(
            lambda _: export_report(report, target, showcase=self.options['showcase']),
            status='Rendering report…', on_value=self.showRenderedReport,
        )

    def showRenderedReport(self, path):
        try:
            open_saved_html(path)
            self.status('Report opened in your browser.')
        except (OSError, ValueError) as error:
            self.errorMessage(error)

    def lineReport(self, line=None, *, preview=False):
        line = line if line in self.lines else self.currentLine()
        report = (self.preview_reports.get(line) if preview else line.report) if line else None
        if report is None:
            self.status('There is no prompt preview for this line.' if preview else 'There is no report for this line.')
        else:
            self.warnIfStale(line, report)
        return report

    def showLineReport(self, line=None):
        report = self.lineReport(line)
        if report is not None:
            self.showReport(report)

    def showPromptPreview(self, line=None):
        report = self.lineReport(line, preview=True)
        if report is not None:
            self.showReport(report)

    def exportLineReport(self):
        self.chooseReportExport(self.lineReport())

    def exportPromptPreview(self):
        self.chooseReportExport(self.lineReport(preview=True))

    def exportOpenedReport(self):
        if self.opened_report is None:
            self.status('Open a saved report first.')
        else:
            self.chooseReportExport(self.opened_report)

    def chooseReportExport(self, report):
        if report is None:
            return
        formats = ('Full HTML (*.html)', 'Showcase HTML (*.html)', 'Full JSON (*.json)')
        path, selected = QFileDialog.getSaveFileName(self, 'Export report', '', ';;'.join(formats))
        if not path:
            return
        target = Path(path)
        json_selected = selected == formats[2]
        allowed = {'.json'} if json_selected else {'.html', '.htm'}
        if target.suffix and target.suffix.lower() not in allowed:
            self.errorMessage('The file extension must match the selected export format.')
            return
        if not target.suffix:
            target = target.with_suffix('.json' if json_selected else '.html')
        self.startTask(
            lambda _: export_report(report, target, showcase=selected == formats[1], protected_paths=self.protectedPaths()),
            status='Exporting report…', on_value=lambda output: self.status(f'Exported report to {output}'),
        )

    def exportProjectReports(self):
        self.chooseBatchExport()

    def exportPreviews(self):
        self.chooseBatchExport(preview=True)

    def chooseBatchExport(self, *, preview=False):
        reports = []
        stale = 0
        for index, line in enumerate(self.lines, 1):
            report = self.preview_reports.get(line) if preview else line.report
            if report is not None:
                stale += bool(self.reportMadeStale(line, report))
                reports.append((f'{"preview" if preview else "line"}-{index:06d}', report))
        if not reports:
            self.status('There are no reports to export.')
            return
        if stale:
            QMessageBox.information(self, 'Earlier versions', f'{stale} reports describe versions before they were edited.')
        directory = QFileDialog.getExistingDirectory(self, 'Export reports to a directory')
        if directory:
            self.startTask(
                lambda _: export_reports(reports, directory, showcase=self.options['showcase'], protected_paths=self.protectedPaths()),
                status='Exporting reports…', on_value=lambda paths: self.status(f'Exported {len(paths)} files to {directory}'),
            )

    def openSavedReport(self):
        path, _ = QFileDialog.getOpenFileName(self, 'Open Fassaar report', '', 'Fassaar reports (*.json *.html *.htm)')
        if not path:
            return

        loaded_report = None

        def loaded(report):
            nonlocal loaded_report
            loaded_report = report
            self.opened_report = report
            self.input_paths.add(Path(path).resolve())

        def show_loaded():
            if loaded_report is not None:
                self.showReport(loaded_report)

        self.startTask(
            lambda _: load_report(path, strict=self.options['strict_citations']),
            status='Reading report and validating citations offline…', on_value=loaded, on_finished=show_loaded,
        )

    def viewSavedHtml(self):
        path, _ = QFileDialog.getOpenFileName(self, 'View saved Fassaar HTML', '', 'HTML reports (*.html *.htm)')
        if path:
            self.showRenderedReport(Path(path))

    def closeEvent(self, event):
        if self.task:
            self.stopBatch()
            event.ignore()
            return
        super().closeEvent(event)

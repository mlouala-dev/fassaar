"""The Fassaar desktop editor and its compact translation window."""

import os
import smtplib
import subprocess
import sys
from email.message import EmailMessage
from functools import partial

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QGuiApplication, QIcon, QPixmap, QTextCursor
from PyQt6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QHBoxLayout, QLabel, QMessageBox,
    QProgressBar, QPushButton, QScrollArea, QSizePolicy, QSpacerItem, QSplashScreen,
    QStatusBar, QTabWidget, QTextEdit, QVBoxLayout, QWidget,
)

from . import fassaar_jobs as jobs
from .config import Config
from .virtual.line import Line
from .widgets.fassaar_window import MainWindow
from .widgets.generics import StickyScrollBar
from .widgets.interface import AdvancedTextEdit, Reader_LineBlock, Writer_LineBlock


class AdvancedWindow(MainWindow):
    def __init__(self):
        super().__init__()

        # Main vertical layout
        self.writer_widget = QWidget()
        self.L_writer = QVBoxLayout()
        self.writer_widget.setLayout(self.L_writer)

        # Button to add new lines
        WL_buttons = QHBoxLayout()
        add_button = QPushButton("➕ Add Line")
        clean_button = QPushButton("Clean")
        self.autosave = QCheckBox('Auto')
        self.autosave.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Expanding)
        open_button = QPushButton("📂 Open")
        save_button = QPushButton("💾 Save")
        save_button.clicked.connect(lambda: self.saveFSR())

        WL_buttons.addWidget(add_button)
        WL_buttons.addWidget(open_button)
        WL_buttons.addWidget(save_button)
        WL_buttons.addWidget(self.autosave)
        WL_buttons.setStretchFactor(self.autosave, 0)
        WL_buttons.setStretchFactor(add_button, 1)
        WL_buttons.setStretchFactor(save_button, 1)
        WL_buttons.addWidget(clean_button)

        self.autosave.setChecked(True)

        self.run_button = QPushButton("🖊 Run")
        self.L_writer.addLayout(WL_buttons)

        self.WT_rules = AdvancedTextEdit()
        self.WT_rules.setPlaceholderText('Base rules')
        self.L_writer.addWidget(self.WT_rules)
        self.WT_rules.updateSize()

        self.W_writerContainer = QWidget()
        self.L_writerLayout = QVBoxLayout()
        self.L_writerLayout.setSpacing(0)
        self.L_writerLayout.setContentsMargins(0, 0, 0, 0)

        W_spacer = QSpacerItem(40, 100, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.L_writerLayout.addSpacerItem(W_spacer)
        self.W_writerContainer.setLayout(self.L_writerLayout)

        self.W_writer_scrollArea = QScrollArea()
        self.W_writer_scrollArea.setWidgetResizable(True)
        self.W_writer_scrollArea.setWidget(self.W_writerContainer)
        self.W_writer_scrollArea.setVerticalScrollBar(StickyScrollBar())
        self.W_writer_scrollArea.setContentsMargins(0, 0, 0, 0)

        self.L_writer.addWidget(self.W_writer_scrollArea, 1)
        self.L_writer.addWidget(self.run_button)

        self.reader_widget = QWidget()
        self.L_reader = QVBoxLayout()
        self.reader_widget.setLayout(self.L_reader)

        # Button to add new lines
        buttons = QHBoxLayout()
        save_button = QPushButton("💾 Save")
        save_button.clicked.connect(lambda: self.saveFSR())
        buttons.addWidget(save_button)

        self.W_readerContainer = QWidget()
        self.L_readerLayout = QVBoxLayout()
        self.L_readerLayout.setSpacing(0)
        self.L_readerLayout.setContentsMargins(0, 0, 0, 0)

        W_spacer = QSpacerItem(40, 100, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.L_readerLayout.addSpacerItem(W_spacer)
        self.W_readerContainer.setLayout(self.L_readerLayout)

        self.W_reader_scrollArea = QScrollArea()
        self.W_reader_scrollArea.setWidgetResizable(True)
        self.W_reader_scrollArea.setWidget(self.W_readerContainer)
        self.W_reader_scrollArea.setVerticalScrollBar(StickyScrollBar())
        self.W_reader_scrollArea.setContentsMargins(0, 0, 0, 0)

        self.L_reader.addLayout(buttons, 0)
        self.L_reader.addWidget(self.W_reader_scrollArea, 1)

        self.widget = QTabWidget()
        self.widget.addTab(self.writer_widget, "🖊 Writer")
        self.widget.addTab(self.reader_widget, "📃 Overview")

        self.widget.currentChanged.connect(self.tabChanged)

        self.setCentralWidget(self.widget)

        # List to store the text areas
        self.reader_lines = []

        self.statusbar = QStatusBar()
        self.progressBar = QProgressBar()
        self.progressBar.setValue(0)
        self.progressBar.setTextVisible(True)
        self.progressBar.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

        self.progressBar.setMinimumWidth(140)
        self.statusbar.addPermanentWidget(self.progressBar)

        # Connect the button to the add_line function
        add_button.clicked.connect(lambda: self.addLine())
        clean_button.clicked.connect(self.clearEditor)
        open_button.clicked.connect(lambda: self.loadFSR())

        self.run_button.clicked.connect(self.run)
        # Function to add a new line
        self.addLine()
        self.setStatusBar(self.statusbar)

        self.edit_controls = (add_button, clean_button, open_button, self.run_button, self.autosave)
        QApplication.instance().focusChanged.connect(self.trackFocus)


    def autosaveEnabled(self):
        return self.autosave.isChecked()

    def getRules(self):
        return self.WT_rules.projectText()

    def setRules(self, rules):
        self.WT_rules.setPlainText(rules)

    def setWorking(self, working):
        super().setWorking(working)
        for control in self.edit_controls:
            control.setEnabled(not working)
        self.WT_rules.setReadOnly(working)
        for line in self.lines + self.reader_lines:
            line.t1.setReadOnly(working)
            line.t2.setReadOnly(working)
        for line in self.lines:
            line.delete_button.setEnabled(not working)
            line.run_button.setEnabled(not working)

    def applyReport(self, line, report):
        line.report = report
        line.time = report.get('timings', {}).get('total_seconds', line.time)
        self.setTranslation(line, report['translation'])
        line.report_button.setEnabled(True)

    @staticmethod
    def setTranslation(line, text):
        line.setText(1, text)
        line.t1.setEnabled(bool(text.strip() or line.text(2).strip()))
        line.t1.applyTheme('success' if text.strip() else 'waiting')

    def trackFocus(self, _old, widget):
        while widget is not None and widget is not self:
            if isinstance(widget, Writer_LineBlock):
                if widget in self.lines:
                    self.selected_line = widget
                return
            if isinstance(widget, Reader_LineBlock):
                if widget in self.reader_lines:
                    self.selected_line = self.lines[self.reader_lines.index(widget)]
                return
            widget = widget.parentWidget()

    def revealLine(self, line):
        self.widget.setCurrentIndex(0)
        self.W_writer_scrollArea.ensureWidgetVisible(line)
        line.t2.setFocus()

    def projectChanged(self):
        if self.widget.currentIndex() == 1:
            self.tabChanged(1)

    def tabChanged(self, index):
        if index != 1:
            return
        for reader in self.reader_lines:
            self.L_readerLayout.removeWidget(reader)
            reader.deleteLater()
        self.reader_lines.clear()

        for line in self.lines:
            reader = Reader_LineBlock()
            reader.setText(2, line.text(2))
            self.setTranslation(reader, line.text(1))
            reader.t1.setReadOnly(bool(self.task))
            reader.t2.setReadOnly(bool(self.task))
            reader.report_button.setEnabled(line.report is not None)
            reader.reportRequested.connect(partial(self.showLineReport, line))
            reader.lookupRequested.connect(partial(self.lookupReaderWord, reader))
            reader.t1.textUpdated.connect(partial(self.setTranslation, line))
            reader.t2.textUpdated.connect(partial(line.setText, 2))
            self.L_readerLayout.insertWidget(self.L_readerLayout.count() - 1, reader)
            self.reader_lines.append(reader)
            reader.updateSizes()

    def lookupReaderWord(self, reader, word):
        if self.task:
            return
        reader.setDefinitions('Looking up definitions…')

        def show(catalogue):
            if reader not in self.reader_lines or reader.help.isHidden():
                return
            if reader.selectedWord() != word:
                reader.scheduleLookup()
                return
            definitions = []
            for block in catalogue.get('blocks', ()):
                source = block.get('lexicon_name') or block.get('lexicon_slug') or ''
                name = block.get('headword') or word
                definition = block.get('definition', '')
                definitions.append(f'{name} — {source}\n{definition}' if source else f'{name}\n{definition}')
            reader.setDefinitions('\n\n'.join(definitions) or f'No definitions found for {word}.')

        self.startTask(
            lambda _: jobs.lookup_word(self.options, word),
            status='Looking up a lexicon entry…', on_value=show,
            on_error=reader.setDefinitions,
        )

    def pastingText(self, line):
        if self.task:
            return
        text = QGuiApplication.clipboard().text()
        if text.strip():
            self.addTexts(text.splitlines(), after=line)
            if self.autosaveEnabled() and self.current_file:
                self.saveFSR()

    def addTexts(self, texts, after=None):
        position = self.lines.index(after) + 1 if after in self.lines else len(self.lines)
        anchor = self.lines[position - 1] if position else None
        for text in texts:
            if not text.strip():
                continue
            if anchor is not None and not anchor.text(1) and not anchor.text(2) and anchor.report is None:
                anchor.setText(2, text)
            else:
                anchor = self.addLine(position, text)
                position += 1
            self.selected_line = anchor

    def changeFocus(self, line, column, reverse):
        destination = self.lines.index(line) + (-1 if reverse else 1)
        if 0 <= destination < len(self.lines):
            self.lines[destination].getTextArea(column).setFocus()

    def mergeLines(self, line, operation):
        if self.task:
            return
        index = self.lines.index(line)
        cursor = line.t2.textCursor()
        if operation == 'return':
            prefix = QTextCursor(cursor)
            prefix.movePosition(QTextCursor.MoveOperation.Start, QTextCursor.MoveMode.KeepAnchor)
            offset = len(prefix.selectedText())
            if 0 < offset < len(line.text(2)):
                source = line.text(2)
                self.addLine(index + 1, source[offset:].lstrip())
                line.setText(2, source[:offset].rstrip())
                self.setTranslation(line, '')
                line.stemmed_sentence = None
                line.t2.moveCursor(QTextCursor.MoveOperation.End)
            elif offset == len(line.text(2)):
                self.addLine(index + 1).t2.setFocus()
        elif operation == 'delete' and index + 1 < len(self.lines):
            self.joinLines(line, self.lines[index + 1])
        elif operation == 'backspace' and index > 0:
            previous = self.lines[index - 1]
            self.joinLines(previous, line)
            previous.t2.setFocus()

    def joinLines(self, first, second):
        first.setText(2, first.text(2).rstrip() + ' ' + second.text(2).lstrip())
        if first.text(1) and second.text(1):
            self.setTranslation(first, first.text(1).rstrip() + ' ' + second.text(1).lstrip())
        first.stemmed_sentence = None
        self.removeLine(second)

    def addLine(self, position=None, text=None):
        position = len(self.lines) if position is None else position
        line = Writer_LineBlock()
        line.run_button.clicked.connect(lambda: self.runLine(line))
        line.report_button.clicked.connect(lambda: self.showLineReport(line))
        line.tabEvent.connect(partial(self.changeFocus, line))
        line.t2.pasteEvent.connect(partial(self.pastingText, line))
        line.t2.modified.connect(partial(self.mergeLines, line))
        line.t2.textUpdated.connect(lambda source: line.t1.setEnabled(bool(source.strip() or line.text(1))))
        line.delete_button.clicked.connect(lambda: self.removeLine(line))
        self.L_writerLayout.insertWidget(position, line)
        self.lines.insert(position, line)
        if text is not None:
            line.setText(2, text)
        line.updateSizes()
        return line

    def removeLine(self, line):
        self.lines.remove(line)
        self.preview_reports.pop(line, None)
        if self.selected_line is line:
            self.selected_line = None
        self.L_writerLayout.removeWidget(line)
        line.deleteLater()

    def clearEditor(self):
        if QMessageBox.question(self, 'Clear project text', 'Remove all lines from the editor?') == QMessageBox.StandardButton.Yes:
            self.replaceLines([])
            self.projectChanged()

    def replaceLines(self, rows):
        for line in self.lines[:]:
            self.removeLine(line)
        for data in rows:
            line = self.addLine(text=data['arabic'])
            self.setTranslation(line, data['latin'])
            line.stemmed_sentence = data.get('stem')
            line.time = data.get('time', -1)
            line.tokens = data.get('tokens', -1)
            line.report = data.get('report')
            line.report_button.setEnabled(line.report is not None)
        if not self.lines:
            self.addLine()


class MinimalWindow(MainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowIcon(QIcon(Config.getLocalPath('rsc', 'splash_mini.png')))

        widget = QWidget()

        layout = QVBoxLayout()
        layout.setContentsMargins(0, 0, 0, 0)
        cols = QHBoxLayout()
        cols.setContentsMargins(0, 0, 0, 0)
        icon = QLabel()
        pixmap = QPixmap(Config.getLocalPath('rsc', 'splash_mini.png'))
        pixmap = pixmap.scaledToHeight(100, Qt.TransformationMode.SmoothTransformation)
        icon.setPixmap(pixmap)

        self.statusText = QLabel('')
        self.subStatusText = QLabel('')

        self.progressBar = QProgressBar()
        self.progressBar.setTextVisible(False)
        self.subProgressBar = QProgressBar()
        self.progressBar.setFixedHeight(20)
        self.subProgressBar.setFixedHeight(20)
        self.subProgressBar.setTextVisible(False)

        cols.addWidget(icon, 0)
        lines = QVBoxLayout()
        lines.addWidget(self.statusText, 1)
        lines.addWidget(self.subStatusText, 1)
        lines.addWidget(self.progressBar, 1)
        lines.addWidget(self.subProgressBar, 1)
        cols.addLayout(lines, 1)

        options = QVBoxLayout()
        self.WC_after = QComboBox()
        self.WC_after.addItems(['', 'Hibernate', 'Mail', 'Sound'])
        self.WC_after.setToolTip('Action after a successfully completed batch')
        self.WB_start = QPushButton('🖊 Run')
        self.WB_detail = QPushButton('Details')
        self.WB_detail.setCheckable(True)
        self.WB_start.clicked.connect(self.run)
        self.WB_start.setFixedHeight(45)
        options.addWidget(self.WB_start)
        options.addWidget(self.WC_after)
        options.addWidget(self.WB_detail)
        cols.addLayout(options, 0)
        layout.addLayout(cols)

        widget.setLayout(layout)
        self.setCentralWidget(widget)
        self.setFixedHeight(146)
        self.setFixedWidth(500)

        self.detail = QTextEdit()
        self.detail.setReadOnly(True)
        self.detail.setFixedHeight(90)
        self.detail.hide()
        self.WB_detail.clicked.connect(self.toggleDetail)
        layout.addWidget(self.detail)

        self.rule = ''

    def toggleDetail(self, state:bool):
        self.detail.setVisible(state)
        self.setFixedHeight(246 if state else 146)


    def autosaveEnabled(self):
        return True

    def getRules(self):
        return self.rule

    def setRules(self, rules):
        self.rule = rules

    def status(self, message):
        self.statusText.setText(message)
        self.statusText.setToolTip(message)

    def setWorking(self, working):
        super().setWorking(working)
        self.WB_start.setEnabled(not working)
        self.WC_after.setEnabled(not working)

    def updateProgress(self, done, total):
        super().updateProgress(done, total)
        self.subProgressBar.setRange(0, int(done == total))
        self.subProgressBar.setValue(int(done == total))

    def applyReport(self, line, report):
        line.report = report
        line.latin = report['translation']
        line.time = report.get('timings', {}).get('total_seconds', line.time)
        self.selected_line = line
        self.detail.setPlainText(line.latin)

    def projectChanged(self):
        translated = sum(bool(line.latin.strip()) for line in self.lines)
        self.subStatusText.setText(f'{translated}/{len(self.lines)} lines translated')
        self.subProgressBar.setRange(0, 1)
        self.subProgressBar.setValue(int(translated == len(self.lines) and translated > 0))

    def revealLine(self, line):
        self.detail.setPlainText(line.latin or line.arabic)
        self.WB_detail.setChecked(True)
        self.toggleDetail(True)

    def addTexts(self, texts):
        for text in texts:
            if text.strip():
                self.selected_line = Line(text)
                self.lines.append(self.selected_line)

    def replaceLines(self, rows):
        self.lines = [
            Line(row['arabic'], row['latin'], row.get('stem'), row.get('time', -1),
                 row.get('tokens', -1), row.get('report'))
            for row in rows
        ]
        self.selected_line = None
        self.detail.clear()

    def batchCompleted(self):
        if any(line.arabic.strip() and not line.latin.strip() for line in self.lines):
            return
        choice = self.WC_after.currentText()
        if choice == 'Sound':
            QApplication.beep()
        elif choice == 'Hibernate':
            try:
                subprocess.Popen(['shutdown', '/h'], creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            except OSError as error:
                self.errorMessage(error)
        elif choice == 'Mail':
            self.startTask(lambda _: self.sendCompletionMail(), status='Sending completion email…',
                           on_value=lambda _: self.status('Completion email sent.'))

    def sendCompletionMail(self):
        account = os.environ.get('FASSAAR_SMTP_USER')
        password = os.environ.get('FASSAAR_SMTP_PASSWORD')
        recipient = os.environ.get('FASSAAR_SMTP_TO')
        host = os.environ.get('FASSAAR_SMTP_HOST')
        if not all((account, password, recipient, host)):
            raise ValueError('Set FASSAAR_SMTP_HOST, FASSAAR_SMTP_USER, FASSAAR_SMTP_PASSWORD and FASSAAR_SMTP_TO.')
        try:
            port = int(os.environ.get('FASSAAR_SMTP_PORT', '587'))
            message = EmailMessage()
            message['From'] = account
            message['To'] = recipient
            name = self.current_file.name if self.current_file else 'Fassaar project'
            message['Subject'] = f'{name} translated'
            message.set_content(f'{len(self.lines)} lines finished.')
            with smtplib.SMTP(host, port, timeout=30) as server:
                server.starttls()
                server.login(account, password)
                server.send_message(message)
        except (OSError, ValueError, smtplib.SMTPException):
            raise RuntimeError('Could not send the completion email. Check the SMTP settings.') from None


def main():
    app = QApplication(sys.argv)
    args = sys.argv[1:]
    minimal = 'minimal' in args or '--minimal' in args
    paths = [arg for arg in args if arg not in ('minimal', '--minimal')]
    pixmap = QPixmap(Config.getLocalPath('rsc', 'splash.png'))
    splash = QSplashScreen(pixmap.scaledToWidth(
        app.primaryScreen().geometry().height() // 3,
        Qt.TransformationMode.SmoothTransformation,
    ))
    splash.show()
    app.processEvents()
    window = MinimalWindow() if minimal else AdvancedWindow()
    window.show()
    if not window.preferences.value("setup/edition3", False, type=bool):
        from PyQt6.QtCore import QTimer
        QTimer.singleShot(0, window.configureIndexes)
    if paths:
        window.loadFSR(paths[0])
    splash.finish(window)
    return app.exec()

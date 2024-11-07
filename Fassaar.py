from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from functools import partial
import json
import smtplib
import sys
import os
import time
import traceback
from typing import List, Union

from PyQt6.QtWidgets import *
from PyQt6.QtCore import *
from PyQt6.QtGui import *

from logger import LOG_INFO
from rsc.generics import silent_call
from virtual.line import Line
from virtual.llm import LLM_Process

app = QApplication(sys.argv)
pixmap = QPixmap("rsc/splash.png")
pixmap = pixmap.scaledToWidth(app.screens()[0].geometry().height()//3, Qt.TransformationMode.SmoothTransformation)

splash = QSplashScreen(pixmap)
splash.show()

from config import Config
from core import advanced_translate, collect, find_word, format_request, split_sentence, stem_sentence
from widgets.generics import StickyScrollBar
from widgets.interface import Writer_LineBlock, Reader_LineBlock, AdvancedTextEdit


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        
        self.setTitle()
        self.setWindowIcon(QIcon("rsc/splash.png"))

        self.current_file = None
    
    def startWSL(self):
        silent_call(f"wsl.exe", "-d", "Ubuntu", "-u", "root", "service" , f"atom_brain", "start", '1', 'fassaar')

    def stopWSL(self):
        silent_call(f"wsl.exe", "-d", "Ubuntu", "-u", "root", "service" , f"atom_brain", "stop")

    def errorMessage(self, e:Exception):
        tb = ''.join(traceback.format_exception(e))
        QMessageBox.critical(None, "Error", f"An error occured :\n\n {tb}")

    def autosaveEnabled(self):
        pass

    def loadFSR(self, file_path=None):
        if not self.current_file and not file_path:
            fileName, _ = QFileDialog.getOpenFileName(self, "Open FSR File", "", "FSR Files (*.fsr)")
            if fileName:
                self.current_file = fileName

        elif file_path:
            fileName = file_path
        
        else:
            fileName = self.current_file
        
        if fileName:
            self.setTitle()
            return fileName
    
    def setTitle(self):
        try:
            self.setWindowTitle(f'Fassaar - {os.path.basename(self.current_file)}')
        except:
            self.setWindowTitle('Fassaar')

    def getExportData(self):
        pass

    def saveFSR(self, file_path=None):
        if not isinstance(file_path, str):
            file_path = None

        if not self.current_file and not file_path:
            fileName, _ = QFileDialog.getSaveFileName(self, "Save FSR File", "", "FSR Files (*.fsr)")
            if fileName:
                self.current_file = fileName

        elif file_path:
            fileName = file_path
        
        else:
            fileName = self.current_file

        if fileName:
            data = self.getExportData()

            with open(fileName, 'w', encoding='utf-8') as file:
                json.dump(data, file)

            self.setTitle()



class AdvancedWindow(MainWindow):
    lines: List[Writer_LineBlock]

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
        save_button.clicked.connect(self.saveFSR)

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
        save_button.clicked.connect(self.saveFSR)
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
        # self.widget.setCurrentIndex(1)

        self.widget.currentChanged.connect(self.tabChanged)
    
        self.setCentralWidget(self.widget)
    
        # List to store the text areas
        self.lines = []
        self.reader_lines = []

        self.statusbar = QStatusBar()
        self.progress = QProgressBar()
        self.progress.setValue(0)
        self.progress.setTextVisible(True)
        self.progress.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

        self.statusbar.addWidget(self.progress)

        # Connect the button to the add_line function
        add_button.clicked.connect(self.addLine)
        clean_button.clicked.connect(self.cleanLines)
        save_button.clicked.connect(self.saveFSR)
        open_button.clicked.connect(self.loadFSR)

        self.run_button.clicked.connect(self.run)
        # Function to add a new line
        self.addLine()
        self.setStatusBar(self.statusbar)
    
    def autosaveEnabled(self):
        return self.autosave.isChecked()

    def run(self):
        if self.autosaveEnabled() and not self.current_file:
            self.saveFSR()

        self.progress.setFormat('Shutting down WSL...')
        
        self.stopWSL()
        self.progress.setValue(0)

        def finalize(idx: int, txt: str):
            self.lines[idx].setText(1, txt)
            self.lines[idx].time = time.time() - self.lines[idx].time
            self.lines[idx].t1.setDisabled(False)
            self.lines[idx].t1.applyTheme('success')
            QApplication.processEvents()

            if self.autosaveEnabled():
                self.saveFSR()
        
        def intermediate(idx: int, text: str):
            print(text)
            self.lines[idx].t1.clear()
            QApplication.processEvents()

        def progression(idx: int, text: str):
            self.lines[idx].t1.insertPlainText(text)
            QApplication.processEvents()

        total = sum(map(lambda x: len(x.t2.toPlainText()), self.lines))
        progress = 0

        for i, line in enumerate(self.lines):
            line.updateSizes()
            progress += len(line.t2.toPlainText())
            self.progress.setValue(int(progress / total * 100))
            self.progress.setFormat(f'{progress}/{total} ({int(progress/total*100)}%)')
            
            if line.stemmed_sentence or len(line.t1.toPlainText()):
                continue
            
            self.W_writer_scrollArea.ensureWidgetVisible(line, yMargin=50)
            QApplication.processEvents()

            line.stemmed_sentence = stem_sentence(line.t2.toPlainText())
            line.t1.applyTheme('pending')
            
        progress = 0
        
        self.saveFSR()

        self.progress.setFormat('Starting WSL...')
        self.startWSL()
        
        for i, line in enumerate(self.lines):
            line.time = time.time()
            line.delete_button.setDisabled(True)
            progress += len(line.t2.toPlainText())
            self.progress.setValue(int(progress / total * 100))
            self.progress.setFormat(f'{progress}/{total} ({int(progress/total*100)}%)')
            
            if len(line.t1.toPlainText()):
                continue
            
            self.W_writer_scrollArea.ensureWidgetVisible(line, yMargin=50)
            QApplication.processEvents()
            
            _, cleaned_sentence, words = split_sentence(line.t2.toPlainText(), line.stemmed_sentence)
            collection = collect(words, cleaned_sentence)
            content = format_request(collection, cleaned_sentence, self.WT_rules.toPlainText())
            
            try:
                line.tokens = LLM_Process.get_token_count(content)

            except Exception as e:
                self.errorMessage(e)

            context_size = min(line.tokens, Config.LLM['max_ctx_size'])

            advanced_translate(
                line.t2.toPlainText(),
                stemmed_sentence=line.stemmed_sentence,
                # process_flow=True,
                output_fn=partial(finalize, i),
                error_fn=self.errorMessage,
                writing_fn=partial(progression, i),
                intermediate_fn=partial(intermediate, i),
                intermediate_writing_fn=partial(progression, i),
                lang='french',
                base_rules=self.WT_rules.toPlainText(),
                context_size=context_size
            )

    def tabChanged(self, tabIndex: int):
        if tabIndex == 1:
            if not self.current_file:
                self.loadFSR()
            else:
                self.saveFSR()
            
            for line in self.reader_lines:
                line.deleteLater()
            self.reader_lines.clear()

            for line in self.lines:
                reader_line = Reader_LineBlock()
                t1 = line.t1.toPlainText()
                reader_line.setText(1, t1)
                reader_line.setText(2, line.t2.toPlainText())
                reader_line.stemmed_sentence = line.stemmed_sentence
                self.L_readerLayout.addWidget(reader_line)

                if len(t1):
                    reader_line.t1.applyTheme('success')
                reader_line.t1.setDisabled(False)

                self.reader_lines.append(reader_line)
                reader_line.updateSizes()

            QApplication.processEvents()

            for line in self.reader_lines:
                line.updateSizes()

    def pastingText(self):
        clipboard = QGuiApplication.clipboard()
        mimeData = clipboard.mimeData()

        if mimeData.hasText():
            text = mimeData.text()
            lines = filter(lambda x: len(x.strip()), text.splitlines())
            for line in lines:
                if len(self.lastLine().t2.toPlainText()):
                    self.addLine()
                self.lastLine().setText(2, line)
                self.lastLine().t1.setFixedHeight(self.lastLine().t2.height())

        if self.autosaveEnabled():
            self.saveFSR('autosave.fsr')

    def lastLine(self) -> Writer_LineBlock:
        return self.lines[-1]

    def addLine(self):
        line = Writer_LineBlock()
        line.t2.pasteEvent.connect(self.pastingText)
        line.delete_button.clicked.connect(partial(self.lines.remove, line))
        self.L_writerLayout.insertWidget(len(self.lines) + 1, line)
        # Add the text areas to the list
        self.lines.append(line)
        line.updateSizes()

        return line

    def cleanLines(self):
        for line in self.lines:
            line.deleteLater()
        self.lines.clear()

    def loadFSR(self, file_path=None):
        fileName = super().loadFSR(file_path)
        
        if fileName:
            self.cleanLines()

            datas = json.load(open(fileName, 'r', encoding='utf-8'))
            self.WT_rules.setPlainText(datas['base_rule'])
            
            for data in datas['lines']:
                line = self.addLine()

                if isinstance(data, list):
                    data = {
                        'latin': data[0],
                        'arabic': data[1],
                    }

                if 'stem' in data:
                    line.stemmed_sentence = data['stem']
                
                if 'time' in data:
                    line.time = data['time']

                line.setText(2, data['arabic'])

                if len(data['latin']):
                    line.setText(1, data['latin'])
                    line.t1.applyTheme('success')
                    line.t1.setDisabled(False)

    def getExportData(self):
        return {
            'base_rule': self.WT_rules.toPlainText(),
            'lines': [l.export() for l in self.lines]
        }


class MinimalWindow(MainWindow):
    lines: Union[Line]

    def __init__(self):
        super().__init__()
        self.setWindowIcon(QIcon("rsc/splash_mini.png"))

        widget = QWidget()

        layout = QVBoxLayout()
        layout.setContentsMargins(0, 0, 0, 0)
        cols = QHBoxLayout()
        cols.setContentsMargins(0, 0, 0, 0)
        icon = QLabel()
        pixmap = QPixmap("rsc/splash_mini.png")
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
        self.setFixedHeight(120)
        self.setFixedWidth(500)

        self.detail = QTextEdit()
        self.detail.setReadOnly(True)
        self.detail.setFixedHeight(90)
        self.detail.hide()
        self.WB_detail.clicked.connect(self.toggleDetail)
        layout.addWidget(self.detail)

        self.rule = ''
        self.lines = []
    
    def toggleDetail(self, state:bool):
        self.detail.setVisible(state)
        self.setFixedHeight(220 if state else 120)

    def run(self):
        self.statusText.setText('Shutting down WSL...')
        self.subStatusText.setText('')
        
        self.stopWSL()
        self.progressBar.setValue(0)
        self.subProgressBar.setValue(0)

        def finalize(idx: int, txt: str):
            self.lines[idx].latin = txt
            self.lines[idx].progress = 0
            self.lines[idx].time = time.time() - self.lines[idx].start_time
            self.subProgressBar.setValue(100)
            self.detail.setPlainText(txt)
            
            QApplication.processEvents()

            self.saveFSR()

            if len(list(self.dones())) == len(self.lines):
                filename = os.path.basename(self.current_file)
                self.statusText.setText(f'Finished in {Line.human_readable_time(sum(l.time for l in self.lines))}')
                self.subStatusText.setText('')
                self.progressBar.setValue(100)
                self.subProgressBar.setValue(100)
                QApplication.processEvents()

                if  self.WC_after.currentText() != '':
                    if self.WC_after.currentText() == 'Hibernate':
                        silent_call('shutdown', '/h')
                        
                    elif self.WC_after.currentText() == 'Mail':
                        recipient_email = 'redacted@example.invalid'

                        smtp_server = "ssl0.ovh.net"
                        smtp_port = 587
                        account = "redacted@example.invalid"
                        password = "REDACTED"

                        msg = MIMEMultipart()
                        msg['From'] = account
                        msg['To'] = recipient_email
                        msg['Subject'] = f'🤖 {filename} translated !'
                        msg.attach(MIMEText(f'<h1>{filename} done</h1><p>{len(self.lines)} lines finished in {Line.human_readable_time(sum(l.time for l in self.lines))}.</p>', 'html'))

                        server = smtplib.SMTP(smtp_server, smtp_port)
                        server.ehlo()
                        server.starttls()
                        server.ehlo()
                        server.login(account, password)

                        server.sendmail(account, recipient_email, msg.as_string())
                        server.quit()
        
        def intermediate(idx:int, text: str):
            self.lines[idx].progress = 0
            self.statusText.setText(f'Translating line {idx+1} to French...\tETL : {self.get_ETL()}')
            self.subStatusText.setText('...')
            self.subProgressBar.setValue(0)

            QApplication.processEvents()

        def progression(idx:int, text: str):
            self.lines[idx].progress += len(text)
            self.subStatusText.setText(f'Writing ({self.lines[idx].progress})...')
            self.subProgressBar.setValue(self.lines[idx].progress)

            QApplication.processEvents()

        totalchars = sum(len(line.arabic) for line in self.lines)
        progress_chars = 0
        self.statusText.setText('Stemming...')

        for i, line in enumerate(self.lines):
            self.statusText.setText(f'Stemming ({i+1}/{len(self.lines)})...')
            self.subStatusText.setText(f'{progress_chars} / {totalchars}')
            self.progressBar.setValue(int(i / len(self.lines) * 100))
            QApplication.processEvents()
            
            if line.stemmed_sentence or len(line.latin):
                continue
            
            line.stemmed_sentence = stem_sentence(line.arabic)
            progress_chars += len(line.arabic)

        self.saveFSR()

        self.statusText.setText('Starting WSL...')
        self.startWSL()
                
        for i, line in enumerate(self.lines):
            self.statusText.setText(f'Translating line {i+1} to English...\tETL : {self.get_ETL()}')
            self.progressBar.setValue(int(i / len(self.lines) * 100))
            self.subStatusText.setText(f'...')
            self.subProgressBar.setValue(0)
            self.subProgressBar.setMaximum(len(line.arabic) * 2)
            QApplication.processEvents()
            
            if len(line.latin):
                continue

            line.start_time = time.time()

            _, cleaned_sentence, words = split_sentence(line.arabic, line.stemmed_sentence)
            collection = collect(words, cleaned_sentence)
            content = format_request(collection, cleaned_sentence, self.rule)

            line.tokens = LLM_Process.get_token_count(content)

            context_size = min(line.tokens, Config.LLM['max_ctx_size'])

            advanced_translate(
                line.arabic,
                stemmed_sentence=line.stemmed_sentence,
                output_fn=partial(finalize, i),
                writing_fn=partial(progression, i),
                intermediate_fn=partial(intermediate, i),
                intermediate_writing_fn=partial(progression, i),
                lang='french',
                base_rules=self.rule,
                context_size=context_size,
                error_fn=self.errorMessage
            )

    def dones(self):
        return (l for l in self.lines if len(l.latin))

    def get_ETL(self):
        dones = sum(len(l.arabic) for l in self.dones())
        total_time = sum(l.time for l in self.dones())
        if dones:
            return Line.human_readable_time((total_time / dones) * sum(len(l.arabic) for l in self.lines) - total_time)
        else:
            return '-'

    def loadFSR(self, file_path=None):
        fileName = super().loadFSR(file_path)

        if fileName:
            datas = json.load(open(fileName, 'r', encoding='utf-8'))
            self.rule = datas['base_rule']
            total_time = 0
            dones = 0

            for data in datas['lines']:
                if isinstance(data, list):
                    data = {
                        'latin': data[0],
                        'arabic': data[1],
                    }

                line = Line(data['arabic'], data['latin'])
                if len(line.latin):
                    dones += 1
                
                if 'stem' in data:
                    line.stemmed_sentence = data['stem']
                
                if 'time' in data:
                    line.time = data['time']
                    if data['time'] > 0:
                        total_time += data['time']

                if 'tokens' in data:
                    line.tokens = data['tokens']
                
                self.lines.append(line)
            
            self.statusText.setText(f'Loaded {os.path.basename(fileName)} ({dones}/{len(self.lines)})')
            if total_time >= 0:
                self.subStatusText.setText(f'{Line.human_readable_time(total_time)}\tETL : {self.get_ETL()}')
            
    
    def getExportData(self):
        return {
            'base_rule': self.rule,
            'lines': [l.export() for l in self.lines]
        }


# sys.argv.append('minimal')

if 'minimal' in sys.argv:
    window = MinimalWindow()
else:
    window = AdvancedWindow()
window.show()

argv = sys.argv[1:]
try:
    argv.remove('minimal')
except ValueError:
    pass

if len(argv):
    window.loadFSR(argv[0])
elif 'minimal' in sys.argv:
    window.loadFSR()

splash.hide()
sys.exit(app.exec())
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from functools import partial
import json
import smtplib
import sqlite3
import sys
import os
import time
import traceback
from typing import List, Union

from PyQt6.QtWidgets import *
from PyQt6.QtCore import *
from PyQt6.QtGui import *

from config import Config
from logger import LOG_INFO
from rsc.generics import silent_call
from virtual.line import Line
from virtual.llm import LLM_Process, is_host_reachable


app = QApplication(sys.argv)
pixmap = QPixmap(Config.getLocalPath('rsc', 'splash.png'))
pixmap = pixmap.scaledToWidth(
    app.screens()[0].geometry().height()//3,
    Qt.TransformationMode.SmoothTransformation
)

splash = QSplashScreen(pixmap)
splash.show()

POOL = QThreadPool()
POOL.setMaxThreadCount(Config.General['stem_pool_len'])


from core import Stemmer, advanced_translate, collect, format_request, split_sentence, stem_sentence
from widgets.generics import StickyScrollBar
from widgets.interface import Writer_LineBlock, Reader_LineBlock, AdvancedTextEdit


class MainWindow(QMainWindow):
    progression = pyqtSignal(int)
    
    def __init__(self):
        super().__init__()
        self.WSLLock = is_host_reachable()
        
        self.setTitle()
        self.setWindowIcon(QIcon(Config.getLocalPath('rsc', 'splash.png')))
        
        saveAction = QAction('Save', self)  
        saveAction.setShortcut("Ctrl+S")
        saveAction.triggered.connect(self.saveFSR)
        
        loadAction = QAction('Open', self)
        loadAction.setShortcut("Ctrl+O")
        loadAction.triggered.connect(self.loadFSR)
        
        self.addActions([saveAction, loadAction])

        self.current_file = None
        self.stem_list = {
            'counter': 0,
            'total': 0
        }
        
        if not os.path.exists(Config.General['finetune_db']):
            Config.modify('General', 'finetune_db', Config.getLocalPath('finetune.db'))
            
            if os.path.exists(Config.getLocalPath('finetune.db')):
                db = sqlite3.connect(Config.getLocalPath('finetune.db'))
                cur = db.cursor()
                cur.execute('''CREATE TABLE `finetune` (`id` INTEGER PRIMARY KEY AUTOINCREMENT UNIQUE NOT NULL, `arabic` TEXT UNIQUE, `latin` TEXT)''')
                db.commit()
                db.close()
    
    def startWSL(self):
        if not self.WSLLock:
            self.WSLLock = True
            # print('starting wsl..')
            silent_call(
                f"wsl.exe", "-d", "Ubuntu", "-u", "root", "service" , f"atom_brain", "start",
                '--mode', str(Config.General['mode']),
                '--cells', str(Config.General['cells']),
                '--gpu', str(Config.General['gpu_layers']),
                '--ctx', str(Config.General['ctx_size']),
            )

    def stopWSL(self):
        if self.WSLLock:
            # print('dying')
            silent_call(f"wsl.exe", "-d", "Ubuntu", "-u", "root", "service" , f"atom_brain", "stop")
            self.WSLLock = False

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
            self.current_file = file_path
        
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
            
            if os.path.exists(fileName):
                source = {line['arabic']:line['latin'] for line in json.load(open(fileName, 'r', encoding='utf-8'))['lines']}
                dest = {line['arabic']:line['latin'] for line in data['lines']}
                
                try:
                    diffs = {key:dest[key] for key in filter(lambda x: len(source[x]), (k for k in source.keys())) if source[key] != dest[key]}
                    
                except KeyError:
                    diffs = {}
                
                if len(diffs):
                    LOG_INFO(f'Found {len(diffs)} differences between source and destination, updating finetuning db...')
                    
                    step = 0
                    steps = 100 // len(diffs)
                    db = sqlite3.connect(Config.General['finetune_db'])
                    cur = db.cursor()
                    
                    for arabic, latin in diffs.items():
                        try:
                            if not len(latin):
                                cur.execute('DELETE FROM `finetune` WHERE `arabic`=?', (arabic,))
                            else:
                                cur.execute('INSERT INTO `finetune` (`arabic`, `latin`) VALUES (?,?)', (arabic, latin))
                        except sqlite3.IntegrityError:
                            cur.execute('UPDATE `finetune` SET `latin`=? WHERE `arabic`=?', (latin, arabic))
                            
                        step += 1
                        self.progression.emit(step * steps)
                        
                    db.commit()
                    db.close()
            
            with open(fileName, 'w', encoding='utf-8') as file:
                json.dump(data, file)

            self.setTitle()

    def getEmptyLines(self) -> List[Writer_LineBlock]:
        return [line for line in self.lines if not len(line.text(1))]

    def getNonStemmedLines(self) -> List[Writer_LineBlock]:
        return [line for line in self.lines if not line.stemmed_sentence]
    
    def stemAllLines(self):
        self.stem_list['counter'] = 0
        
        def done(line: Writer_LineBlock, stemmed_sentence:str):
            self.stem_list['counter'] += 1
            self.progressBar.setValue(int(self.stem_list['counter'] / self.stem_list['total'] * 100))
            
            if self.__class__ is AdvancedWindow:
                self.progressBar.setFormat(f'{self.stem_list['counter']}/{self.stem_list['total']} ({int(self.stem_list['counter']/self.stem_list['total']*100)}%)')
                self.W_writer_scrollArea.ensureWidgetVisible(line, yMargin=50)
            
            QApplication.processEvents()
            
            line.stemmed_sentence = stemmed_sentence
        
        for line in self.getNonStemmedLines():
            self.stem_list['total'] += 1
            POOL.start(Stemmer(line.text(2), partial(done, line)))
            
        POOL.waitForDone()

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
        self.progressBar = QProgressBar()
        self.progressBar.setValue(0)
        self.progressBar.setTextVisible(True)
        self.progressBar.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.progression.connect(self.progressBar.setValue)

        self.statusbar.addWidget(self.progressBar)

        # Connect the button to the add_line function
        add_button.clicked.connect(self.addLine)
        clean_button.clicked.connect(self.cleanLines)
        save_button.clicked.connect(self.saveFSR)
        open_button.clicked.connect(self.loadFSR)

        self.run_button.clicked.connect(self.run)
        # Function to add a new line
        self.addLine()
        self.setStatusBar(self.statusbar)
        
        # self.loadFSR('autosave.fsr')    
    
    def autosaveEnabled(self):
        return self.autosave.isChecked()

    def run(self):
        if self.autosaveEnabled() and not self.current_file:
            self.saveFSR()

        self.progressBar.setFormat('Shutting down WSL...')
        self.progressBar.setValue(0)
        self.stopWSL()

        total = sum(map(lambda x: len(x.text(2)), self.lines))
        progress = 0

        # for i, line in enumerate(self.lines):
            # progress += len(line.text(2))
            # self.progress.setValue(int(progress / total * 100))
            # self.progress.setFormat(f'{progress}/{total} ({int(progress/total*100)}%)')
            
            # if line.stemmed_sentence or len(line.text(1)):
            #     continue
            
            # self.W_writer_scrollArea.ensureWidgetVisible(line, yMargin=50)
            # QApplication.processEvents()

            # line.stemmed_sentence = stem_sentence(line.text(2))
            # line.t1.applyTheme('pending')
        self.progressBar.setFormat('Stemming...')
        self.stemAllLines()
        
        progress = 0
        
        self.saveFSR()

        self.progressBar.setFormat('Starting WSL...')
        self.startWSL()
        
        for i, line in enumerate(self.lines):
            line.time = time.time()
            line.delete_button.setDisabled(True)
            progress += len(line.text(2))
            self.progressBar.setValue(int(progress / total * 100))
            self.progressBar.setFormat(f'{progress}/{total} ({int(progress/total*100)}%)')
            
            if len(line.text(1)):
                continue
            
            self.W_writer_scrollArea.ensureWidgetVisible(line, yMargin=50)
            QApplication.processEvents()
            
            self.runLine(line)

    def runLine(self, line:Writer_LineBlock):
        def finalize(txt: str):
            line.setText(1, txt)
            line.time = time.time() - line.time
            line.t1.setDisabled(False)
            line.t1.applyTheme('success')
            QApplication.processEvents()

            if self.autosaveEnabled():
                self.saveFSR()
            
            if len(self.getEmptyLines()) == 0:
                self.stopWSL()
        
        def intermediate(text: str):
            line.t1.clear()
            QApplication.processEvents()

        def progression(text: str):
            line.t1.insertPlainText(text)
            QApplication.processEvents()

        if not line.stemmed_sentence or not len(line.stemmed_sentence):
            self.progressBar.setFormat('Shutting down WSL...')
            self.progressBar.setValue(0)
            self.stopWSL()
            line.stemmed_sentence = stem_sentence(line.text(2))
            line.t1.applyTheme('pending')
        
        _, cleaned_sentence, words = split_sentence(line.text(2), line.stemmed_sentence)
        collection = collect(words, cleaned_sentence)
        content = format_request(collection, cleaned_sentence, self.WT_rules.toPlainText())
        
        self.startWSL()

        try:
            line.tokens = LLM_Process.get_token_count(content)

        except Exception as e:
            self.errorMessage(e)

        context_size = min(line.tokens, Config.LLM['max_ctx_size'])

        advanced_translate(
            line.text(2),
            stemmed_sentence=line.stemmed_sentence,
            # process_flow=True,
            output_fn=finalize,
            error_fn=self.errorMessage,
            writing_fn=progression,
            intermediate_fn=intermediate,
            intermediate_writing_fn=progression,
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
                t1 = line.text(1)
                reader_line.setText(1, t1)
                reader_line.setText(2, line.text(2))
                reader_line.stemmed_sentence = line.stemmed_sentence
                
                reader_line.t1.textUpdated.connect(line.t1.setPlainText)
                reader_line.t2.textUpdated.connect(line.t2.setPlainText)
                self.L_readerLayout.addWidget(reader_line)

                if len(t1):
                    reader_line.t1.applyTheme('success')
                reader_line.t1.setDisabled(False)

                self.reader_lines.append(reader_line)
                reader_line.updateSizes()

            QApplication.processEvents()

            for line in self.reader_lines:
                line.updateSizes()
    
    def pastingText(self, line:Writer_LineBlock=None):
        clipboard = QGuiApplication.clipboard()
        mimeData = clipboard.mimeData()

        if mimeData.hasText():
            pos = self.lines.index(line) if line else None
            text = mimeData.text()
            self.insertTextBlocks(text, pos=pos + 1)

        if self.autosaveEnabled():
            self.saveFSR('autosave.fsr')

    def insertTextBlocks(self, text:str, pos:int=None):
        lines = filter(lambda x: len(x.strip()), map(Line.precleaning, text.splitlines()))
        for i, text_line in enumerate(lines):
            line = self.lines[pos - 1] if pos else self.lastLine()
            
            if len(line.text(2)):
                line = self.addLine(pos if i == 0 else None)
                
            line.setText(2, text_line)
            line.t1.setFixedHeight(line.t2.height())
    
    def lastLine(self) -> Writer_LineBlock:
        return self.lines[-1]

    def mergeLines(self, line:Writer_LineBlock, operation=None):
        line_id = self.lines.index(line)
        
        posinblock = line.getTextArea(2).textCursor().positionInBlock()
        size = len(line.text(2))
        
        # splitting
        if operation == 'return':
            if posinblock != size:
                self.addLine(line_id + 1, text=line.text(2)[posinblock:].lstrip())
                
                line.setText(2, line.text(2)[:posinblock].rstrip())
                line.setText(1, '')
                line.stemmed_sentence = None
                
                line.t2.moveCursor(QTextCursor.MoveOperation.EndOfBlock, QTextCursor.MoveMode.MoveAnchor)
                line.updateSizes()
        
        # merging with next
        elif operation == 'delete':
            if posinblock == size and line_id != len(self.lines) - 1:
                next_line = self.lines[line_id + 1]
                line.setText(2, line.text(2).rstrip() + ' ' + next_line.text(2).lstrip())
                if len(line.text(1)) and len(next_line.text(1)):
                    line.setText(1, line.text(1).rstrip() + ' ' + next_line.text(1).lstrip())
                line.stemmed_sentence = None
        
                line.updateSizes()
                next_line.deleteLater()
                self.lines.remove(next_line)
                
        # merging with previous
        elif operation == 'backspace':
            if posinblock == 0 and line_id != 0:
                prev_line = self.lines[line_id - 1]
                prev_line.setText(2, prev_line.text(2).rstrip() + ' ' + line.text(2).lstrip())
                if len(prev_line.text(1)) and len(line.text(1)):
                    prev_line.setText(1, prev_line.text(1).rstrip() + ' ' + line.text(1).lstrip())
                prev_line.stemmed_sentence = None
                        
                prev_line.updateSizes()
                line.deleteLater()
                self.lines.remove(line)
    
    def changeFocus(self, line, col=1, reverse=False):
        line_id = self.lines.index(line)
        dir = -1 if reverse else 1
        if (dir == 1 and line_id >= len(self.lines) -1) or (dir == -1 and line_id == 0):
            return
        
        self.lines[line_id + dir].getTextArea(col).setFocus()
    
    def addLine(self, pos=None, text=None):
        line = Writer_LineBlock()
        line.run_button.clicked.connect(partial(self.runLine, line))
        line.tabEvent.connect(partial(self.changeFocus, line))
        line.t2.pasteEvent.connect(partial(self.pastingText, line))
        line.t2.modified.connect(partial(self.mergeLines, line))
        line.delete_button.clicked.connect(partial(self.lines.remove, line))
        # Add the text areas to the list
        if pos is None:
            self.L_writerLayout.insertWidget(len(self.lines) + 1, line)
            self.lines.append(line)
        else:
            self.L_writerLayout.insertWidget(pos + 1, line)
            self.lines.insert(pos, line)
            
        if isinstance(text, str):
            line.setText(2, text)
        elif isinstance(text, tuple) and len(text) == 2:
            line.setText(1, text[0])
            line.setText(2, text[1])
            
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
                self.stopWSL()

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

        self.stemAllLines()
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
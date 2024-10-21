from functools import partial
import json
import subprocess
import sys
import re
import os
from typing import List

from PyQt6.QtWidgets import *
from PyQt6.QtCore import *
from PyQt6.QtGui import *

app = QApplication(sys.argv)
pixmap = QPixmap("rsc/splash.png")
pixmap = pixmap.scaledToWidth(app.screens()[0].geometry().width()//3)

splash = QSplashScreen(pixmap)
splash.show()

from core import advanced_translate, find_word, stem_sentence
from widgets.generics import StickyScrollBar
from widgets.interface import Writer_LineBlock, Reader_LineBlock, AdvancedTextEdit



class MainWindow(QMainWindow):
    lines: List[Writer_LineBlock]

    def __init__(self):
        super().__init__()
        
        self.setTitle()
        self.setWindowIcon(QIcon("rsc/icon.png"))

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

        self.current_file = None

        if len(sys.argv) == 2:
            self.loadFSR(sys.argv[1])
        
        for word in find_word('عمل', ''):
            print(word)

    def run(self):
        if self.autosave.isChecked() and not self.current_file:
            self.saveFSR()

        self.progress.setFormat('Shutting down WSL...')
        # subprocess.Popen(
        #     [f"wsl.exe", "--shutdown"],
        #     stdout=subprocess.PIPE,
        #     stderr=subprocess.PIPE,
        #     creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
        # )
        
        subprocess.Popen(
            [f"wsl.exe", "-d", "Ubuntu", "-u", "root", "service" , f"atom_brain", "stop"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
        )
        self.progress.setValue(0)

        def finalize(idx: int, txt: str):
            self.lines[idx].setText(1, txt)
            self.lines[idx].t1.setDisabled(False)
            self.lines[idx].t1.applyTheme('success')
            QApplication.processEvents()

            if self.autosave.isChecked():
                self.saveFSR()
        
        def intermediate(idx: int, text: str):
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
        subprocess.Popen(
            [f"wsl.exe", "-d", "Ubuntu", "-u", "root", "service" , f"atom_brain", "start", '1'],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
        )
        
        for i, line in enumerate(self.lines):
            line.delete_button.setDisabled(True)
            progress += len(line.t2.toPlainText())
            self.progress.setValue(int(progress / total * 100))
            self.progress.setFormat(f'{progress}/{total} ({int(progress/total*100)}%)')
            
            if len(line.t1.toPlainText()):
                continue
            
            self.W_writer_scrollArea.ensureWidgetVisible(line, yMargin=50)
            QApplication.processEvents()

            advanced_translate(
                line.t2.toPlainText(),
                stemmed_sentence=line.stemmed_sentence,
                # process_flow=True,
                output_fn=partial(finalize, i),
                writing_fn=partial(progression, i),
                intermediate_fn=partial(intermediate, i),
                intermediate_writing_fn=partial(progression, i),
                lang='french',
                base_rules=self.WT_rules.toPlainText()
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

        if self.autosave.isChecked():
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

                line.setText(2, data['arabic'])

                if len(data['latin']):
                    line.setText(1, data['latin'])
                    line.t1.applyTheme('success')
                    line.t1.setDisabled(False)

            self.setTitle()
    
    def setTitle(self):
        try:
            self.setWindowTitle(f'Fassaar - {os.path.basename(self.current_file)}')
        except:
            self.setWindowTitle('Fassaar')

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
            data = {
                'base_rule': self.WT_rules.toPlainText(),
                'lines': [l.export() for l in self.lines]
            }
            with open(fileName, 'w', encoding='utf-8') as file:
                json.dump(data, file)

            self.setTitle()

    def cleanLines(self):
        for line in self.lines:
            line.deleteLater()
        self.lines.clear()


window = MainWindow()
window.show()

splash.hide()
sys.exit(app.exec())
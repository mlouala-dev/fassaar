from functools import partial
import json
import sys
from typing import Tuple, Union

from PyQt6.QtWidgets import *
from PyQt6.QtCore import *
from PyQt6.QtGui import *

from core import advanced_translate
from config import Config
from widgets.generics import StickyScrollBar




class CustomTextEdit(QTextEdit):
    pasteEvent = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.MinimumExpanding)
        self.setAcceptRichText(False)

    def keyPressEvent(self, event):
        key = event.key()
        modifiers = QApplication.keyboardModifiers()

        if key == Qt.Key.Key_V and modifiers & Qt.KeyboardModifier.ControlModifier:
            self.pasteEvent.emit()
            # super().keyPressEvent(event)


class MainWindow(QMainWindow):
    lines: Tuple[QTextEdit,QTextEdit]
    latin_font = QFont(Config.UI['latin_font'], Config.UI['latin_size'])
    arabic_font = QFont(Config.UI['arabic_font'], Config.UI['arabic_size'])

    def __init__(self):
        super().__init__()

        # Main vertical layout
        self.widget = QWidget()
        self.main_layout = QVBoxLayout()
        self.widget.setLayout(self.main_layout)
        self.setCentralWidget(self.widget)

        # Button to add new lines
        self.WL_buttons = QHBoxLayout()
        self.add_button = QPushButton("Add Line")
        self.clean_button = QPushButton("Clean")
        self.autosave = QCheckBox()
        self.autosave.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Expanding)
        self.save_button = QPushButton("Save")
        self.autosave.stateChanged.connect(self.save_button.setDisabled)

        self.WL_buttons.addWidget(self.add_button)
        self.WL_buttons.addWidget(self.clean_button)
        self.WL_buttons.addWidget(self.autosave)
        self.WL_buttons.addWidget(self.save_button)

        self.run_button = QPushButton("Run")
        self.main_layout.addLayout(self.WL_buttons)

        self.W_container = QWidget()
        # self.W_container.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        self.L_conversationLayout = QVBoxLayout()
        self.L_conversationLayout.setSpacing(0)
        self.L_conversationLayout.setContentsMargins(0, 0, 0, 0)

        W_spacer = QSpacerItem(40, 100, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.L_conversationLayout.addSpacerItem(W_spacer)
        self.W_container.setLayout(self.L_conversationLayout)

        self.W_scrollArea = QScrollArea()
        self.W_scrollArea.setWidgetResizable(True)
        self.W_scrollArea.setWidget(self.W_container)
        self.W_scrollArea.setVerticalScrollBar(StickyScrollBar())

        self.main_layout.addWidget(self.W_scrollArea, 1)
        self.main_layout.addWidget(self.run_button)

        # List to store the text areas
        self.lines = []

        statusbar = QStatusBar()
        self.progress = QProgressBar()
        self.progress.setValue(50)
        statusbar.addPermanentWidget(self.progress)

        # Connect the button to the add_line function
        self.add_button.clicked.connect(self.addLine)
        self.clean_button.clicked.connect(self.cleanLines)
        self.save_button.clicked.connect(self.saveJSON)

        self.run_button.clicked.connect(self.run)
        # Function to add a new line
        self.addLine()
        self.setStatusBar(statusbar)

    def run(self):
        self.progress.setValue(0)

        import re
        bad_strips = r'[\n\r\s:`]+'
        clean_strips = re.compile(f'^{bad_strips}|{bad_strips}$')

        def finalize(idx: int, txt: str):
            self.lines[idx][0].setPlainText(clean_strips.sub('', txt))
            QApplication.processEvents()

            if self.autosave.isChecked():
                self.saveJSON('autosave.json')
        
        def intermediate(idx: int, text: str):
            self.lines[idx][0].clear()
            QApplication.processEvents()

        def progression(idx: int, text: str):
            self.lines[idx][0].insertPlainText(text)
            QApplication.processEvents()

        progress = 0
        perc = 100 // len(self.lines)

        for i, textblocks in enumerate(self.lines):
            text_block, source = textblocks
            if len(text_block.toPlainText()):
                continue
            advanced_translate(
                source.toPlainText(),
                process_flow=True,
                output_fn=partial(finalize, i),
                writing_fn=partial(progression, i),
                intermediate_fn=partial(intermediate, i),
                intermediate_writing_fn=partial(progression, i),
                lang='french',
                verbose=True
            )
            progress += perc
            self.progress.setValue(progress)

    def pastingText(self):
        clipboard = QGuiApplication.clipboard()
        mimeData = clipboard.mimeData()

        if mimeData.hasText():
            text = mimeData.text()
            lines = filter(lambda x: len(x), text.splitlines())
            for line in lines:
                if len(self.lastLine()[1].toPlainText()):
                    self.addLine()
                self.lastLine()[1].setPlainText(line)

        if self.autosave.isChecked():
            self.saveJSON('autosave.json')

    def lastLine(self) -> Tuple[QTextEdit,QTextEdit]:
        return self.lines[-1]

    def addLine(self):
        # Create a horizontal layout for the new line
        line_layout = QHBoxLayout()
        # Create two text areas
        text_area_1 = CustomTextEdit()
        text_area_1.setFont(self.latin_font)

        text_area_2 = CustomTextEdit()
        text_area_2.setFont(self.arabic_font)
        text_area_2.pasteEvent.connect(self.pastingText)
        # Add the text areas to the horizontal layout
        line_layout.addWidget(text_area_1)
        line_layout.addWidget(text_area_2)
        # Add the horizontal layout to the main vertical layout
        self.L_conversationLayout.insertLayout(len(self.lines) + 1, line_layout)
        # Add the text areas to the list
        self.lines.append((text_area_1, text_area_2))

    def saveJSON(self, path: str = None):
        if not path:
            fileName, _ = QFileDialog.getSaveFileName(self, "Save JSON File", "", "JSON Files (*.json)")
        else:
            fileName = path

        if fileName:
            data = [(l[0].toPlainText(), l[1].toPlainText()) for l in self.lines]
            if fileName.endswith('autosave.json'):
                data = list(filter(lambda x: len(x[0]), data))
            with open(fileName, 'w') as file:
                json.dump(data, file)

    def cleanLines(self):
        for t1, t2 in self.lines:
            t1.deleteLater()
            t2.deleteLater()
        self.lines.clear()


if __name__ == "__main__":
    app = QApplication(sys.argv)
    window = MainWindow()
    window.showFullScreen()
    sys.exit(app.exec())
from functools import partial
from pathlib import Path
import sqlite3
from PyQt6.QtWidgets import *
from PyQt6.QtCore import *
from PyQt6.QtGui import *

from ..config import Config


class AdvancedTextEdit(QTextEdit):
    pasteEvent = pyqtSignal()
    modified = pyqtSignal(str)
    tabEvent = pyqtSignal(bool)
    textUpdated = pyqtSignal(str)

    theme = dict(
        default={
            'bg': '#092030',
            'border': '#093050',
            'text': ''
        },
        waiting={
            'bg': '#221100',
            'border': '#998877',
            'text': '⚡'
        },
        pending={
            'bg': '#331500',
            'border': '#ff7500',
            'text': '💭'
        },
        success={
            'bg': '#114f03',
            'border': '#45cf32',
            'text': '✅'
        },
        error={
            'bg': '#330500',
            'border': '#da2500',
            'text': '⚠'
        },
    )

    def __init__(self, reactive=False):
        self.reactive = reactive

        super().__init__()
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.MinimumExpanding)
        self.setAcceptRichText(False)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.verticalScrollBar().setVisible(False)
        self.horizontalScrollBar().setVisible(False)
        self.setContentsMargins(0, 0, 0, 0)

        self.textChanged.connect(self.updateSize)
        self.textChanged.connect(self.updateText)

    def updateText(self):
        self.textUpdated.emit(self.projectText())

    def projectText(self):
        return self.document().toRawText().replace('\u2029', '\n')

    def updateSize(self, new_width=None):
        new_width = self.width()

        doc = QTextDocument(self)
        # doc.setDefaultFont(self.font)
        doc.setPageSize(QSizeF(new_width, 100000))
        doc.setHtml(self.document().toHtml())

        self.setFixedHeight(int(doc.size().height()))

    def applyTheme(self, theme:str):
        self.setStyleSheet(f"QTextEdit {{ background-color: {self.theme[theme]['bg']}; border: 1px solid {self.theme[theme]['border']}; }}")

    def keyPressEvent(self, event):
        if self.isReadOnly():
            return super().keyPressEvent(event)
        key = event.key()
        modifiers = QApplication.keyboardModifiers()

        if key == Qt.Key.Key_Tab:
            self.tabEvent.emit(False)
        elif key == Qt.Key.Key_Backtab and bool(modifiers & Qt.KeyboardModifier.ShiftModifier):
            self.tabEvent.emit(True)
        else:
            if not self.reactive:
                super().keyPressEvent(event)
            else:
                if key == Qt.Key.Key_V and modifiers & Qt.KeyboardModifier.ControlModifier:
                    self.pasteEvent.emit()
                elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not modifiers:
                    self.modified.emit('return')
                elif key == Qt.Key.Key_Backspace and self.textCursor().atStart() and not self.textCursor().hasSelection():
                    self.modified.emit('backspace')
                elif key == Qt.Key.Key_Delete and self.textCursor().atEnd() and not self.textCursor().hasSelection():
                    self.modified.emit('delete')
                else:
                    super().keyPressEvent(event)

    def mouseReleaseEvent(self, a0:QMouseEvent):
        modifiers = QApplication.keyboardModifiers()

        if not self.isReadOnly() and modifiers == Qt.KeyboardModifier.AltModifier and a0.button() in (
            Qt.MouseButton.LeftButton, Qt.MouseButton.RightButton,
        ):
            pos = a0.pos()
            global_pos = self.mapToGlobal(pos)

            tc = self.textCursor()
            tc = self.cursorForPosition(pos)
            tc.select(QTextCursor.SelectionType.WordUnderCursor)

            menu = QMenu()
            self.buildSynMenu(tc.selectedText(), tc, menu)
            menu.exec(global_pos)

        return super().mouseReleaseEvent(a0)

    def buildSynMenu(self, word: str, cursor: QTextCursor, menu: QMenu):
        dictionary = Path(Config.getAppDataPath("lang.db"))
        if not word or not dictionary.is_file():
            return 0

        def synonyms_of(connection, text):
            rows = connection.execute(
                'SELECT entry, synonym FROM synonymes WHERE entry=? OR synonym=?', (text, text)
            )
            return {value for row in rows for value in row}

        try:
            connection = sqlite3.connect(dictionary.resolve().as_uri() + '?mode=ro', uri=True)
            try:
                synonyms = synonyms_of(connection, word)
                if not synonyms:
                    form = connection.execute(
                        'SELECT source, mode, temps, id FROM conjugaison WHERE forme=?', (word,)
                    ).fetchone()
                    if form:
                        source, mode, tense, form_id = form
                        for synonym in synonyms_of(connection, source):
                            synonyms.update(row[0] for row in connection.execute(
                                'SELECT forme FROM conjugaison WHERE source=? AND mode=? AND temps=? AND id=?',
                                (synonym, mode, tense, form_id),
                            ))
            finally:
                connection.close()
        except sqlite3.Error:
            return 0
        self.insertItemsToMenu(synonyms, cursor, menu)

        return len(synonyms)

    def insertItemsToMenu(self, terms: set | list, cursor: QTextCursor, menu: QMenu):
        for solution in terms:
            action = QAction(solution, menu)
            action.triggered.connect(partial(self.correctWord, action))
            # adding the cursor as a userData
            action.setData((cursor, solution))
            menu.addAction(action)

    @staticmethod
    def correctWord(action: QAction):
        tc, word = action.data()
        tc.insertText(word)


class LineBlock(QFrame):
    latin_font = QFont(Config.UI['latin_font'], Config.UI['latin_size'])
    arabic_font = QFont(Config.UI['arabic_font'], Config.UI['arabic_size'])
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setContentsMargins(0, 0, 0, 0)

        self.tokens = -1
        # Create two text areas
        self.t1 = AdvancedTextEdit(reactive=False)
        self.t1.setDisabled(True)
        self.t1.setFont(self.latin_font)
        self.t1.applyTheme('waiting')

        self.t2 = AdvancedTextEdit(reactive=True)
        self.t2.setFont(self.arabic_font)
        self.t2.applyTheme('default')

    def export(self) -> dict:
        return {
            'latin': self.text(1),
            'arabic': self.text(2),
        }

    def updateSizes(self):
        self.t1.updateSize()
        self.t2.updateSize()

    def getTextArea(self, index) -> AdvancedTextEdit:
        return self.__getattribute__(f't{index}')

    def setText(self, index: int, text: str):
        self.getTextArea(index).setPlainText(text)

    def text(self, index: int) -> str:
        return self.getTextArea(index).projectText()


class Writer_LineBlock(LineBlock):
    tabEvent = pyqtSignal(int, bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.t1.tabEvent.connect(partial(self.tabEvent.emit, 1))
        self.t2.tabEvent.connect(partial(self.tabEvent.emit, 2))
        line_layout = QHBoxLayout()

        self.stemmed_sentence = None
        self.time = -1
        self.report = None

        self.delete_button = QPushButton("❌")
        self.delete_button.setFlat(True)
        self.delete_button.setFixedWidth(20)

        self.run_button = QPushButton("▶")
        self.run_button.setFlat(True)
        self.run_button.setFixedWidth(20)
        self.run_button.setToolTip('Translate this line')

        self.report_button = QPushButton('📄')
        self.report_button.setFlat(True)
        self.report_button.setToolTip('Open this line’s report')
        self.report_button.setEnabled(False)

        line_layout.addWidget(self.t1)
        line_layout.addWidget(self.t2)
        line_layout.addWidget(self.run_button)
        line_layout.addWidget(self.report_button)
        line_layout.addWidget(self.delete_button)
        line_layout.setAlignment(self.t1, Qt.AlignmentFlag.AlignTop)
        line_layout.setAlignment(self.t2, Qt.AlignmentFlag.AlignTop)
        line_layout.setAlignment(self.run_button, Qt.AlignmentFlag.AlignTop)
        line_layout.setAlignment(self.report_button, Qt.AlignmentFlag.AlignTop)
        line_layout.setAlignment(self.delete_button, Qt.AlignmentFlag.AlignTop)

        self.setLayout(line_layout)

    def export(self):
        result = super().export()
        if self.stemmed_sentence:
            result['stem'] = self.stemmed_sentence
        if self.time > 0:
            result['time'] = self.time
        if self.tokens >= 0:
            result['tokens'] = self.tokens
        if self.report is not None:
            result['report'] = self.report
        return result


class Reader_LineBlock(LineBlock):
    lookupRequested = pyqtSignal(str)
    reportRequested = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        main_layout = QHBoxLayout()
        line_layout = QVBoxLayout()

        self.arabic_text_state = False
        self.t2.setVisible(self.arabic_text_state)

        self.t3 = AdvancedTextEdit()
        self.t3.setFont(self.arabic_font)
        self.t3.applyTheme('waiting')
        self.t3.setReadOnly(True)
        self.t3.cursorPositionChanged.connect(self.scheduleLookup)
        self.t3.selectionChanged.connect(self.scheduleLookup)
        self.t3.hide()

        self.help = QTextEdit()
        self.help.setVisible(False)
        self.help.setFont(self.latin_font)
        self.help.setReadOnly(True)
        self.lookup_timer = QTimer(self)
        self.lookup_timer.setSingleShot(True)
        self.lookup_timer.setInterval(250)
        self.lookup_timer.timeout.connect(self.updateSelection)

        self.arabic_button = QPushButton("👁️‍🗨️")
        self.arabic_button.setFlat(True)
        self.arabic_button.setFixedWidth(20)
        self.arabic_button.clicked.connect(self.toggleArabic)

        self.help_button = QPushButton("💡")
        self.help_button.setFlat(True)
        self.help_button.setFixedWidth(20)
        self.help_button.setToolTip('Look up a selected Arabic word')
        self.help_button.clicked.connect(self.getHelp)

        self.report_button = QPushButton('📄')
        self.report_button.setFlat(True)
        self.report_button.setToolTip('Open this line’s report')
        self.report_button.clicked.connect(self.reportRequested.emit)

        line_layout.addWidget(self.t2)
        line_layout.addWidget(self.t3)
        line_layout.addWidget(self.t1)

        main_layout.addLayout(line_layout)
        main_layout.addWidget(self.help, 0, alignment=Qt.AlignmentFlag.AlignTop)
        main_layout.addWidget(self.arabic_button, 0, alignment=Qt.AlignmentFlag.AlignTop)
        main_layout.addWidget(self.help_button, 0, alignment=Qt.AlignmentFlag.AlignTop)
        main_layout.addWidget(self.report_button, 0, alignment=Qt.AlignmentFlag.AlignTop)

        self.setLayout(main_layout)

    def toggleArabic(self):
        self.arabic_text_state = not self.arabic_text_state
        self.t2.setVisible(self.arabic_text_state and self.help.isHidden())

    def selectedWord(self):
        cursor = self.t3.textCursor()
        if not cursor.hasSelection():
            cursor.select(QTextCursor.SelectionType.WordUnderCursor)
        return cursor.selectedText().strip()

    def scheduleLookup(self):
        if not self.help.isHidden():
            self.lookup_timer.start()

    def updateSelection(self):
        word = self.selectedWord()
        if word and not self.help.isHidden():
            self.lookupRequested.emit(word)

    def setDefinitions(self, text):
        self.help.setPlainText(text)

    def getHelp(self):
        if self.help.isHidden():
            self.help.setFixedWidth(max(150, self.width() // 3))
            self.t3.setPlainText(self.text(2))
            self.t3.show()
            self.t2.hide()
            self.setDefinitions('Select a word or phrase to look it up.')
            self.help.show()
            self.updateSizes()
        else:
            self.lookup_timer.stop()
            self.help.hide()
            self.t3.hide()
            self.t2.setVisible(self.arabic_text_state)

    def updateSizes(self):
        self.t3.updateSize()
        return super().updateSizes()

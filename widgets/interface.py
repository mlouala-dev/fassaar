from functools import partial
from PyQt6.QtWidgets import *
from PyQt6.QtCore import *
from PyQt6.QtGui import *

from core import split_sentence, find_word, stem_sentence
from config import Config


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
        self.textUpdated.emit(self.toPlainText())
        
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
                elif key == Qt.Key.Key_Return or key == Qt.Key.Key_Enter:
                    self.modified.emit('return')
                elif key == Qt.Key.Key_Backspace:
                    self.modified.emit('backspace')
                elif key == Qt.Key.Key_Delete:
                    self.modified.emit('delete')
                else:
                    super().keyPressEvent(event)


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
            'latin': self.t1.toPlainText(), 
            'arabic': self.t2.toPlainText()
        }

    def updateSizes(self):
        self.t1.updateSize()
        self.t2.updateSize()
    
    def getTextArea(self, index) -> AdvancedTextEdit:
        return self.__getattribute__(f't{index}')
    
    def setText(self, index: int, text: str):
        self.getTextArea(index).setPlainText(text)
    
    def text(self, index: int) -> str:
        return self.getTextArea(index).toPlainText()
    
    
class Writer_LineBlock(LineBlock):
    tabEvent = pyqtSignal(int, bool)
    
    def __init__(self, parent=None):
        super().__init__(parent)
        self.t1.tabEvent.connect(partial(self.tabEvent.emit, 1))
        self.t2.tabEvent.connect(partial(self.tabEvent.emit, 2))
        self.t1.textUpdated.connect(self.updateRunButton)
        line_layout = QHBoxLayout()

        self.stemmed_sentence = None
        self.time = -1
        
        self.delete_button = QPushButton("❌")
        self.delete_button.setFlat(True)
        self.delete_button.setFixedWidth(20)
        
        self.run_button = QPushButton("▶")
        self.run_button.setFlat(True)
        self.run_button.setFixedWidth(20)
        
        self.delete_button.clicked.connect(self.deleteLater)

        line_layout.addWidget(self.t1)
        line_layout.addWidget(self.t2)
        line_layout.addWidget(self.run_button)
        line_layout.addWidget(self.delete_button)
        line_layout.setAlignment(self.t1, Qt.AlignmentFlag.AlignTop)
        line_layout.setAlignment(self.t2, Qt.AlignmentFlag.AlignTop)
        line_layout.setAlignment(self.run_button, Qt.AlignmentFlag.AlignTop)
        line_layout.setAlignment(self.delete_button, Qt.AlignmentFlag.AlignTop)

        self.setLayout(line_layout)
    
    def export(self):
        result = super().export()
        if self.stemmed_sentence:
            result['stem'] = self.stemmed_sentence
        if self.time > 0:
            result['time'] = self.time
            
        return result

    def updateRunButton(self):
        self.run_button.setVisible(len(self.text(1).strip()) == 0)
    
    def updateStemmedSentence(self, sentence: str):
        self.stemmed_sentence = sentence
        self.t1.applyTheme('pending')


class Reader_LineBlock(LineBlock):
    def __init__(self, parent=None):
        super().__init__(parent)
        main_layout = QHBoxLayout()
        line_layout = QVBoxLayout()

        self.arabic_text_state = False
        self.t2.setVisible(self.arabic_text_state)

        self.t3 = AdvancedTextEdit()
        self.t3.setFont(self.arabic_font)
        self.t3.applyTheme('waiting')
        self.t3.selectionChanged.connect(self.updateSelection)
        self.t3.hide()

        self.help = QTextEdit()
        self.help.setVisible(False)
        self.help.setFont(self.latin_font)
        self.help.document().setIndentWidth(2)

        self.stemmed_sentence = None
        self.cleaned_sentence = ''

        self.arabic_button = QPushButton("👁️‍🗨️")
        self.arabic_button.setFlat(True)
        self.arabic_button.setFixedWidth(20)
        self.arabic_button.clicked.connect(self.toggleArabic)

        self.help_button = QPushButton("💡")
        self.help_button.setFlat(True)
        self.help_button.setFixedWidth(20)
        self.help_button.clicked.connect(self.getHelp)

        line_layout.addWidget(self.t2)
        line_layout.addWidget(self.t3)
        line_layout.addWidget(self.t1)

        main_layout.addLayout(line_layout)
        main_layout.addWidget(self.help, 0, alignment=Qt.AlignmentFlag.AlignTop)
        main_layout.addWidget(self.arabic_button, 0, alignment=Qt.AlignmentFlag.AlignTop)
        main_layout.addWidget(self.help_button, 0, alignment=Qt.AlignmentFlag.AlignTop)

        self.setLayout(main_layout)

    def toggleArabic(self):
        self.arabic_text_state = not self.arabic_text_state
        self.t2.setVisible(self.arabic_text_state)

    def getWordDefinition(self, word) -> list:
        result = []

        if isinstance(word, tuple):
            rword, explanation = word
            result.append(f'# ‎{rword}')
            
            for meaning in explanation:
                result.append(f'‎   {meaning}')
        
        elif word:
            result.append(f'# ‎{word.word}')
            explanation = word.explain(0)

            for meaning in explanation['meanings']:
                result.append(f'‎   {meaning}')
            
            if 'references' in explanation:
                for ref, meanings in explanation['references'].items():
                    result.append(f'# References')
                    result.append(f'## ‎{ref}')
                    
                    for meaning in meanings['meanings']:
                        result.append(f'‎   {meaning}')

        return result

    def updateSelection(self):
        textCursor = self.t3.textCursor()
        textCursor.select(QTextCursor.SelectionType.WordUnderCursor)
        word = textCursor.selectedText()
        if len(word):
            for right_word in find_word(word, self.cleaned_sentence):
                result = self.getWordDefinition(right_word)
                self.help.setMarkdown('\n\n'.join(result))

    def getHelp(self):
        if self.help.isHidden():
            self.help.setFixedWidth(self.width() // 3)
            self.stemmed_sentence = stem_sentence(self.t2.toPlainText())
            self.t3.setPlainText(self.stemmed_sentence)

            self.t3.show()
            self.t2.hide()
            
            _, cleaned_sentence, __ = split_sentence(self.t2.toPlainText(), self.stemmed_sentence)
            self.cleaned_sentence = cleaned_sentence

            self.help.show()
            self.updateSizes()
            self.help.setFixedHeight(self.height())
        else:
            self.help.hide()
            self.t2.setVisible(self.arabic_text_state)
        QApplication.processEvents()

    def updateSizes(self):
        self.t3.updateSize()
        return super().updateSizes()


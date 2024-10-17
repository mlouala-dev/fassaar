from PyQt6.QtWidgets import QScrollBar


class StickyScrollBar(QScrollBar):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.stick = True

        self.rangeChanged.connect(self.rangeHasChanged)
        self.valueChanged.connect(self.valueHasChanged)

    def rangeHasChanged(self, min: int, max: int):
        if self.stick:
            self.setValue(max)

    def valueHasChanged(self, value: int):
        if not self.stick and value == self.maximum():
            self.stick = True
        elif self.stick and value != self.maximum():
            self.stick = False

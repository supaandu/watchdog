"""The "start a focus session" dialog."""
from datetime import datetime, timedelta

from PySide6.QtWidgets import (
    QButtonGroup, QDialog, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout)

from sessions import parse_until

PRESET_MINUTES = (25, 50, 90)
DEFAULT_MINUTES = 50
DEFAULT_SENTENCE = "Focus session"


class StartDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Start a focus session")
        self.setMinimumWidth(420)
        self.sentence = QLineEdit(placeholderText="e.g. studying for my exam, unless dinner plans change")
        self.until = QLineEdit(placeholderText="or until a time, e.g. 5pm")
        self.error = QLabel(styleSheet="color: #b3261e")
        self.presets = QButtonGroup(self)
        start = QPushButton("Start", default=True)
        start.clicked.connect(self._accept)

        row = QHBoxLayout()
        for minutes in PRESET_MINUTES:
            button = QPushButton(f"{minutes} min", checkable=True, checked=minutes == DEFAULT_MINUTES)
            self.presets.addButton(button, minutes)
            row.addWidget(button)
        self.until.textEdited.connect(lambda: self._clear_presets())
        self.presets.buttonClicked.connect(lambda _b: self.until.clear())

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("What are you doing?"))
        layout.addWidget(self.sentence)
        layout.addWidget(QLabel("For how long?"))
        layout.addLayout(row)
        layout.addWidget(self.until)
        layout.addWidget(self.error)
        layout.addWidget(start)
        self.planned_end: datetime | None = None

    def _clear_presets(self) -> None:
        self.presets.setExclusive(False)
        for button in self.presets.buttons():
            button.setChecked(False)
        self.presets.setExclusive(True)

    def _accept(self) -> None:
        now = datetime.now()
        try:
            if self.until.text().strip():
                self.planned_end = parse_until(self.until.text(), now)
            else:
                minutes = self.presets.checkedId()
                self.planned_end = now + timedelta(minutes=minutes if minutes > 0 else DEFAULT_MINUTES)
        except ValueError:
            self.error.setText("Type a time like 5pm or 17:30, or pick a length.")
            return
        self.accept()

    def result_sentence(self) -> str:
        return self.sentence.text().strip() or DEFAULT_SENTENCE

"""Edit the people who always get through a focus session."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCompleter, QDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget, QPushButton, QVBoxLayout)

from contacts import ContactBook
from prefs import PrefStore

NOTE = ("Messages and calls from these people always pop up during a focus session. "
        "Use the name exactly as it appears in your contacts. Only these names are saved on this PC.")


class AlwaysDialog(QDialog):
    def __init__(self, prefs: PrefStore, book: ContactBook | None, parent=None):
        super().__init__(parent)
        self.prefs = prefs
        self.setWindowTitle("Always interrupt me for…")
        self.setMinimumWidth(420)
        self.names = QListWidget()
        self.names.addItems(prefs.always())
        self.entry = QLineEdit(placeholderText="Type a contact's name")
        if book is not None:
            completer = QCompleter(sorted({c.name for c in book.contacts}, key=str.casefold), self)
            completer.setCaseSensitivity(Qt.CaseInsensitive)
            completer.setFilterMode(Qt.MatchContains)
            self.entry.setCompleter(completer)
        self.entry.returnPressed.connect(self.add_name)
        add, remove, save = QPushButton("Add"), QPushButton("Remove selected"), QPushButton("Save", default=True)
        add.clicked.connect(self.add_name)
        remove.clicked.connect(self.remove_selected)
        save.clicked.connect(self.save)
        top = QHBoxLayout()
        top.addWidget(self.entry, 1)
        top.addWidget(add)
        bottom = QHBoxLayout()
        bottom.addWidget(remove)
        bottom.addStretch(1)
        bottom.addWidget(save)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(NOTE, wordWrap=True))
        layout.addLayout(top)
        layout.addWidget(self.names)
        layout.addLayout(bottom)

    def current(self) -> list[str]:
        return [self.names.item(i).text() for i in range(self.names.count())]

    def add_name(self) -> None:
        name = " ".join(self.entry.text().split())
        if name and name.casefold() not in {n.casefold() for n in self.current()}:
            self.names.addItem(name)
        self.entry.clear()

    def remove_selected(self) -> None:
        for item in self.names.selectedItems():
            self.names.takeItem(self.names.row(item))

    def save(self) -> None:
        self.prefs.set_always(self.current())
        self.accept()

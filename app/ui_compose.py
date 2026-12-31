"""New message: find a contact (or type a full number or email), pick exactly who, write, send.

Nothing is picked for you: a recipient must be clicked (or a full address typed), and
Enter never sends, so a message cannot go to the first search result by accident.
"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QLabel, QLineEdit, QListWidget, QListWidgetItem, QPlainTextEdit,
    QVBoxLayout)

from address import address_of, typed_number
from contacts import ContactBook
from mapmsg import normalize_number
from ui_reply import MAX_TEXT

class ComposeDialog(QDialog):
    def __init__(self, book: ContactBook):
        super().__init__()
        self.setWindowTitle("New message")
        self.resize(420, 440)
        self.book = book
        note = ("Type a name, then click the right person (or type a full number or email)." if book.loaded
                else "Contacts are not loaded yet. Type a full phone number.")
        self.to = QLineEdit(placeholderText="To: name, number or email")
        self.matches = QListWidget()
        self.chosen = QLabel("To: nobody chosen yet", textFormat=Qt.PlainText)
        self.message = QPlainTextEdit(placeholderText="Message")
        self.counter = QLabel("", textFormat=Qt.PlainText)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
        self.send_button = self.buttons.addButton("Send", QDialogButtonBox.AcceptRole)
        for button in self.buttons.buttons():
            button.setAutoDefault(False)
            button.setDefault(False)
        layout = QVBoxLayout(self)
        for widget in (QLabel(note, textFormat=Qt.PlainText, wordWrap=True), self.to, self.matches,
                       self.chosen, self.message, self.counter, self.buttons):
            layout.addWidget(widget)
        self.to.textChanged.connect(self._search)
        self.to.returnPressed.connect(self.matches.setFocus)
        self.matches.currentRowChanged.connect(self._update)
        self.message.textChanged.connect(self._update)
        self.buttons.accepted.connect(self._accept)
        self.buttons.rejected.connect(self.reject)
        self._update()

    def _search(self, text: str) -> None:
        self.matches.clear()
        for contact in self.book.search(text):
            for raw in contact.numbers:
                number = typed_number(raw) or self._short(raw)
                if number is None:
                    continue
                item = QListWidgetItem(f"{contact.name}  ·  {number}")
                item.setData(Qt.UserRole, (contact.name, number))
                self.matches.addItem(item)
        self.matches.setCurrentRow(-1)
        self._update()

    @staticmethod
    def _short(raw: str) -> str | None:
        try:
            return normalize_number(raw)
        except ValueError:
            return None

    def recipient(self) -> tuple[str, str] | None:
        """(name to show, number or email) or None. A full typed address wins over the list.
        """
        number = typed_number(self.to.text())
        email = address_of(self.to.text()) if number is None else None
        if email is not None:
            return email, email
        if number is not None:  # a known contact's number joins their thread under their name
            return self.book.name_for_number(number) or number, number
        item = self.matches.currentItem()
        return tuple(item.data(Qt.UserRole)) if item is not None and item.isSelected() else None

    def text(self) -> str:
        return self.message.toPlainText().strip()

    def _update(self) -> None:
        recipient, size = self.recipient(), len(self.text())
        self.chosen.setText(f"To: {recipient[0]} ({recipient[1]})" if recipient else "To: nobody chosen yet")
        self.counter.setText(f"{size}/{MAX_TEXT}" + ("  — too long" if size > MAX_TEXT else ""))
        self.send_button.setText(f"Send to {recipient[0]}" if recipient else "Send")
        self.send_button.setEnabled(recipient is not None and 0 < size <= MAX_TEXT)

    def _accept(self) -> None:
        if self.send_button.isEnabled():
            self.accept()

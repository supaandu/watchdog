"""The reply bar under the held messages: pick a sender above, type, send."""
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget

from group_chat import SENT_PREFIX

MAX_TEXT = 2000


class ReplyBar(QWidget):
    send_requested = Signal(str, str, str)  # name, number, text
    members_requested = Signal(str)  # a group's chat key

    def __init__(self):
        super().__init__()
        self.status = QLabel("Select someone above to reply.", textFormat=Qt.PlainText, wordWrap=True)
        self.warning = QLabel(textFormat=Qt.PlainText, wordWrap=True, styleSheet="color: #b00020;")
        self.warning.hide()
        self.text = QLineEdit(maxLength=MAX_TEXT, placeholderText="Reply…")
        self.send_button = QPushButton("Send")
        self.members_button = QPushButton("Members…")
        self.members_button.hide()
        row = QHBoxLayout()
        row.addWidget(self.text)
        row.addWidget(self.members_button)
        row.addWidget(self.send_button)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.warning)
        layout.addWidget(self.status)
        layout.addLayout(row)
        self.name: str | None = None
        self.number: str | None = None
        self._drafts: dict[str, str] = {}  # unsent text per person, so it never follows the selection
        self._confirm = False  # the number changed under a draft: the next Send only confirms
        self.send_button.clicked.connect(self._send)
        self.members_button.clicked.connect(
            lambda: self.name and self.members_requested.emit(self.name[len(SENT_PREFIX):]))
        self.text.returnPressed.connect(self._send)
        self.text.textChanged.connect(self._update_button)
        self.set_target(None, None, "Select someone above to reply.")

    def set_target(self, name: str | None, number: str | None, note: str) -> None:
        if name != self.name:
            if self.name is not None and self.text.text():
                self._drafts[self.name] = self.text.text()
            self.text.setText(self._drafts.pop(name, "") if name is not None else "")
            self._confirm = False
        elif number != self.number and number is not None and self.text.text().strip():
            self._confirm = True
            note += f" — the number just changed to {number}; press Send again to confirm."
        self.name, self.number = name, number
        self.members_button.setVisible(bool(name) and name.startswith(SENT_PREFIX))
        self.status.setText(note)
        self.text.setEnabled(number is not None)
        self._update_button()

    def set_warning(self, text: str | None) -> None:
        """A standing problem with sending (shown above the usual note), or None to hide it."""
        self.warning.setText(text or "")
        self.warning.setVisible(bool(text))

    def _update_button(self) -> None:
        self.send_button.setEnabled(self.number is not None and bool(self.text.text().strip()))

    def _send(self) -> None:
        text = self.text.text().strip()
        if self.name is None or self.number is None or not text:
            return
        if self._confirm:
            self._confirm = False
            self.status.setText(f"Number changed to {self.number}: confirmed. Press Send to send.")
            return
        self.text.clear()
        self.send_requested.emit(self.name, self.number, text)

    def restore(self, name: str, text: str) -> None:
        """Put back a text that could not be sent, so it is not lost."""
        if name == self.name:
            self.text.setText(text)
        else:
            self._drafts[name] = text

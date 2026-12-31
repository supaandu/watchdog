"""History: every conversation from the last 30 days, with a reply bar.

Conversations on the left (newest first, searchable), the chosen one's messages on the
right, grouped by day. Only what reached this PC is here: see the notes in the header.
"""
from datetime import datetime

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtGui import QBrush, QColor, QFont
from PySide6.QtWidgets import (
    QLabel, QLineEdit, QListWidget, QListWidgetItem, QPushButton, QSplitter, QVBoxLayout, QWidget)

from contacts import ContactBook
from grouping import SenderGroup, entry_time, group_held, line_text, address_names
from inbox_store import InboxMessage
from coverage_store import Gap
from history_model import day_label, gap_text, preview, with_gaps
from reply_target import NO_GROUPS, GroupContext, choose_target
from senders import SenderDirectory
from sent import Sent
from store import Stored
from ui_held import HIDDEN_NOTE, SENT_NOTES
from ui_model import clock
from ui_reply import ReplyBar

PREVIEW_WIDTH = 40
CALL_APPS = frozenset({"com.apple.mobilephone", "com.apple.facetime", ""})
GREY, BLUE, AMBER = QBrush(QColor("#9e9e9e")), QBrush(QColor("#1565c0")), QBrush(QColor("#b26a00"))
NOTE = ("Texts that reached this PC in the last 30 days. Missing: replies typed on the phone. "
        "Orange lines mark when this PC was not receiving; texts from then may be missing.")


class HistoryWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Watchdog: history")
        self.resize(820, 560)
        self.search = QLineEdit(placeholderText="Search people")
        self.conversations = QListWidget()
        self.header = QLabel("", textFormat=Qt.PlainText, wordWrap=True)
        self.messages = QListWidget(wordWrap=True)
        self.reply = ReplyBar()
        self.peek_button = QPushButton("Peek anyway")
        self.peek_button.hide()
        left, right = QWidget(), QWidget()
        left_layout, right_layout = QVBoxLayout(left), QVBoxLayout(right)
        left_layout.addWidget(self.search)
        left_layout.addWidget(self.conversations)
        for widget in (self.header, self.messages, self.reply):
            right_layout.addWidget(widget)
        splitter = QSplitter()
        splitter.addWidget(left)
        splitter.addWidget(right)
        splitter.setSizes([260, 560])
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(NOTE, textFormat=Qt.PlainText, wordWrap=True))
        layout.addWidget(self.peek_button)
        layout.addWidget(splitter, 1)  # the lists get the space, not the note
        self._groups: dict[str, SenderGroup] = {}
        self._signature: tuple | None = None
        self._reselect: str | None = None  # the conversation selected before a privacy change
        self.group_context: GroupContext = NO_GROUPS  # your number and stray group replies
        self.privacy: str | None = None  # during a session: "counts" or "names" hides message text
        self.book: ContactBook | None = None
        self.contacts_note = "Loading contacts from the iPhone…"
        self.directory = SenderDirectory()
        self.saved: dict[int, str] = {}
        self.gaps: list[Gap] = []
        self.now = datetime.now()
        self.search.textChanged.connect(self._filter)
        self.conversations.currentItemChanged.connect(lambda *_: self._show_selected())

    def set_group_context(self, context: GroupContext) -> None:
        if context != self.group_context:
            self.group_context = context
            item = self.conversations.currentItem()
            group = self._groups.get(item.data(Qt.UserRole)) if item is not None else None
            if group is not None:
                target = choose_target(group, self.directory, self.book, self.contacts_note, self.saved,
                                       groups=self.group_context)
                self.reply.set_target(target.name, target.number, target.note)

    def set_privacy(self, privacy: str | None) -> None:
        """Clears at once on a change, so a failed refresh can never leave previews showing."""
        if privacy == self.privacy:
            return
        current = self.conversations.currentItem()
        self._reselect = current.data(Qt.UserRole) if current is not None else None
        self.privacy, self._signature, self._groups = privacy, None, {}
        with QSignalBlocker(self.conversations):
            self.conversations.clear()
        self._show_selected()

    def set_contacts(self, book: ContactBook | None, note: str = "") -> None:
        self.book, self.contacts_note = book, note or "Contacts are not available."
        self._show_selected()

    def set_saved(self, saved: dict[int, str]) -> None:
        self.saved = saved
        self._show_selected()

    def set_directory(self, directory: SenderDirectory) -> None:
        self.directory = directory
        self._show_selected()

    def update_from(self, items: list[Stored], sent: list[Sent], now: datetime,
                    inbox: list[InboxMessage] = (), gaps: list[Gap] = ()) -> None:
        self.now = now
        self.gaps = list(gaps)
        numbers = {m.number for m in inbox} | {s.number for s in sent if s.name == s.number}
        names = address_names(sorted(numbers), items, self.saved, self.book)
        self.peek_button.setVisible(self.privacy is not None)
        signature = (tuple((i.id, i.removed_at, i.notification.message) for i in items),
                     tuple((s.id, s.status) for s in sent), tuple(inbox), tuple(names.items()), tuple(self.gaps),
                     self.privacy, tuple(self.group_context.stray_sends.items()))
        if signature == self._signature:
            return
        self._signature = signature
        people, _others = group_held(items, sent, names, inbox,
                                     dict(self.group_context.stray_sends))
        if self.privacy == "counts":
            people = []  # not even names
        self._groups = {group.label: group for group in people}
        current = self.conversations.currentItem()
        selected = current.data(Qt.UserRole) if current is not None else self._reselect
        self._reselect = None
        with QSignalBlocker(self.conversations):
            self.conversations.clear()
            for group in people:
                self.conversations.addItem(self._row(group))
                if group.label == selected:
                    self.conversations.setCurrentRow(self.conversations.count() - 1)
        self._filter(self.search.text())
        self._show_selected()

    def _row(self, group: SenderGroup) -> QListWidgetItem:
        if self.privacy is not None:
            item = QListWidgetItem(f"{group.label}\nhidden until your session ends")
            item.setData(Qt.UserRole, group.label)
            return item
        last = group.entries()[-1]
        when = entry_time(last)
        text = ("You: " + last.text) if isinstance(last, Sent) else last.text if isinstance(last, InboxMessage) \
            else line_text(last, group)
        item = QListWidgetItem(f"{group.label}\n{day_label(when, self.now)} {clock(when)} · "
                               f"{preview(text, PREVIEW_WIDTH)}")
        item.setData(Qt.UserRole, group.label)
        return item

    def _filter(self, text: str) -> None:
        query = text.strip().casefold()
        for row in range(self.conversations.count()):
            item = self.conversations.item(row)
            item.setHidden(bool(query) and query not in item.data(Qt.UserRole).casefold())

    def _show_selected(self) -> None:
        item = self.conversations.currentItem()
        group = self._groups.get(item.data(Qt.UserRole)) if item is not None else None
        self.messages.clear()
        if self.privacy is not None:
            self.header.setText(HIDDEN_NOTE)
            if group is None:
                self.reply.set_target(None, None, "Select someone to reply.")
                return
            target = choose_target(group, self.directory, self.book, self.contacts_note, self.saved,
                                   groups=self.group_context)
            self.reply.set_target(target.name, target.number, target.note)
            return
        if group is None:
            self.header.setText("Pick a conversation on the left.")
            self.reply.set_target(None, None, "Select someone to reply.")
            return
        extra = f", {len(group.inbox)} seen only on the phone" if group.inbox else ""
        self.header.setText(f"{group.label} · {len(group.items)} received{extra}, {len(group.sent)} sent from this PC")
        self._fill_messages(group)
        target = choose_target(group, self.directory, self.book, self.contacts_note, self.saved,
                                   groups=self.group_context)
        self.reply.set_target(target.name, target.number, target.note)

    def _fill_messages(self, group: SenderGroup) -> None:
        day = None
        entries = group.entries()
        for entry in with_gaps(entries, [entry_time(e) for e in entries], self.gaps, self.now):
            if isinstance(entry, Gap):
                self.messages.addItem(self._gap(entry))
                continue
            when = entry_time(entry)
            label = day_label(when, self.now)
            if label != day:
                day = label
                heading = QListWidgetItem(label)
                font = QFont(heading.font())
                font.setBold(True)
                heading.setFont(font)
                heading.setFlags(Qt.NoItemFlags)
                self.messages.addItem(heading)
            self.messages.addItem(self._message(entry, when, group))
        self.messages.scrollToBottom()

    def _gap(self, gap: Gap) -> QListWidgetItem:
        item = QListWidgetItem(f"— {gap_text(gap, self.now)} —")
        font = QFont(item.font())
        font.setItalic(True)
        item.setFont(font)
        item.setForeground(AMBER)
        item.setFlags(Qt.NoItemFlags)
        item.setData(Qt.UserRole, "gap")
        return item

    @staticmethod
    def _message(entry: Stored | Sent | InboxMessage, when: str, group: SenderGroup) -> QListWidgetItem:
        if isinstance(entry, InboxMessage):
            return QListWidgetItem(f"{clock(when)}   {entry.text}   (no notification: chat open on the phone, muted, or a group chat)")
        if isinstance(entry, Sent):
            item = QListWidgetItem(f"{clock(when)}   You: {entry.text}{SENT_NOTES.get(entry.status, '')}")
            item.setForeground(BLUE)
            return item
        kind = "  [call]" if entry.notification.app in CALL_APPS else ""
        item = QListWidgetItem(f"{clock(when)}   {line_text(entry, group)}{kind}")
        if entry.removed_at:
            item.setForeground(GREY)
        return item

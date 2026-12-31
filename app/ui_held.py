"""The held-messages window shown during a session."""
from html import escape
from datetime import datetime

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QHBoxLayout, QHeaderView, QLabel, QPushButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from contacts import ContactBook
from grouping import line_text, message_text, note_time, SenderGroup, group_held, address_names
from senders import SenderDirectory
from sent import Sent
from store import Stored
from ui_model import Snapshot, clock, friendly_app, link_line, minutes_left, plural
from reply_target import NO_GROUPS, GroupContext, choose_target
from ui_reply import ReplyBar

READ_COLOUR = QBrush(QColor("#9e9e9e"))
SENT_COLOUR = QBrush(QColor("#1565c0"))
SENDER = Qt.UserRole + 1  # tree items carry the sender's name for the reply bar
SENT_NOTES = {"sending": "  (sending…)", "sent": "", "failed": "  (not sent)",
              "unknown": "  (may not have sent; check your phone)"}
BANNER_STYLE = "background: #fdecea; color: #8c1d18; padding: 8px; border-radius: 4px;"


HIDDEN_NOTE = "Hidden during your focus session (change this in the tray menu: During sessions, show…)."


def hidden_counts(people: list[SenderGroup], others: list[Stored]) -> str:
    """Counts only: how much is waiting, with no names and no text."""
    waiting = [group for group in people if group.items]  # not people you only texted
    count = sum(len(group.items) for group in waiting)
    who = plural(len(waiting), "person").replace("persons", "people")
    return f"{plural(count, 'message')} from {who}, {len(others)} from other apps. {HIDDEN_NOTE}"


class HeldWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Watchdog: held messages")
        self.resize(560, 480)
        self.banner = QLabel(styleSheet=BANNER_STYLE, wordWrap=True, textFormat=Qt.PlainText)
        self.header = QLabel(wordWrap=True)
        self.start_button = QPushButton("Start a focus session")
        self.end_button = QPushButton("End session now")
        self.new_button = QPushButton("New message…")
        self.history_button = QPushButton("History…")
        self.peek_button = QPushButton("Peek anyway")
        self.peek_button.hide()
        self.tree = QTreeWidget(columnCount=2, headerHidden=True, rootIsDecorated=True)
        self.tree.header().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.tree.header().setStretchLastSection(True)
        self.tree.setWordWrap(True)
        layout = QVBoxLayout(self)
        layout.addWidget(self.banner)
        layout.addWidget(self.header)
        buttons = QHBoxLayout()
        buttons.addWidget(self.start_button)
        buttons.addWidget(self.end_button)
        buttons.addWidget(self.new_button)
        buttons.addWidget(self.history_button)
        buttons.addWidget(self.peek_button)
        layout.addLayout(buttons)
        layout.addWidget(self.tree)
        self.reply = ReplyBar()
        layout.addWidget(self.reply)
        self._signature: tuple | None = None  # None: never drawn
        self._reselect: str | None = None  # the person selected before a privacy change
        self.group_context: GroupContext = NO_GROUPS  # your number and stray group replies
        self.privacy: str | None = None  # during a session: "counts" or "names" hides message text
        self._others_expanded = False
        self._groups: dict[str, SenderGroup] = {}
        self.book: ContactBook | None = None
        self.directory = SenderDirectory()
        self.saved: dict[int, str] = {}
        self.contacts_note = "Loading contacts from the iPhone…"
        self.tree.currentItemChanged.connect(lambda *_: self._retarget())

    def set_contacts(self, book: ContactBook | None, note: str = "") -> None:
        """The loaded contact book, or None with a note saying why there is none."""
        self.book = book
        self.contacts_note = note or "Contacts are not available."
        self._retarget()

    def set_saved(self, saved: dict[int, str]) -> None:
        self.saved = saved
        self._retarget()

    def set_directory(self, directory: SenderDirectory) -> None:
        self.directory = directory
        self._retarget()

    def _retarget(self) -> None:
        item = self.tree.currentItem()
        name = item.data(0, SENDER) if item is not None else None
        group = self._groups.get(name) if name else None
        if group is None:
            self.reply.set_target(None, None, "Select someone above to reply.")
            return
        target = choose_target(group, self.directory, self.book, self.contacts_note, self.saved,
                                   groups=self.group_context)
        self.reply.set_target(target.name, target.number, target.note)

    def set_group_context(self, context: GroupContext) -> None:
        if context != self.group_context:
            self.group_context = context
            self._retarget()

    def set_privacy(self, privacy: str | None) -> None:
        """Clears at once on a change, so a failed refresh can never leave text showing."""
        if privacy == self.privacy:
            return
        current = self.tree.currentItem()
        self._reselect = current.data(0, SENDER) if current is not None else None
        self.privacy, self._signature, self._groups = privacy, None, {}
        with QSignalBlocker(self.tree):
            self.tree.clear()
        self.reply.set_target(None, None, "Select someone above to reply.")  # keeps the draft

    def update_from(self, snap: Snapshot, now: datetime) -> None:
        self.banner.setVisible(snap.link.kind != "flowing")
        self.banner.setText(f"Notifications are not reaching this PC ({link_line(snap.link)}).")
        self.start_button.setVisible(snap.session is None)
        self.end_button.setVisible(snap.session is not None)
        if snap.session is None:
            self.header.setText("No focus session running. Closing this window keeps Watchdog "
                                "in the tray (the dot near the clock; check the ^ arrow).")
        else:
            self.header.setText(f"<b>{escape(snap.session.sentence)}</b><br>"
                                f"{minutes_left(snap.session.planned_end, now)} min left · "
                                f"until {clock(snap.session.planned_end)} · {len(snap.held)} held")
        self.peek_button.setVisible(self.privacy is not None)
        signature = (tuple((item.id, item.removed_at, item.notification.message) for item in snap.held),
                     tuple((s.id, s.status) for s in snap.sent), self.privacy,
                     tuple(self.group_context.stray_sends.items()))
        if signature != self._signature:  # rebuild only on change, so scrolling is not reset
            self._signature = signature
            self._rebuild(list(snap.held), list(snap.sent))

    def _rebuild(self, held: list[Stored], sent: list[Sent]) -> None:
        current = self.tree.currentItem()
        selected = current.data(0, SENDER) if current is not None else self._reselect
        self._reselect = None
        with QSignalBlocker(self.tree):  # no retargeting mid-rebuild: it would steal focus
            self._fill(held, sent, selected)
        self._retarget()

    def _fill(self, held: list[Stored], sent: list[Sent], selected: str | None) -> None:
        others_item = self.tree.topLevelItem(self.tree.topLevelItemCount() - 1)
        if others_item is not None and others_item.data(0, Qt.UserRole) == "others":
            self._others_expanded = others_item.isExpanded()
        self.tree.clear()
        numbers = {s.number for s in sent if s.name == s.number}
        people, others = group_held(held, sent, address_names(numbers, held, self.saved, self.book),
                                    strays=dict(self.group_context.stray_sends))
        self._groups = {group.label: group for group in people}
        if self.privacy == "counts":
            self._groups = {}
            self.tree.addTopLevelItem(QTreeWidgetItem([hidden_counts(people, others), ""]))
            return
        for group in people:
            unread = sum(1 for item in group.items if item.removed_at is None)
            parent = QTreeWidgetItem([group.label, f"{len(group.items)} · {unread} unread"])
            parent.setData(0, SENDER, group.label)
            font = parent.font(0)
            font.setBold(True)
            parent.setFont(0, font)
            if self.privacy == "names":
                parent.setText(1, f"{plural(len(group.items), 'message')} · hidden until your session ends"
                               if group.items else "no new messages")
                self.tree.addTopLevelItem(parent)
                if group.label == selected:
                    self.tree.setCurrentItem(parent)
                continue
            for entry in group.entries():
                if isinstance(entry, Sent):
                    self._sent_child(parent, entry)
                else:
                    self._child(parent, clock(note_time(entry)), line_text(entry, group), entry)
                parent.child(parent.childCount() - 1).setData(0, SENDER, group.label)
            self.tree.addTopLevelItem(parent)
            parent.setExpanded(True)
            if group.label == selected:
                self.tree.setCurrentItem(parent)
        if others:
            parent = QTreeWidgetItem([f"Other apps ({len(others)})", ""])
            parent.setData(0, Qt.UserRole, "others")
            for item in (others if self.privacy is None else ()):
                label = f"{friendly_app(item.notification.app)}: {item.notification.title}"
                self._child(parent, clock(note_time(item)), f"{label} — {message_text(item)}", item)
            self.tree.addTopLevelItem(parent)
            parent.setExpanded(self._others_expanded)
        if not held and not sent:
            self.tree.addTopLevelItem(QTreeWidgetItem(["Nothing yet", ""]))

    @staticmethod
    def _sent_child(parent: QTreeWidgetItem, sent: Sent) -> None:
        text = " ".join(sent.text.split())
        child = QTreeWidgetItem([clock(sent.sent_at), f"You: {text}{SENT_NOTES.get(sent.status, '')}"])
        child.setForeground(0, SENT_COLOUR)
        child.setForeground(1, SENT_COLOUR)
        parent.addChild(child)

    @staticmethod
    def _child(parent: QTreeWidgetItem, when: str, text: str, item: Stored) -> None:
        child = QTreeWidgetItem([when, text + ("  (read on phone)" if item.removed_at else "")])
        if item.removed_at:
            child.setForeground(0, READ_COLOUR)
            child.setForeground(1, READ_COLOUR)
        parent.addChild(child)

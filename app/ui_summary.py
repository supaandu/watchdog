"""The end-of-session summary, with "should this have interrupted me?" for each message."""
from collections import Counter
from html import escape
from datetime import datetime

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QButtonGroup, QDialog, QFrame, QGridLayout, QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget)

from grouping import group_held, summarize
from sessions import Session, SessionStore
from store import Stored
from grouping import line_text, note_time
from ui_model import clock, friendly_app, plural, summary_line

YES, NO = 1, 0
MAX_TEXT = 140


class SummaryDialog(QDialog):
    def __init__(self, session: Session, held: list[Stored], sessions: SessionStore, parent=None):
        super().__init__(parent)
        self.session, self.sessions = session, sessions
        self.setWindowTitle("Focus session finished")
        self.resize(620, 520)
        people, others = group_held(held)

        layout = QVBoxLayout(self)
        peeks = sessions.peeks(session.id)
        peeked = f" · you peeked {plural(peeks, 'time')}" if peeks else ""
        layout.addWidget(QLabel(f"<b>{escape(session.sentence)}</b><br>{summary_line(session, summarize(held))}{peeked}",
                                wordWrap=True))
        if people:
            layout.addWidget(QLabel("Should any of these have interrupted you? When AI judgement is "
                                    "on, your answers (and those messages) go along with later AI "
                                    "questions so it learns what matters to you.", wordWrap=True))
        layout.addWidget(self._message_list(people), stretch=1)
        if others:
            counts = Counter(friendly_app(item.notification.app) for item in others)
            detail = ", ".join(f"{name} {count}" for name, count in counts.most_common())
            layout.addWidget(QLabel(f"Other apps: {detail}", wordWrap=True, textFormat=Qt.PlainText))
        done = QPushButton("Done", default=True)
        done.clicked.connect(self.accept)
        layout.addWidget(done)

    def _message_list(self, people) -> QScrollArea:
        answers = self.sessions.feedback(self.session.id)
        grid_host = QWidget()
        grid = QGridLayout(grid_host)
        row = 0
        if not people:
            grid.addWidget(QLabel("No messages from people this session."), 0, 0)
        for group in people:
            grid.addWidget(QLabel(f"<b>{escape(group.label)}</b>"), row, 0, 1, 4)
            row += 1
            for item in group.items:
                text = line_text(item, group)
                text = text if len(text) <= MAX_TEXT else text[:MAX_TEXT - 1] + "…"
                grid.addWidget(QLabel(clock(note_time(item))), row, 0)
                # Plain text: a message must never be rendered as HTML.
                grid.addWidget(QLabel(text, wordWrap=True, textFormat=Qt.PlainText), row, 1)
                self._answer_buttons(grid, row, item.id, answers.get(item.id))
                row += 1
            line = QFrame(frameShape=QFrame.HLine)
            grid.addWidget(line, row, 0, 1, 4)
            row += 1
        grid.setColumnStretch(1, 1)
        grid.setRowStretch(row, 1)
        scroll = QScrollArea(widgetResizable=True)
        scroll.setWidget(grid_host)
        return scroll

    def _answer_buttons(self, grid: QGridLayout, row: int, notification_id: int, current: bool | None) -> None:
        group = QButtonGroup(self)
        for column, (label, value) in enumerate((("Yes", YES), ("No", NO)), start=2):
            button = QPushButton(label, checkable=True, checked=current is not None and int(current) == value)
            button.setToolTip("Should this have interrupted you?")
            group.addButton(button, value)
            grid.addWidget(button, row, column)
        group.idClicked.connect(lambda value, nid=notification_id: self.sessions.set_feedback(
            self.session.id, nid, should_interrupt=value == YES, now=datetime.now()))

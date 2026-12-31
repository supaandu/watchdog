"""The pop-up for messages that break through a focus session."""
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from decisions import AI_YES, Decision
from grouping import message_text, sender_of
from store import Stored
from ui_model import clock, friendly_app

RULE_REASONS = {"call": "Phone call", "always": "On your always list", "urgent": "Urgent wording"}
MAX_ROWS = 6  # older ones are still in Held messages


@dataclass(frozen=True)
class Breakthrough:
    decision: Decision
    item: Stored | None  # None only if the notification was purged in between


def reason_text(decision: Decision) -> str:
    if decision.rule:
        return RULE_REASONS.get(decision.rule, decision.rule)
    if decision.ai == AI_YES:
        return f"AI: {decision.ai_why}" if decision.ai_why else "AI thought this can't wait"
    return ""


def split_unshown(pending: Sequence[Decision], session_id: int | None) -> tuple[list[Decision], list[Decision]]:
    """(pop up now, mark shown quietly). Answers that arrive after their session ended never pop up."""
    show = [d for d in pending if session_id is not None and d.session_id == session_id]
    quiet = [d for d in pending if d not in show]
    return show, quiet


def default_beep() -> None:
    try:
        import winsound
        winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
    except (ImportError, RuntimeError):  # no sound is better than no pop-up
        pass


class BreakthroughWindow(QWidget):
    open_held = Signal()
    not_worth_it = Signal(int, int)  # session id, notification id

    def __init__(self, beep: Callable[[], None] = default_beep):
        super().__init__(None, Qt.Window | Qt.WindowStaysOnTopHint)
        self.setWindowTitle("Watchdog: this one can't wait")
        self.setMinimumWidth(460)
        self.beep = beep
        self.entries: list[Breakthrough] = []
        self.hidden = 0  # older breakthroughs pushed out of the list; still in Held messages
        self.rows = QVBoxLayout()
        held = QPushButton("Open held messages")
        held.clicked.connect(self._open_held)
        done = QPushButton("OK", default=True)
        done.clicked.connect(self.close)
        buttons = QHBoxLayout()
        buttons.addWidget(held)
        buttons.addStretch(1)
        buttons.addWidget(done)
        layout = QVBoxLayout(self)
        layout.addLayout(self.rows)
        layout.addLayout(buttons)

    def add(self, entries: Sequence[Breakthrough]) -> None:
        if not entries:
            return
        everything = [*self.entries, *entries]
        self.hidden += max(0, len(everything) - MAX_ROWS)
        self.entries = everything[-MAX_ROWS:]
        self._render()
        self.beep()
        self.showNormal()  # also brings it back if it was minimized
        self.raise_()
        self.activateWindow()

    def closeEvent(self, event) -> None:
        self.entries, self.hidden = [], 0
        super().closeEvent(event)

    def _open_held(self) -> None:
        self.open_held.emit()
        self.close()

    def _render(self) -> None:
        while self.rows.count():
            child = self.rows.takeAt(0)
            widget = child.widget()
            if widget is not None:
                widget.setParent(None)  # gone now, not at the next event loop pass
                widget.deleteLater()
        if self.hidden:
            self.rows.addWidget(QLabel(f"…and {self.hidden} earlier, in Held messages",
                                       styleSheet="color: #555"))
        for entry in self.entries:
            self.rows.addWidget(self._row(entry))

    def _row(self, entry: Breakthrough) -> QWidget:
        row = QWidget()
        layout = QVBoxLayout(row)
        if entry.item is not None:
            note = entry.item.notification
            who = f"{sender_of(entry.item)} · {friendly_app(note.app)} · {clock(note.received_at)}"
            text = message_text(entry.item)
        else:
            who, text = "A message", "(no longer stored)"
        # Plain text only: names and messages come from other people and must never render as HTML.
        title = _plain(who, "font-weight: bold")
        body = _plain(text)
        body.setWordWrap(True)
        body.setTextInteractionFlags(Qt.TextSelectableByMouse)
        reason = _plain(reason_text(entry.decision), "color: #6d4c00")
        wrong = QPushButton("Shouldn't have interrupted")
        decision = entry.decision
        wrong.clicked.connect(lambda _=False, d=decision, b=wrong: self._mark_wrong(d, b))
        footer = QHBoxLayout()
        footer.addWidget(reason, 1)
        footer.addWidget(wrong)
        layout.addWidget(title)
        layout.addWidget(body)
        layout.addLayout(footer)
        return row

    def _mark_wrong(self, decision: Decision, button: QPushButton) -> None:
        self.not_worth_it.emit(decision.session_id, decision.notification_id)
        button.setEnabled(False)
        button.setText("Noted")


def _plain(text: str, style: str = "") -> QLabel:
    label = QLabel(styleSheet=style)
    label.setTextFormat(Qt.PlainText)
    label.setText(text)
    return label

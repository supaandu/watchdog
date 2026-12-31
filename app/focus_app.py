"""Watchdog window: tray icon, focus sessions, held messages and the end-of-session summary.

    python focus_app.py      (pythonw focus_app.py to run without a console)

Reads what the listener (service.py) stores. Sending texts and loading contacts run in a
short-lived helper process (phone_tool.py), so the window never blocks on Bluetooth.
"""
import logging
import signal
import sqlite3
import sys
from datetime import datetime, timedelta
from logging.handlers import RotatingFileHandler

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAction, QActionGroup, QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QMenu, QMessageBox, QSystemTrayIcon

from app_groups import GroupRepliesMixin
from contacts import ContactBook
from group_chat import SENT_PREFIX, chat_label
from decisions import DecisionStore
from phone_health import SEND_REFUSED_TEXT, PhoneHealthStore, is_refusal, stuck_text
from prefs import AI_MODES, FOCUS_VIEWS, PrefStore
from paths import DATA_DIR, DATABASE
from phone_jobs import PhoneJobs
from senders import SenderDirectory
from sent import SentStore
from phone_events import apply_outcomes
from coverage_store import CoverageStore
from inbox_store import InboxStore, inbox_only
from lessons import Lessons
from triage_rules import AlwaysList
from sources import SourceStore
from sessions import SessionStore, iso
from status import LinkView, StatusStore, link_view
from store import Store
from ui_breakthrough import Breakthrough, BreakthroughWindow, split_unshown
from ui_compose import ComposeDialog
from ui_held import HeldWindow
from ui_history import HistoryWindow
from ui_model import Snapshot, clock, held_in, take_snapshot, tray_tooltip
from ui_prefs import AlwaysDialog
from ui_start import StartDialog
from ui_summary import SummaryDialog
from winutil import claim_single_instance

REFRESH_MS = 2000
CONTACTS_REFRESH_MS = 30 * 60 * 1000
HISTORY_DAYS = 30  # the listener keeps this long too
log = logging.getLogger("watchdog.window")
ICON_COLOURS = {"flowing": "#2e7d32", "down": "#c62828", "listener-off": "#9e9e9e"}
ICON_SIZE = 64
AI_MODE_LABELS = {"live": "AI can interrupt (live)", "shadow": "AI only takes notes (shadow)",
                  "off": "AI off: rules only"}


def dot_icon(colour: str, ring: bool) -> QIcon:
    """A filled circle; a white ring marks a running session."""
    pixmap = QPixmap(ICON_SIZE, ICON_SIZE)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor(colour))
    painter.drawEllipse(4, 4, ICON_SIZE - 8, ICON_SIZE - 8)
    if ring:
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QColor("white"))
        pen = painter.pen()
        pen.setWidth(7)
        painter.setPen(pen)
        painter.drawEllipse(18, 18, ICON_SIZE - 36, ICON_SIZE - 36)
    painter.end()
    return QIcon(pixmap)


SUGGESTION_TITLE = "Always interrupt for this person?"
PEEK_FOR = timedelta(minutes=5)  # then held messages hide again
VIEW_LABELS = {"counts": "Counts only", "names": "Names only", "everything": "Everything"}


PEEK_QUESTION = ("Show held messages and history for the next 5 minutes? "
                 "Your summary will note that you peeked.")
VIEW_QUESTION = ("Show more of your held messages and history for the rest of this session? "
                 "Your summary will note that you peeked.")


def peek_box(question: str) -> QMessageBox:
    box = QMessageBox(QMessageBox.Question, "Peek at held messages?", question)
    box.setTextFormat(Qt.PlainText)
    box.setWindowFlag(Qt.WindowStaysOnTopHint, True)
    box.addButton("Yes", QMessageBox.YesRole)
    box.setDefaultButton(box.addButton("No", QMessageBox.NoRole))
    return box


def suggestion_text(name: str, count: int) -> str:
    return (f"You said {count} times that {name}'s messages should have interrupted you.\n\n"
            f"Always let {name} interrupt your focus sessions?")


def suggestion_box_with(title: str, text: str) -> QMessageBox:
    """Plain text (a contact name is never read as HTML), on top, with an explicit Not now."""
    box = QMessageBox(QMessageBox.Question, title, text)
    box.setTextFormat(Qt.PlainText)
    box.setWindowFlag(Qt.WindowStaysOnTopHint, True)
    box.addButton("Yes", QMessageBox.YesRole)
    box.addButton("No", QMessageBox.NoRole)
    not_now = box.addButton("Not now", QMessageBox.RejectRole)
    box.setEscapeButton(not_now)
    box.setDefaultButton(not_now)  # a stray Enter decides nothing
    return box


def suggestion_box(name: str, count: int) -> QMessageBox:
    return suggestion_box_with(SUGGESTION_TITLE, suggestion_text(name, count))


class FocusApp(GroupRepliesMixin):
    def __init__(self, app: QApplication, store: Store):
        self.app, self.store = app, store
        self.sessions, self.status = SessionStore(store.db), StatusStore(store.db)
        self.sent, self.sources = SentStore(store.db), SourceStore(store.db)
        self.inbox, self.coverage = InboxStore(store.db), CoverageStore(store.db)
        self.decisions, self.prefs = DecisionStore(store.db), PrefStore(store.db)
        self.health = PhoneHealthStore(store.db)
        self.stuck_warned = False  # one tray warning per break
        self.peek_until: datetime | None = None
        self.peek_session: int | None = None
        self.sources_seen = 0
        # Single instance: any send still "sending" belonged to a window that is gone.
        self.sent.expire_sending(before="9999")
        self.summary: SummaryDialog | None = None
        self.snapshot: Snapshot | None = None
        self.starting = False  # a start dialog is open
        self.book = None
        self.directory = SenderDirectory()  # the listener reads the inbox; matches arrive as saved pairings
        self._build_windows()
        self._build_groups()
        self._build_jobs()
        self._build_tray()
        app.aboutToQuit.connect(self._quitting)
        self.timer = QTimer(interval=REFRESH_MS, timeout=self.refresh)
        self.timer.start()
        self.contacts_timer = QTimer(interval=CONTACTS_REFRESH_MS, timeout=self.jobs.load_contacts)
        self.contacts_timer.start()
        self.jobs.load_contacts()
        self.refresh()
        self.show_held()  # something visible on launch; closing it leaves the tray icon
        self.tray.showMessage("Watchdog is running",
                              "Find the dot near the clock (check the ^ arrow).",
                              QSystemTrayIcon.Information, 4000)

    def _build_windows(self) -> None:
        self.held, self.history = HeldWindow(), HistoryWindow()
        for window in (self.held, self.history):
            window.set_directory(self.directory)
            window.reply.send_requested.connect(
                lambda name, number, text, bar=window.reply: self.send_text(name, number, text, bar))
        self.held.start_button.clicked.connect(self.start_session)
        self.held.end_button.clicked.connect(self.end_session)
        self.held.new_button.clicked.connect(self.compose)
        self.held.history_button.clicked.connect(self.show_history)
        self.held.peek_button.clicked.connect(self.peek)
        self.history.peek_button.clicked.connect(self.peek)
        self.breakthrough = BreakthroughWindow()
        self.breakthrough.open_held.connect(self.show_held)
        self.breakthrough.not_worth_it.connect(
            lambda sid, nid: self.sessions.set_feedback(sid, nid, False, datetime.now()))

    def _build_jobs(self) -> None:
        self.jobs = PhoneJobs()
        self.jobs.contacts_ready.connect(self._contacts_ready)
        self.jobs.contacts_failed.connect(self._contacts_failed)
        self.jobs.send_handle.connect(self._send_handle)
        self.jobs.send_finished.connect(self._send_finished)

    def _build_tray(self) -> None:
        self.tray = QSystemTrayIcon(dot_icon(ICON_COLOURS["listener-off"], False))
        menu = QMenu()
        self.start_action = QAction("Start focus session…", triggered=self.start_session)
        self.end_action = QAction("End session now", triggered=self.end_session)
        menu.addAction(self.start_action)
        menu.addAction(self.end_action)
        for label, slot in (("Show held messages", self.show_held), ("History", self.show_history),
                            ("New message…", self.compose), ("Reload contacts", self.jobs.load_contacts)):
            menu.addAction(QAction(label, menu, triggered=slot))
        menu.addSeparator()
        menu.addAction(QAction("Always interrupt me for…", menu, triggered=self.edit_always))
        menu.addAction(QAction("Group replies…", menu, triggered=self.setup_groups))
        self._build_ai_menu(menu)
        self._build_view_menu(menu)
        menu.addSeparator()
        menu.addAction(QAction("Quit window (listener keeps running)", menu, triggered=self.app.quit))
        self.menu = menu  # Qt does not keep the menu alive by itself
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._clicked)
        self.tray.show()

    def _build_ai_menu(self, menu: QMenu) -> None:
        ai_menu = menu.addMenu("AI judgement")
        self.ai_group = QActionGroup(ai_menu, exclusive=True)
        self.ai_actions = {}
        for mode in AI_MODES:
            action = QAction(AI_MODE_LABELS[mode], ai_menu, checkable=True, checked=self.prefs.ai_mode() == mode)
            action.triggered.connect(lambda _=False, m=mode: self.prefs.set_ai_mode(m))
            self.ai_group.addAction(action)
            ai_menu.addAction(action)
            self.ai_actions[mode] = action

    def _build_view_menu(self, menu: QMenu) -> None:
        view_menu = menu.addMenu("During sessions, show…")
        self.view_group = QActionGroup(view_menu, exclusive=True)
        self.view_actions = {}
        for view in FOCUS_VIEWS:
            action = QAction(VIEW_LABELS[view], view_menu, checkable=True, checked=self.prefs.focus_view() == view)
            action.triggered.connect(lambda _=False, v=view: self._set_view(v))
            self.view_group.addAction(action)
            view_menu.addAction(action)
            self.view_actions[view] = action

    def _set_view(self, view: str) -> None:
        """Hiding more is instant; revealing more mid-session asks and counts as a peek."""
        snap = self.snapshot
        current = self.prefs.focus_view()
        reveals = FOCUS_VIEWS.index(view) > FOCUS_VIEWS.index(current)
        if reveals and snap is not None and snap.session is not None and not self._may_reveal(snap.session.id, VIEW_QUESTION):
            self.view_actions[current].setChecked(True)
            return
        self.prefs.set_focus_view(view)
        self.refresh()

    def _may_reveal(self, session_id: int, question: str) -> bool:
        """Asks, then records the peek. False if you said no, the session has meanwhile ended, or the
        peek could not be recorded (the question promised the summary would note it)."""
        if not self.confirm_peek(question):
            return False
        now = datetime.now()
        active = self.sessions.active(now)
        if active is None or active.id != session_id:
            return False
        try:
            self.sessions.add_peek(session_id, now)
        except sqlite3.Error:
            log.warning("peek not recorded: database busy")
            self.tray.showMessage("Not shown", "Watchdog's database is busy. Try again.",
                                  QSystemTrayIcon.Warning, 4000)
            return False
        return True

    def _privacy(self, snap: Snapshot) -> str | None:
        """What to hide in Held and History right now: None outside a session, when you chose
        Everything, or during a peek."""
        if snap.session is None:
            return None
        view = self.prefs.focus_view()
        peeking = (self.peek_session == snap.session.id and self.peek_until is not None
                   and datetime.now() < self.peek_until)
        return None if view == "everything" or peeking else view

    def peek(self) -> None:
        snap = self.snapshot
        if snap is None or snap.session is None or not self._may_reveal(snap.session.id, PEEK_QUESTION):
            return
        self.peek_until, self.peek_session = datetime.now() + PEEK_FOR, snap.session.id
        self.refresh()

    @staticmethod
    def confirm_peek(question: str) -> bool:
        box = peek_box(question)
        box.exec()
        clicked = box.clickedButton()
        return clicked is not None and box.buttonRole(clicked) == QMessageBox.YesRole

    def edit_always(self) -> None:
        AlwaysDialog(self.prefs, self.book).exec()

    def refresh(self) -> None:
        try:
            self._refresh()
        except Exception:  # never let one bad poll kill the timer; the next one retries
            log.exception("refresh failed")

    def _refresh(self) -> None:
        now = datetime.now()
        snap = take_snapshot(self.store, self.sessions, self.status, now, self.sent)
        self.snapshot = snap
        self._pick_up_saved_pairings()
        self.tray.setIcon(dot_icon(ICON_COLOURS[snap.link.kind], ring=snap.session is not None))
        self.tray.setToolTip(tray_tooltip(snap, now))
        self.start_action.setEnabled(snap.session is None)
        self.end_action.setEnabled(snap.session is not None)
        self._show_group_context()  # before the windows fill: stray replies move to where they went
        privacy = self._privacy(snap)
        self.held.set_privacy(privacy)
        self.history.set_privacy(privacy)
        if self.held.isVisible():
            self.held.update_from(snap, now)
        if self.history.isVisible():
            self._refresh_history(now)
        self._show_breakthroughs(snap)
        if snap.summary_due and self.summary is None:
            self.show_summary(snap.summary_due)
        self._show_phone_health(snap.link)  # last: a database error here must not block the rest

    def _show_breakthroughs(self, snap: Snapshot) -> None:
        pending = self.decisions.unshown()
        if not pending:
            return
        show, quiet = split_unshown(pending, snap.session.id if snap.session else None)
        # Looked up now, not from the snapshot: the listener may have stored it a moment ago.
        by_id = self.store.by_ids(d.notification_id for d in show)
        # Marked first: if the database is busy this raises before any beep, and the next poll retries.
        self.decisions.mark_shown([d.notification_id for d in (*show, *quiet)], iso(datetime.now()))
        self.breakthrough.add([Breakthrough(d, by_id.get(d.notification_id)) for d in show])

    def _show_phone_health(self, link: LinkView) -> None:
        refusals = self.health.read()
        text = stuck_text(refusals, link)
        for window in (self.held, self.history):
            window.reply.set_warning(text)
        if text and not self.stuck_warned:
            self.stuck_warned = True
            self.tray.showMessage("Sending is off", text, QSystemTrayIcon.Warning, 10000)
        elif self.stuck_warned and refusals is None:  # only a real answer ends it, not the phone leaving
            self.stuck_warned = False
            self.tray.showMessage("Sending works again", "The iPhone is answering for messages.",
                                  QSystemTrayIcon.Information, 4000)

    def _note_send(self, error: str | None, link: LinkView) -> None:
        """What a send showed about the iPhone's messages service: None means it answered.
        A refusal while notifications are down says nothing new (the phone is just away)."""
        try:
            if error is None:
                self.health.answered()
            elif is_refusal(error) and link.kind == "flowing":
                self.health.refused(datetime.now(), link.since)
        except sqlite3.Error:
            log.warning("phone health not saved")

    def _stuck_now(self, link: LinkView) -> bool:
        try:
            return stuck_text(self.health.read(), link) is not None
        except sqlite3.Error:
            return False

    def _link_now(self) -> LinkView:
        try:
            return link_view(self.status.read(), datetime.now())
        except sqlite3.Error:
            return LinkView("listener-off", None)

    def _clicked(self, reason) -> None:
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self.show_held()  # the main window has the start button; a click never opens a dialog

    @staticmethod
    def _bring_up(window) -> None:
        """Show a window, back from minimized if need be, keeping it maximized if it was."""
        window.setWindowState(window.windowState() & ~Qt.WindowMinimized)
        window.show()
        window.raise_()
        window.activateWindow()

    def start_session(self) -> None:
        if self.starting:
            return
        self.starting = True
        try:
            dialog = StartDialog()
            if not dialog.exec():
                return
            session = self.sessions.start(dialog.result_sentence(), dialog.planned_end, datetime.now())
        finally:
            self.starting = False
        self.tray.showMessage("Focus session started",
                              f"Until {clock(session.planned_end)}. Messages will wait here.",
                              QSystemTrayIcon.Information, 4000)
        self.refresh()

    def end_session(self) -> None:
        if self.snapshot and self.snapshot.session:
            self.sessions.end(self.snapshot.session.id, datetime.now())
            self.refresh()

    def show_held(self) -> None:
        if self.snapshot:
            self.held.update_from(self.snapshot, datetime.now())
        self._bring_up(self.held)

    def _history_range(self, now: datetime) -> tuple[str, str]:
        return iso(now - timedelta(days=HISTORY_DAYS)), iso(now)

    def _refresh_history(self, now: datetime) -> None:
        start, end = self._history_range(now)
        items = self.store.between(start, end)
        name_for = self.book.only_name_for_number if self.book is not None else None
        extra = inbox_only(self.inbox.between(start, end), items, self.sources.by_id(), name_for)
        gaps = self.coverage.gaps(datetime.fromisoformat(start), now, now)
        self.history.update_from(items, self.sent.between(start, end), now, extra, gaps)

    def show_history(self) -> None:
        self._refresh_history(datetime.now())
        self._bring_up(self.history)

    def _pick_up_saved_pairings(self) -> None:
        """Pairings saved by the listener (or by us), matched to their own notification only."""
        saved = self.sources.by_id()
        if len(saved) != self.sources_seen:
            self.sources_seen = len(saved)
            for window in (self.held, self.history):
                window.set_saved(saved)

    def _contacts_ready(self, book) -> None:
        self.book = book
        for window in (self.held, self.history):
            window.set_contacts(book)

    def _contacts_failed(self, error: str) -> None:
        if self.book is None:  # keep an older book if a refresh fails
            note = f"Contacts not loaded: {error}. Try 'Reload contacts' in the tray menu."
            for window in (self.held, self.history):
                window.set_contacts(None, note)

    def compose(self) -> None:
        dialog = ComposeDialog(self.book or ContactBook([]))
        if dialog.exec() and dialog.recipient():
            name, number = dialog.recipient()
            self.send_text(name, number, dialog.text())

    def send_text(self, name: str, number: str, text: str, bar=None) -> None:
        if name.startswith(SENT_PREFIX):
            self.send_group(name[len(SENT_PREFIX):], text, bar)
            return
        try:
            sent_id = self.sent.add(name, number, text, iso(datetime.now()))
        except sqlite3.Error:
            log.exception("could not record a text before sending")
            if bar is not None:
                bar.restore(name, text)
            self.tray.showMessage("Text not sent", "Watchdog's database is busy. Try again.",
                                  QSystemTrayIcon.Warning, 6000)
            return
        self.jobs.send(sent_id, number, text)
        self.refresh()

    def _send_handle(self, sent_id: int, handle: str) -> None:
        """Remember the phone's id for this send; its sent/failed alert may already have arrived."""
        try:
            self.sent.set_handle(sent_id, handle)
        except sqlite3.Error:
            log.exception("could not record a send handle")

    def _send_finished(self, sent_id: int, status: str, error: str) -> None:
        try:
            self.sent.set_status(sent_id, status)
            if apply_outcomes(self.store.db):  # the phone's own alert is exact: it wins
                status = self.sent.get(sent_id).status
        except sqlite3.Error:
            log.exception("could not record a send result")
        link = self._link_now()
        if status in ("sent", "failed"):
            self._note_send(None if status == "sent" else error, link)
        if status == "sent" and not (self.snapshot and self.snapshot.session):
            sent = self.sent.get(sent_id)
            if sent and sent.name.startswith(SENT_PREFIX):  # only the text to yourself is confirmed
                self.tray.showMessage("Handed to your iPhone Shortcut",
                                      f"For {chat_label(sent.name[len(SENT_PREFIX):])}. Check the group got it.",
                                      QSystemTrayIcon.Information, 5000)
            else:
                self.tray.showMessage("Text sent", f"To {sent.name}" if sent else "", QSystemTrayIcon.Information, 3000)
        elif status == "failed":
            stuck = is_refusal(error) and link.kind == "flowing"
            if stuck and self._stuck_now(link):
                self.stuck_warned = True  # this toast already says what to do: no second one on refresh
            reason = SEND_REFUSED_TEXT if stuck else error or "The iPhone did not take it."
            self.tray.showMessage("Text not sent", reason, QSystemTrayIcon.Warning, 6000)
        elif status == "unknown":
            self.tray.showMessage("Not sure the text went out",
                                  (error[:1].upper() + error[1:] + ". " if error else "") +
                                  "Check Messages on your iPhone before sending it again.",
                                  QSystemTrayIcon.Warning, 8000)
        self.refresh()

    def _quitting(self) -> None:
        never, running = self.jobs.shutdown()
        for sent_id in never:
            self.sent.set_status(sent_id, "failed")
        if running is not None:
            self.sent.set_status(running, "unknown")

    def show_summary(self, session) -> None:
        self.held.hide()
        self.summary = SummaryDialog(session, held_in(self.store, session), self.sessions)
        # Marked only once closed, so a reboot or crash while it is open shows it again.
        self.summary.finished.connect(lambda _result, sid=session.id: self._summary_closed(sid))
        self.summary.show()
        self.summary.raise_()
        self.summary.activateWindow()

    def _summary_closed(self, session_id: int) -> None:
        self.sessions.mark_summary_shown(session_id)
        self.summary = None
        self._offer_always()

    def _offer_always(self) -> None:
        """At most one question per session: someone you keep saying should have got through."""
        try:
            found = Lessons(self.store).always_suggestion(AlwaysList(self.prefs.always()),
                                                          self.prefs.always_declined())
            if found is None:
                return
            name, count = found
            answer = self.ask_always(name, count)
            if answer is True:
                self.prefs.add_always(name)
            elif answer is False:  # only an explicit No; closing the box means "not now"
                self.prefs.decline_always(name)
        except sqlite3.Error:
            log.warning("always-list suggestion skipped: database busy")

    def ask_always(self, name: str, count: int) -> bool | None:
        return self.ask_yes_no(SUGGESTION_TITLE, suggestion_text(name, count))

    @staticmethod
    def ask_yes_no(title: str, text: str) -> bool | None:
        """True for Yes, False for No, None for Not now (also Esc, the X, or quitting)."""
        box = suggestion_box_with(title, text)
        box.exec()
        clicked = box.clickedButton()
        return {QMessageBox.YesRole: True, QMessageBox.NoRole: False}.get(box.buttonRole(clicked)) \
            if clicked else None


def setup_logging() -> None:
    """Errors only, and never message text: exceptions here come from Qt or SQLite."""
    handler = RotatingFileHandler(DATA_DIR / "window.log", maxBytes=500_000, backupCount=2, encoding="utf-8")
    logging.basicConfig(level=logging.INFO, handlers=[handler],
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    sys.excepthook = log_uncaught


def log_uncaught(kind, value, trace) -> None:
    if issubclass(kind, KeyboardInterrupt):  # Ctrl+C in the console: quit, do not log
        QApplication.quit()
        return
    log.error("uncaught", exc_info=(kind, value, trace))


def main() -> None:
    _mutex = claim_single_instance("WatchdogWindow", "Watchdog window")
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    setup_logging()
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)  # closing a window leaves the tray icon
    if not QSystemTrayIcon.isSystemTrayAvailable():
        raise SystemExit("No system tray available.")
    # Qt's loop hides Ctrl+C from Python; the 2-second refresh timer lets this handler run.
    signal.signal(signal.SIGINT, lambda *_: app.quit())
    if sys.stdout is not None:
        print("Watchdog window running. Stop it with Ctrl+C here or 'Quit window' in the tray menu.")
    with Store(str(DATABASE)) as store:
        _focus = FocusApp(app, store)
        sys.exit(app.exec())


if __name__ == "__main__":
    main()

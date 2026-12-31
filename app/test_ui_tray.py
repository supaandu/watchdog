"""Tray icon clicks and the 'iPhone stopped answering' warning in the window."""
import os
from datetime import datetime, timedelta

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication, QSystemTrayIcon  # noqa: E402

import focus_app  # noqa: E402
from contacts import ContactBook  # noqa: E402
from phone_health import SEND_REFUSED_TEXT, STUCK_TEXT, PhoneHealthStore  # noqa: E402
from status import StatusStore  # noqa: E402
from store import Store  # noqa: E402

REFUSAL = "the iPhone does not offer messages right now (is it connected, and is the switch on ...)"


@pytest.fixture(scope="module")
def qt_app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def running(qt_app, monkeypatch):
    for name in ("load_contacts", "load_inbox"):
        monkeypatch.setattr(focus_app.PhoneJobs, name, lambda self: None)
    with Store(":memory:") as store:
        window = focus_app.FocusApp(qt_app, store)
        toasts = []
        monkeypatch.setattr(window.tray, "showMessage", lambda title, text, *_: toasts.append((title, text)))
        try:
            yield store, window, toasts
        finally:
            for w in (window.held, window.history, window.breakthrough):
                w.close()
            window.timer.stop()
            window.contacts_timer.stop()
            window.tray.hide()


def flowing(store, ok=True, since_minutes=10):
    """Notifications flowing (or not) since a while ago, and the listener still writing."""
    status = StatusStore(store.db)
    status.write(ok, datetime.now() - timedelta(minutes=since_minutes))
    status.write(ok, datetime.now())


def link_since(store):
    return StatusStore(store.db).read().changed_at


def stuck(store):
    health = PhoneHealthStore(store.db)
    since = link_since(store) if StatusStore(store.db).read() else None
    health.refused(datetime.now() - timedelta(minutes=3), since)
    health.refused(datetime.now(), since)


# --- clicking the dot ---------------------------------------------------------

@pytest.mark.parametrize("reason", [QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick])
def test_clicking_the_dot_brings_back_the_main_window_without_a_session(running, monkeypatch, reason):
    _, window, _ = running
    monkeypatch.setattr(focus_app, "StartDialog", lambda: pytest.fail("a click should not open the start dialog"))
    window.held.close()
    window._clicked(reason)
    assert window.held.isVisible()


def test_clicking_the_dot_restores_a_minimized_main_window(running):
    _, window, _ = running
    window.held.showMinimized()
    window._clicked(QSystemTrayIcon.Trigger)
    assert window.held.isVisible() and not window.held.isMinimized()


def test_right_click_menu_is_left_alone(running):
    _, window, _ = running
    window.held.close()
    window._clicked(QSystemTrayIcon.Context)
    assert not window.held.isVisible()


# --- the stuck-phone warning -----------------------------------------------------

def warnings(window):
    return [w.reply.warning for w in (window.held, window.history)]


def test_stuck_phone_warns_once_and_shows_in_both_reply_boxes(running):
    store, window, toasts = running
    flowing(store)
    stuck(store)
    window._refresh()
    assert toasts == [("Sending is off", STUCK_TEXT)]
    for label in warnings(window):
        assert not label.isHidden() and label.text() == STUCK_TEXT
    window._refresh()
    window._refresh()
    assert len(toasts) == 1, "one warning per break, not every poll"


def test_warning_clears_when_the_phone_answers_again(running):
    store, window, toasts = running
    flowing(store)
    stuck(store)
    window._refresh()
    PhoneHealthStore(store.db).answered()
    window._refresh()
    assert toasts[-1][0] == "Sending works again"
    assert all(label.isHidden() for label in warnings(window))
    stuck(store)
    window._refresh()
    assert [t[0] for t in toasts].count("Sending is off") == 2, "a new break warns again"


def test_no_stuck_warning_when_notifications_are_down_too(running):
    store, window, toasts = running
    flowing(store, ok=False)
    stuck(store)
    window._refresh()
    assert not any(t[0] == "Sending is off" for t in toasts)
    assert all(label.isHidden() for label in warnings(window))


def test_a_refused_send_gives_the_fix_right_away_and_is_recorded(running):
    store, window, toasts = running
    flowing(store)
    sent_id = window.sent.add("Sam", "+15551234567", "hi", datetime.now().isoformat(timespec="seconds"))
    window._send_finished(sent_id, "failed", REFUSAL)
    assert toasts[-1] == ("Text not sent", SEND_REFUSED_TEXT)
    assert "Bluetooth off and on" in SEND_REFUSED_TEXT and "switches" in SEND_REFUSED_TEXT
    assert PhoneHealthStore(store.db).read() is not None


def test_a_refused_send_while_the_phone_is_away_keeps_the_plain_reason(running):
    store, window, toasts = running
    flowing(store, ok=False)
    sent_id = window.sent.add("Sam", "+15551234567", "hi", datetime.now().isoformat(timespec="seconds"))
    window._send_finished(sent_id, "failed", REFUSAL)
    assert toasts[-1] == ("Text not sent", REFUSAL)
    assert PhoneHealthStore(store.db).read() is None, "while the phone is away a refusal says nothing new"


def test_other_send_errors_are_not_counted_as_stuck(running):
    store, window, _ = running
    flowing(store)
    sent_id = window.sent.add("Sam", "+15551234567", "hi", datetime.now().isoformat(timespec="seconds"))
    window._send_finished(sent_id, "failed", "the phone stopped replying")
    assert PhoneHealthStore(store.db).read() is None


def test_successful_send_clears_the_stuck_state(running):
    store, window, _ = running
    flowing(store)
    stuck(store)
    sent_id = window.sent.add("Sam", "+15551234567", "hi", datetime.now().isoformat(timespec="seconds"))
    window._send_finished(sent_id, "sent", "")
    assert PhoneHealthStore(store.db).read() is None


def test_contacts_results_never_touch_the_messages_state(running):
    """Contacts are a separate iPhone service: they can work while messages are refused."""
    store, window, toasts = running
    flowing(store)
    stuck(store)
    window._refresh()
    window._contacts_ready(ContactBook([]))
    window._refresh()
    assert PhoneHealthStore(store.db).read() is not None
    assert not any(t[0] == "Sending works again" for t in toasts)
    PhoneHealthStore(store.db).answered()
    flowing(store)
    window._contacts_failed("the iPhone does not offer contacts right now (is it connected, ...)")
    assert PhoneHealthStore(store.db).read() is None


def test_refusals_from_before_a_reconnect_do_not_warn(running):
    """Old rows (e.g. from yesterday, or before the user toggled Bluetooth) never warn."""
    store, window, toasts = running
    flowing(store, since_minutes=30)
    stuck(store)
    flowing(store, ok=False, since_minutes=1)  # the user toggles Bluetooth...
    flowing(store, ok=True, since_minutes=0)   # ...and notifications come back
    window._refresh()
    assert not any(t[0] == "Sending is off" for t in toasts)
    assert all(label.isHidden() for label in warnings(window))


def test_one_failed_send_that_confirms_the_break_gives_one_toast(running):
    store, window, toasts = running
    flowing(store)
    PhoneHealthStore(store.db).refused(datetime.now() - timedelta(minutes=3), link_since(store))
    sent_id = window.sent.add("Sam", "+15551234567", "hi", datetime.now().isoformat(timespec="seconds"))
    window._send_finished(sent_id, "failed", REFUSAL)
    assert [t[0] for t in toasts] == ["Text not sent"]
    assert all(label.text() == STUCK_TEXT for label in warnings(window))


def test_a_database_error_still_reports_the_failed_send(running, monkeypatch):
    import sqlite3
    store, window, toasts = running

    def locked(*_args):
        raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(window.status, "read", locked)
    sent_id = window.sent.add("Sam", "+15551234567", "hi", datetime.now().isoformat(timespec="seconds"))
    window._send_finished(sent_id, "failed", REFUSAL)
    assert toasts and toasts[-1][0] == "Text not sent"


def test_clicking_the_dot_keeps_a_maximized_window_maximized(running):
    _, window, _ = running
    window.held.showMaximized()
    window.held.showMinimized()
    window.held.setWindowState(window.held.windowState() | Qt.WindowMaximized)
    window._clicked(QSystemTrayIcon.Trigger)
    assert window.held.isMaximized() and not window.held.isMinimized()


def test_history_comes_back_from_minimized(running):
    _, window, _ = running
    window.show_history()
    window.history.showMinimized()
    window.show_history()
    assert window.history.isVisible() and not window.history.isMinimized()


# --- suggesting an always person after the summary ---------------------------------

def wanted_three_times(store, name="Mom"):
    from decisions import Decision, DecisionStore
    from records import Notification
    from sessions import SessionStore
    now = datetime.now()
    session = SessionStore(store.db).start("studying", now - timedelta(minutes=5), now - timedelta(minutes=60))
    for i in range(3):
        at = now - timedelta(minutes=50 - i)
        note = Notification(connection=1, uid=900 + i, app="com.apple.MobileSMS", title=name, subtitle="",
                            message=f"m{i}", posted_at=at.isoformat(), received_at=at.isoformat(timespec="seconds"),
                            silent=False, pre_existing=False)
        store.save(note)
        nid = store.db.execute("SELECT id FROM notifications WHERE fingerprint = ?", (note.fingerprint,)).fetchone()[0]
        DecisionStore(store.db).save(Decision(nid, session.id, at.isoformat(), "", "no", "", False))
        SessionStore(store.db).set_feedback(session.id, nid, True, now)
    return session


def test_after_the_summary_it_offers_to_always_let_someone_through(running):
    store, window, _ = running
    session = wanted_three_times(store)
    asked = []
    window.ask_yes_no = lambda title, text: asked.append(text) or True
    window._summary_closed(session.id)
    assert len(asked) == 1 and "Mom" in asked[0] and "3" in asked[0]
    assert window.prefs.always() == ("Mom",)
    window._summary_closed(session.id)
    assert len(asked) == 1, "already on the list: not asked again"


def test_saying_no_is_remembered(running):
    store, window, _ = running
    session = wanted_three_times(store)
    asked = []
    window.ask_yes_no = lambda title, text: asked.append(text) or False
    window._summary_closed(session.id)
    window._summary_closed(session.id)
    assert len(asked) == 1 and window.prefs.always() == ()
    assert window.prefs.always_declined() == ("Mom",)


def test_nothing_to_suggest_asks_nothing(running):
    from sessions import SessionStore
    store, window, _ = running
    now = datetime.now()
    session = SessionStore(store.db).start("studying", now, now - timedelta(minutes=30))
    window.ask_yes_no = lambda *_: pytest.fail("nothing to ask")
    window._summary_closed(session.id)


def test_closing_the_question_is_not_now_not_no(running):
    store, window, _ = running
    session = wanted_three_times(store)
    asked = []
    window.ask_yes_no = lambda title, text: asked.append(text) or None  # Esc, the X, or quitting
    window._summary_closed(session.id)
    window._summary_closed(session.id)
    assert len(asked) == 2, "asked again next time"
    assert window.prefs.always_declined() == () and window.prefs.always() == ()


def test_the_question_box_shows_names_as_plain_text_and_stays_on_top(qt_app):
    box = focus_app.suggestion_box("<b>Mom</b>", 3)
    assert box.textFormat() == Qt.PlainText
    assert "<b>Mom</b>" in box.text()
    assert box.windowFlags() & Qt.WindowStaysOnTopHint
    labels = sorted(button.text().replace("&", "") for button in box.buttons())
    assert labels == ["No", "Not now", "Yes"]
    assert box.escapeButton().text().replace("&", "") == "Not now"
    assert box.defaultButton() is box.escapeButton()
    box.deleteLater()


@pytest.mark.parametrize("button, expected", [("Yes", True), ("No", False), ("Not now", None), ("Esc", None)])
def test_real_question_box_answers(qt_app, monkeypatch, button, expected):
    from PySide6.QtCore import QTimer
    made = []
    real = focus_app.suggestion_box_with

    def tracked(title, text):
        box = real(title, text)
        made.append(box)
        return box
    monkeypatch.setattr(focus_app, "suggestion_box_with", tracked)

    def press():
        box = made[0]
        if button == "Esc":
            box.reject()
        else:
            next(b for b in box.buttons() if b.text().replace("&", "") == button).click()
    QTimer.singleShot(0, press)
    assert focus_app.FocusApp.ask_yes_no("t", "x") is expected

"""During a focus session, Held messages and History hide message text (your setting), with Peek anyway."""
import os
from datetime import datetime, timedelta

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication, QListWidget, QTreeWidget  # noqa: E402

import focus_app  # noqa: E402
from prefs import FOCUS_VIEWS, PrefStore  # noqa: E402
from records import Notification  # noqa: E402
from sessions import SessionStore  # noqa: E402
from status import StatusStore  # noqa: E402
from store import Store  # noqa: E402

SECRET = "the secret plan for tonight"


@pytest.fixture(scope="module")
def qt_app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def running(qt_app, monkeypatch):
    for name in ("load_contacts", "load_inbox"):
        monkeypatch.setattr(focus_app.PhoneJobs, name, lambda self: None)
    with Store(":memory:") as store:
        window = focus_app.FocusApp(qt_app, store)
        monkeypatch.setattr(window.tray, "showMessage", lambda *_: None)
        try:
            yield store, window
        finally:
            for w in (window.held, window.history, window.breakthrough):
                w.close()
            if window.summary is not None:
                window.summary.close()
            window.timer.stop()
            window.contacts_timer.stop()
            window.tray.hide()


_uid = iter(range(1, 10_000))


def text_from(store, title="Riley", message=SECRET, app="com.apple.MobileSMS", minutes_ago=1):
    at = datetime.now() - timedelta(minutes=minutes_ago)
    store.save(Notification(connection=1, uid=next(_uid), app=app, title=title, subtitle="", message=message,
                            posted_at=at.isoformat(), received_at=at.isoformat(timespec="seconds"),
                            silent=False, pre_existing=False))


def in_session(store):
    StatusStore(store.db).write(True, datetime.now())
    now = datetime.now()
    return SessionStore(store.db).start("studying", now + timedelta(minutes=30), now - timedelta(minutes=10))


def shown_text(widget) -> str:
    """Everything the window shows in its trees, lists and labels."""
    parts = []
    for tree in widget.findChildren(QTreeWidget):
        stack = [tree.topLevelItem(i) for i in range(tree.topLevelItemCount())]
        while stack:
            item = stack.pop()
            parts += [item.text(0), item.text(1)]
            stack += [item.child(i) for i in range(item.childCount())]
    for lst in widget.findChildren(QListWidget):
        parts += [lst.item(i).text() for i in range(lst.count())]
    from PySide6.QtWidgets import QLabel
    parts += [label.text() for label in widget.findChildren(QLabel)]
    return "\n".join(parts)


def open_all(window):
    window._refresh()
    window.show_held()
    window.show_history()
    window._refresh()


# --- the setting -------------------------------------------------------------

def test_names_only_is_the_default_and_the_setting_is_kept(running):
    store, _ = running
    prefs = PrefStore(store.db)
    assert prefs.focus_view() == "names"
    for view in FOCUS_VIEWS:
        prefs.set_focus_view(view)
        assert prefs.focus_view() == view
    with pytest.raises(ValueError):
        prefs.set_focus_view("sometimes")


def test_tray_menu_offers_the_three_choices(running):
    _, window = running
    assert set(window.view_actions) == set(FOCUS_VIEWS)
    window.view_actions["counts"].trigger()
    assert window.prefs.focus_view() == "counts"


# --- what the windows show ------------------------------------------------------

def test_names_only_shows_who_but_never_what(running):
    store, window = running
    in_session(store)
    text_from(store)
    open_all(window)
    for w in (window.held, window.history):
        shown = shown_text(w)
        assert SECRET not in shown
        assert "Riley" in shown
        assert not w.peek_button.isHidden()


def test_counts_only_shows_neither_names_nor_text(running):
    store, window = running
    window.prefs.set_focus_view("counts")
    in_session(store)
    text_from(store)
    open_all(window)
    for w in (window.held, window.history):
        shown = shown_text(w)
        assert SECRET not in shown and "Riley" not in shown
    assert "1 held" in shown_text(window.held)


def test_everything_shows_it_all(running):
    store, window = running
    window.prefs.set_focus_view("everything")
    in_session(store)
    text_from(store)
    open_all(window)
    assert SECRET in shown_text(window.held)
    assert window.held.peek_button.isHidden()


def test_outside_a_session_nothing_is_hidden(running):
    store, window = running
    text_from(store)
    open_all(window)
    assert SECRET in shown_text(window.history)
    assert window.history.peek_button.isHidden()


def test_other_apps_text_is_hidden_too(running):
    store, window = running
    in_session(store)
    text_from(store, title="Uber Eats", message="your secret order", app="com.ubercab.UberEats")
    open_all(window)
    assert "your secret order" not in shown_text(window.held)


# --- peeking ------------------------------------------------------------------------

def test_peek_after_confirming_shows_everything_and_is_counted(running):
    store, window = running
    session = in_session(store)
    text_from(store)
    open_all(window)
    window.confirm_peek = lambda *_: True
    window.peek()
    assert SECRET in shown_text(window.held) and SECRET in shown_text(window.history)
    assert SessionStore(store.db).peeks(session.id) == 1


def test_saying_no_to_the_peek_keeps_it_hidden(running):
    store, window = running
    session = in_session(store)
    text_from(store)
    open_all(window)
    window.confirm_peek = lambda *_: False
    window.peek()
    assert SECRET not in shown_text(window.held)
    assert SessionStore(store.db).peeks(session.id) == 0


def test_a_peek_hides_again_after_a_few_minutes(running):
    store, window = running
    in_session(store)
    text_from(store)
    open_all(window)
    window.confirm_peek = lambda *_: True
    window.peek()
    window.peek_until = datetime.now() - timedelta(seconds=1)
    window._refresh()
    assert SECRET not in shown_text(window.held)


def test_a_peek_does_not_carry_into_the_next_session(running):
    store, window = running
    first = in_session(store)
    window._refresh()
    window.confirm_peek = lambda *_: True
    window.peek()
    SessionStore(store.db).end(first.id, datetime.now())
    in_session(store)
    text_from(store)
    open_all(window)
    assert SECRET not in shown_text(window.held)


def test_the_summary_mentions_peeks(running):
    store, window = running
    session = in_session(store)
    text_from(store)
    window._refresh()
    window.confirm_peek = lambda *_: True
    window.peek()
    window.peek()
    SessionStore(store.db).end(session.id, datetime.now())
    window.show_summary(SessionStore(store.db).get(session.id))
    assert "peeked 2 times" in shown_text(window.summary)


def test_the_peek_question_is_plain_text_with_no_as_default(qt_app):
    from PySide6.QtCore import Qt
    box = focus_app.peek_box(focus_app.PEEK_QUESTION)
    assert box.textFormat() == Qt.PlainText
    assert box.defaultButton().text().replace("&", "") == "No"
    box.deleteLater()


# --- review fixes ---------------------------------------------------------------------

def test_hiding_clears_both_windows_at_once_even_if_the_next_refresh_fails(running, monkeypatch):
    store, window = running
    in_session(store)
    text_from(store)
    window.prefs.set_focus_view("everything")
    open_all(window)
    assert SECRET in shown_text(window.history)
    window.prefs.set_focus_view("names")

    def broken(*_args):
        raise RuntimeError("database is busy")
    monkeypatch.setattr(window, "_refresh_history", broken)
    monkeypatch.setattr(window.held, "update_from", broken)
    window.refresh()  # logs the failure, as the timer would
    assert SECRET not in shown_text(window.history)
    assert SECRET not in shown_text(window.held)


def test_switching_to_everything_mid_session_asks_and_counts_as_a_peek(running):
    store, window = running
    session = in_session(store)
    text_from(store)
    open_all(window)
    window.confirm_peek = lambda *_: False
    window.view_actions["everything"].trigger()
    assert window.prefs.focus_view() == "names" and window.view_actions["names"].isChecked()
    assert SECRET not in shown_text(window.held)
    window.confirm_peek = lambda *_: True
    window.view_actions["everything"].trigger()
    assert window.prefs.focus_view() == "everything"
    assert SessionStore(store.db).peeks(session.id) == 1


def test_switching_to_a_stricter_view_needs_no_question(running):
    store, window = running
    in_session(store)
    window._refresh()
    window.confirm_peek = lambda *_: pytest.fail("hiding more never asks")
    window.view_actions["counts"].trigger()
    assert window.prefs.focus_view() == "counts"


def test_changing_the_view_outside_a_session_needs_no_question(running):
    _, window = running
    window._refresh()
    window.confirm_peek = lambda *_: pytest.fail("no session, nothing to reveal")
    window.view_actions["everything"].trigger()
    assert window.prefs.focus_view() == "everything"


def test_counts_only_ignores_people_you_only_texted(running):
    store, window = running
    window.prefs.set_focus_view("counts")
    in_session(store)
    window.sent.add("Sam", "+15551234567", "hi", datetime.now().isoformat(timespec="seconds"))
    text_from(store)
    open_all(window)
    shown = shown_text(window.held)
    assert "1 message from 1 person" in shown and "Sam" not in shown and "hi" not in shown.split()


def test_names_only_never_shows_your_own_sent_text(running):
    store, window = running
    in_session(store)
    window.sent.add("Sam", "+15551234567", "my private reply", datetime.now().isoformat(timespec="seconds"))
    text_from(store)
    open_all(window)
    for w in (window.held, window.history):
        assert "my private reply" not in shown_text(w)


def test_selecting_a_person_while_hidden_shows_no_text(running):
    store, window = running
    in_session(store)
    text_from(store)
    open_all(window)
    window.history.conversations.setCurrentRow(0)
    window.held.tree.setCurrentItem(window.held.tree.topLevelItem(0))
    for w in (window.held, window.history):
        assert SECRET not in shown_text(w)
    assert window.history.messages.count() == 0


def test_a_peek_confirmed_after_the_session_ended_reveals_nothing(running):
    store, window = running
    session = in_session(store)
    text_from(store)
    open_all(window)

    def end_then_yes(*_):
        SessionStore(store.db).end(session.id, datetime.now())
        return True
    window.confirm_peek = end_then_yes
    window.peek()
    assert SessionStore(store.db).peeks(session.id) == 0 and window.peek_until is None


def test_a_peek_that_cannot_be_recorded_reveals_nothing(running, monkeypatch):
    import sqlite3
    store, window = running
    in_session(store)
    text_from(store)
    open_all(window)

    def locked(*_args):
        raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(window.sessions, "add_peek", locked)
    window.confirm_peek = lambda *_: True
    window.peek()
    window._refresh()
    assert SECRET not in shown_text(window.held)


def test_view_change_question_says_rest_of_session_and_peek_says_five_minutes(running):
    store, window = running
    in_session(store)
    window._refresh()
    asked = []
    window.confirm_peek = lambda question: asked.append(question) or False
    window.view_actions["everything"].trigger()
    window.peek()
    assert "rest of this session" in asked[0] and "5 minutes" in asked[1]


def test_your_selection_survives_a_peek(running):
    store, window = running
    in_session(store)
    text_from(store)
    open_all(window)
    window.history.conversations.setCurrentRow(0)
    window.held.tree.setCurrentItem(window.held.tree.topLevelItem(0))
    before = window.history.reply.status.text()
    window.confirm_peek = lambda *_: True
    window.peek()
    assert window.history.conversations.currentItem().data(Qt.UserRole) == "Riley"
    assert window.held.tree.currentItem().data(0, Qt.UserRole + 1) == "Riley"
    assert window.history.reply.status.text() == before

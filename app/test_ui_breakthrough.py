"""The breakthrough pop-up, the always-list editor, and the whole path from listener decision to pop-up."""
import asyncio
import os
from datetime import datetime, timedelta

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel, QPushButton  # noqa: E402

import focus_app  # noqa: E402
from contacts import ContactBook  # noqa: E402
from decisions import AI_NO, AI_YES, Decision, DecisionStore  # noqa: E402
from pbap import Contact  # noqa: E402
from prefs import PrefStore  # noqa: E402
from records import Notification  # noqa: E402
from sessions import SessionStore  # noqa: E402
from store import Store  # noqa: E402
from triage import Triage  # noqa: E402
from ui_breakthrough import MAX_ROWS, Breakthrough, BreakthroughWindow, reason_text, split_unshown  # noqa: E402
from ui_prefs import AlwaysDialog  # noqa: E402


@pytest.fixture(scope="module")
def qt_app():
    return QApplication.instance() or QApplication([])


def decision(nid=1, session=1, rule="", ai="", why="", final=True) -> Decision:
    return Decision(nid, session, "2026-12-24T10:00:00", rule, ai, why, final)


def stored(store, at, app="com.apple.MobileSMS", title="Sam", message="hi", uid=[0]):
    uid[0] += 1
    note = Notification(connection=1, uid=uid[0], app=app, title=title, subtitle="", message=message,
                        posted_at=at.isoformat(timespec="seconds"), received_at=at.isoformat(timespec="seconds"),
                        silent=False, pre_existing=False)
    store.save(note)
    nid = store.db.execute("SELECT id FROM notifications WHERE fingerprint = ?", (note.fingerprint,)).fetchone()[0]
    return next(i for i in store.recent(50) if i.id == nid)


def labels(widget) -> str:
    return " | ".join(label.text() for label in widget.findChildren(QLabel))


# --- pure helpers --------------------------------------------------------

def test_reason_text():
    assert reason_text(decision(rule="call")) == "Phone call"
    assert reason_text(decision(rule="always")) == "On your always list"
    assert reason_text(decision(rule="urgent")) == "Urgent wording"
    assert reason_text(decision(ai=AI_YES, why="dinner moved")) == "AI: dinner moved"
    assert reason_text(decision(ai=AI_YES)) == "AI thought this can't wait"
    assert reason_text(decision(rule="call", ai=AI_YES, why="x")) == "Phone call"  # the rule is the reason


def test_split_unshown_keeps_only_the_running_session():
    now_session, old = decision(nid=1, session=5), decision(nid=2, session=4)
    assert split_unshown([now_session, old], 5) == ([now_session], [old])
    assert split_unshown([now_session, old], None) == ([], [now_session, old])


# --- the pop-up ----------------------------------------------------------

def test_popup_shows_message_reason_and_beeps_once(qt_app):
    beeps = []
    with Store(":memory:") as store:
        item = stored(store, datetime(2026, 12, 24, 10, 0), message="dinner moved to 6")
        window = BreakthroughWindow(beep=lambda: beeps.append(1))
        window.add([Breakthrough(decision(nid=item.id, ai=AI_YES, why="plans changed"), item)])
        try:
            assert window.isVisible() and beeps == [1]
            text = labels(window)
            assert "dinner moved to 6" in text and "AI: plans changed" in text and "Sam" in text
        finally:
            window.close()


def test_adding_nothing_neither_beeps_nor_shows(qt_app):
    beeps = []
    window = BreakthroughWindow(beep=lambda: beeps.append(1))
    window.add([])
    assert beeps == [] and not window.isVisible()


def test_popup_keeps_only_the_latest_rows_and_clears_on_close(qt_app):
    window = BreakthroughWindow(beep=lambda: None)
    window.add([Breakthrough(decision(nid=n, rule="call"), None) for n in range(MAX_ROWS + 3)])
    assert len(window.entries) == MAX_ROWS
    assert window.entries[-1].decision.notification_id == MAX_ROWS + 2
    window.close()
    assert window.entries == []


def test_sender_name_is_not_treated_as_html(qt_app):
    with Store(":memory:") as store:
        item = stored(store, datetime(2026, 12, 24, 10, 0), title="<b>Sam</b>")
        window = BreakthroughWindow(beep=lambda: None)
        window.add([Breakthrough(decision(nid=item.id, rule="urgent"), item)])
        assert "<b>Sam</b>" in labels(window)  # shown literally
        window.close()


def test_shouldnt_have_interrupted_reports_once(qt_app):
    window = BreakthroughWindow(beep=lambda: None)
    reports = []
    window.not_worth_it.connect(lambda sid, nid: reports.append((sid, nid)))
    window.add([Breakthrough(decision(nid=9, session=3, rule="urgent"), None)])
    button = next(b for b in window.findChildren(QPushButton) if b.text() == "Shouldn't have interrupted")
    button.click()
    assert reports == [(3, 9)] and not button.isEnabled() and button.text() == "Noted"
    window.close()


def test_open_held_button(qt_app):
    window = BreakthroughWindow(beep=lambda: None)
    opened = []
    window.open_held.connect(lambda: opened.append(1))
    window.add([Breakthrough(decision(rule="call"), None)])
    next(b for b in window.findChildren(QPushButton) if b.text() == "Open held messages").click()
    assert opened == [1] and not window.isVisible()


# --- always list editor --------------------------------------------------

def test_always_dialog_adds_removes_and_saves(qt_app):
    with Store(":memory:") as store:
        prefs = PrefStore(store.db)
        prefs.set_always(["Dad"])
        book = ContactBook([Contact("Mom", ("555 111 2222",)), Contact("Robin Vale", ("555 333 4444",))])
        dialog = AlwaysDialog(prefs, book)
        assert dialog.current() == ["Dad"]
        assert dialog.entry.completer() is not None
        for name in ("  Mom ", "mom", ""):
            dialog.entry.setText(name)
            dialog.add_name()
        assert dialog.current() == ["Dad", "Mom"]  # trimmed, no repeat in another case, blanks ignored
        dialog.names.setCurrentRow(0)
        dialog.remove_selected()
        dialog.save()
        assert prefs.always() == ("Mom",)


def test_always_dialog_without_contacts(qt_app):
    with Store(":memory:") as store:
        dialog = AlwaysDialog(PrefStore(store.db), None)
        assert dialog.entry.completer() is None
        dialog.entry.setText("Mom")
        dialog.add_name()
        dialog.save()
        assert PrefStore(store.db).always() == ("Mom",)


# --- end to end: listener decides, window pops up ------------------------

@pytest.fixture
def running(qt_app, monkeypatch):
    for name in ("load_contacts", "load_inbox"):
        monkeypatch.setattr(focus_app.PhoneJobs, name, lambda self: None)
    with Store(":memory:") as store:
        window = focus_app.FocusApp(qt_app, store)
        beeps = []
        window.breakthrough.beep = lambda: beeps.append(1)
        try:
            yield store, window, beeps
        finally:
            window.breakthrough.close()
            window.timer.stop()
            window.contacts_timer.stop()
            window.tray.hide()


def test_call_during_session_pops_up_once(running):
    store, window, beeps = running
    now = datetime.now()
    session = SessionStore(store.db).start("studying", now + timedelta(minutes=30), now - timedelta(minutes=1))
    call = stored(store, now - timedelta(seconds=5), app="com.apple.mobilephone", title="Mom", message="Missed Call")
    text = stored(store, now - timedelta(seconds=4), message="lol")
    asyncio.run(Triage(store, judge=None).step())
    window._refresh()
    assert window.breakthrough.isVisible() and beeps == [1]
    assert [e.decision.notification_id for e in window.breakthrough.entries] == [call.id]
    window._refresh()
    assert beeps == [1], "a shown breakthrough never pops up again"
    assert DecisionStore(store.db).get(text.id).final is False
    reports = SessionStore(store.db).feedback(session.id)
    assert reports == {}


def test_shouldnt_have_interrupted_is_saved_as_session_feedback(running):
    store, window, _ = running
    now = datetime.now()
    session = SessionStore(store.db).start("studying", now + timedelta(minutes=30), now - timedelta(minutes=1))
    item = stored(store, now - timedelta(seconds=5), message="emergency, no wait, wrong chat")
    asyncio.run(Triage(store, judge=None).step())
    window._refresh()
    next(b for b in window.breakthrough.findChildren(QPushButton) if b.text() == "Shouldn't have interrupted").click()
    assert SessionStore(store.db).feedback(session.id) == {item.id: False}


def test_late_answer_from_an_ended_session_never_pops_up(running):
    store, window, beeps = running
    DecisionStore(store.db).save(decision(nid=1, session=99, ai=AI_YES, why="late"))
    window._refresh()
    assert beeps == [] and DecisionStore(store.db).unshown() == []


def test_ai_menu_switches_mode(running):
    store, window, _ = running
    assert window.ai_actions["live"].isChecked()
    window.ai_actions["shadow"].trigger()
    assert PrefStore(store.db).ai_mode() == "shadow"
    assert not window.ai_actions["live"].isChecked()
    window.ai_actions["off"].trigger()
    assert PrefStore(store.db).ai_mode() == "off"


def test_held_message_that_the_ai_declined_does_not_pop_up(running):
    store, window, beeps = running
    DecisionStore(store.db).save(decision(nid=1, session=1, ai=AI_NO, final=False))
    window._refresh()
    assert beeps == []


def test_html_in_messages_never_renders(qt_app, tmp_path):
    """Message text is written by strangers: an <img> must not load, a <a> must not become a link."""
    from PySide6.QtCore import Qt
    with Store(":memory:") as store:
        attack = f'<img src="{(tmp_path / "x.png").as_posix()}"><a href="https://evil">tap</a>'
        item = stored(store, datetime(2026, 12, 24, 10, 0), title="<i>Mom</i>", message=attack)
        window = BreakthroughWindow(beep=lambda: None)
        window.add([Breakthrough(decision(nid=item.id, ai=AI_YES, why="<b>urgent</b>"), item)])
        try:
            found = window.findChildren(QLabel)
            assert found and all(label.textFormat() == Qt.PlainText for label in found)
            assert any(attack in label.text() for label in found)
        finally:
            window.close()


def test_minimized_popup_comes_back_for_the_next_breakthrough(qt_app):
    window = BreakthroughWindow(beep=lambda: None)
    window.add([Breakthrough(decision(nid=1, rule="call"), None)])
    window.showMinimized()
    window.add([Breakthrough(decision(nid=2, rule="call"), None)])
    assert not window.isMinimized() and window.isVisible()
    window.close()


def test_overflow_says_how_many_are_not_listed(qt_app):
    window = BreakthroughWindow(beep=lambda: None)
    window.add([Breakthrough(decision(nid=n, rule="call"), None) for n in range(MAX_ROWS + 2)])
    assert "and 2 earlier, in Held messages" in labels(window)
    window.close()
    window.add([Breakthrough(decision(nid=50, rule="call"), None)])
    assert "earlier" not in labels(window)  # the count starts over after closing
    window.close()


def test_notification_stored_after_the_snapshot_still_shows_its_text(running):
    """The listener can store a notification and its decision between the window's two reads."""
    store, window, _ = running
    now = datetime.now()
    SessionStore(store.db).start("studying", now + timedelta(minutes=30), now - timedelta(minutes=1))
    window._refresh()
    stale = window.snapshot  # taken before the notification below existed
    item = stored(store, now - timedelta(seconds=2), app="com.apple.mobilephone", title="Mom",
                  message="Incoming call")
    asyncio.run(Triage(store, judge=None).step())
    window._show_breakthroughs(stale)
    assert [e.item.id if e.item else None for e in window.breakthrough.entries] == [item.id]


def test_busy_database_does_not_beep_twice(running, monkeypatch):
    store, window, beeps = running
    now = datetime.now()
    SessionStore(store.db).start("studying", now + timedelta(minutes=30), now - timedelta(minutes=1))
    stored(store, now - timedelta(seconds=2), app="com.apple.mobilephone")
    asyncio.run(Triage(store, judge=None).step())
    real = window.decisions.mark_shown

    def busy(*_a, **_k):
        raise __import__("sqlite3").OperationalError("database is locked")
    monkeypatch.setattr(window.decisions, "mark_shown", busy)
    window.refresh()  # logged, not raised
    assert beeps == []
    monkeypatch.setattr(window.decisions, "mark_shown", real)
    window.refresh()
    window.refresh()
    assert beeps == [1]

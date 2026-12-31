from dataclasses import replace
from datetime import datetime, timedelta

from records import Notification
from sessions import SessionStore
from status import StatusStore
from store import Store
from ui_model import clock, friendly_app, minutes_left, summary_line, take_snapshot, tray_tooltip

NOW = datetime(2026, 12, 23, 14, 0, 0)
BASE = Notification(connection=1, uid=1, app="com.apple.MobileSMS", title="Sam", subtitle="",
                    message="hi", posted_at="2026-12-23T14:01:00", received_at="2026-12-23T14:01:03",
                    silent=False, pre_existing=False)


def test_snapshot_holds_only_notifications_since_the_session_started():
    with Store(":memory:") as store:
        sessions, status = SessionStore(store.db), StatusStore(store.db)
        store.save(replace(BASE, uid=1, message="before", received_at="2026-12-23T13:59:00"))
        sessions.start("studying", NOW + timedelta(minutes=50), NOW)
        store.save(replace(BASE, uid=2, message="during", received_at="2026-12-23T14:10:00"))
        status.write(flowing=True, now=NOW + timedelta(minutes=11))
        snap = take_snapshot(store, sessions, status, NOW + timedelta(minutes=11))
    assert [item.notification.message for item in snap.held] == ["during"]
    assert (snap.link.kind, snap.session.sentence, snap.summary_due) == ("flowing", "studying", None)


def test_snapshot_without_a_session_holds_nothing_and_flags_the_summary():
    with Store(":memory:") as store:
        sessions, status = SessionStore(store.db), StatusStore(store.db)
        sessions.start("studying", NOW + timedelta(minutes=25), NOW)
        snap = take_snapshot(store, sessions, status, NOW + timedelta(minutes=30))
    assert (snap.session, snap.held, snap.link.kind) == (None, (), "listener-off")
    assert snap.summary_due.sentence == "studying"


def test_formatting_helpers():
    assert clock("2026-12-23T15:05:00") == "3:05 PM"
    assert clock("2026-12-23T00:30:00") == "12:30 AM"
    assert friendly_app("net.kortina.labs.Venmo") == "Venmo"
    assert friendly_app("com.google.photos") == "Photos"
    assert friendly_app("") == "Unknown app"
    assert minutes_left("2026-12-23T14:50:00", NOW + timedelta(minutes=10, seconds=30)) == 40  # rounds up: 39.5 minutes reads as 40


def test_tooltip_and_summary_wording():
    with Store(":memory:") as store:
        sessions, status = SessionStore(store.db), StatusStore(store.db)
        status.write(flowing=False, now=NOW)
        session = sessions.start("studying", NOW + timedelta(minutes=50), NOW)
        status.write(flowing=False, now=NOW + timedelta(minutes=20))  # heartbeat; still down
        snap = take_snapshot(store, sessions, status, NOW + timedelta(minutes=20))
    assert tray_tooltip(snap, NOW + timedelta(minutes=20)) == \
        "Watchdog: link down since 2:00 PM, check your phone\nFocusing: 30 min left, 0 held"
    from grouping import Summary
    assert summary_line(session, Summary(6, 3, 14, 2)) == \
        "50 min · 6 messages from 3 people · 14 from other apps"


def test_snapshot_includes_texts_sent_during_the_session():
    from sent import SentStore
    with Store(":memory:") as store:
        sessions, status, sent = SessionStore(store.db), StatusStore(store.db), SentStore(store.db)
        sessions.start("x", NOW + timedelta(minutes=50), NOW)
        sent.add("Sam", "1", "before", (NOW - timedelta(minutes=5)).isoformat())
        sent.add("Sam", "1", "during", (NOW + timedelta(minutes=5)).isoformat())
        snap = take_snapshot(store, sessions, status, NOW + timedelta(minutes=10), sent)
    assert [s.text for s in snap.sent] == ["during"]

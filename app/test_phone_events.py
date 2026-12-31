import sqlite3

import pytest

from mns import Event
from phone_events import PhoneEventStore, alert_after, apply_outcomes
from sent import SentStore

AT = "2026-12-28T17:00:00"


@pytest.fixture
def db():
    return sqlite3.connect(":memory:")


def sent_row(db, status="sending", handle="h1"):
    store = SentStore(db)
    sent_id = store.add("Sam", "+15551234567", "hi", AT)
    store.set_status(sent_id, status) if status != "sending" else None
    store.set_handle(sent_id, handle)
    return store, sent_id


def test_events_are_recorded_and_purged(db):
    events = PhoneEventStore(db)
    events.record((Event("NewMessage", "x", "inbox", "SMS_GSM"),), AT)
    assert events.count() == 1
    assert events.purge(before="2026-12-29") == 1 and events.count() == 0


@pytest.mark.parametrize("before,event,after", [
    ("unknown", "SendingSuccess", "sent"),
    ("sending", "SendingSuccess", "sent"),
    ("sent", "SendingFailure", "failed"),
    ("unknown", "SendingFailure", "failed"),
    ("failed", "SendingSuccess", "failed"),  # the phone refused it: no message, no handle to trust
])
def test_send_outcome_updates_matching_send(db, before, event, after):
    store, sent_id = sent_row(db, before)
    PhoneEventStore(db).record((Event(event, "h1", "sent", "SMS_GSM"),), AT)
    apply_outcomes(db)
    assert store.get(sent_id).status == after


def test_other_handles_and_events_change_nothing(db):
    store, sent_id = sent_row(db, "unknown")
    PhoneEventStore(db).record((Event("SendingSuccess", "other", "sent", "SMS_GSM"),
                                Event("NewMessage", "h1", "inbox", "SMS_GSM")), AT)
    apply_outcomes(db)
    assert store.get(sent_id).status == "unknown"


def test_latest_outcome_wins(db):
    store, sent_id = sent_row(db, "unknown")
    events = PhoneEventStore(db)
    events.record((Event("SendingFailure", "h1", "outbox", "SMS_GSM"),), AT)
    events.record((Event("SendingSuccess", "h1", "sent", "SMS_GSM"),), "2026-12-28T17:00:05")
    apply_outcomes(db)
    assert store.get(sent_id).status == "sent"


def test_sends_without_handle_never_match(db):
    store, sent_id = sent_row(db, "unknown", handle="")
    PhoneEventStore(db).record((Event("SendingSuccess", "", "sent", "SMS_GSM"),), AT)
    apply_outcomes(db)
    assert store.get(sent_id).status == "unknown"


def test_handle_column_added_to_existing_database(db):
    db.execute("CREATE TABLE sent (id INTEGER PRIMARY KEY, name TEXT NOT NULL, number TEXT NOT NULL, "
               "text TEXT NOT NULL, sent_at TEXT NOT NULL, status TEXT NOT NULL)")
    store = SentStore(db)
    sent_id = store.add("Sam", "+1555", "hi", AT)
    store.set_handle(sent_id, "h9")
    assert db.execute("SELECT handle FROM sent").fetchone() == ("h9",)


def test_repeat_calls_report_only_real_changes(db):
    store, sent_id = sent_row(db, "unknown")
    PhoneEventStore(db).record((Event("SendingSuccess", "h1", "sent", "SMS_GSM"),), AT)
    assert apply_outcomes(db) == 1
    assert apply_outcomes(db) == 0


def test_alerts_from_before_the_send_are_ignored(db):
    store, sent_id = sent_row(db, "unknown")
    PhoneEventStore(db).record((Event("SendingFailure", "h1", "sent", "SMS_GSM"),), "2026-12-27T09:00:00")
    assert apply_outcomes(db) == 0
    assert store.get(sent_id).status == "unknown"


def test_alert_after_finds_only_an_outcome_for_that_handle_since_the_time(db):
    events = PhoneEventStore(db)
    assert not alert_after(db, "h1", AT)
    events.record((Event("NewMessage", "h1", "inbox", "SMS_GSM"), Event("SendingSuccess", "h2", "sent", "SMS_GSM")), AT)
    assert not alert_after(db, "h1", AT)  # wrong type, wrong handle
    events.record((Event("SendingSuccess", "h1", "sent", "SMS_GSM"),), "2026-12-28T16:59:59")
    assert not alert_after(db, "h1", AT)  # from before the send
    events.record((Event("SendingFailure", "h1", "outbox", "SMS_GSM"),), AT)
    assert alert_after(db, "h1", AT)


def test_alert_after_works_before_the_listener_made_the_table():
    assert not alert_after(sqlite3.connect(":memory:"), "h1", AT)

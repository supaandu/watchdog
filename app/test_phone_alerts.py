import logging
import sqlite3
from datetime import datetime

from mns import Event
from phone_alerts import PhoneAlerts
from phone_events import PhoneEventStore
from sent import SentStore


class FakeSchedule:
    def __init__(self):
        self.texts = []

    def new_text(self, now):
        self.texts.append(now)


class FakeInbox:
    def __init__(self):
        self.schedule = FakeSchedule()


def alerts(db=None):
    db = db or sqlite3.connect(":memory:")
    inbox = FakeInbox()
    return PhoneAlerts(db, inbox, clock=lambda: datetime(2026, 12, 28, 17)), db, inbox


def test_new_inbox_message_asks_for_an_inbox_read():
    handler, db, inbox = alerts()
    handler("event", (Event("NewMessage", "1", "inbox", "SMS_GSM"),))
    assert inbox.schedule.texts == [datetime(2026, 12, 28, 17)]
    assert PhoneEventStore(db).count() == 1


def test_other_events_do_not_trigger_reads():
    handler, _, inbox = alerts()
    handler("event", (Event("NewMessage", "1", "sent", "SMS_GSM"), Event("ReadStatusChanged", "1", "inbox", "")))
    assert inbox.schedule.texts == []


def test_send_outcome_settles_matching_send():
    handler, db, _ = alerts()
    store = SentStore(db)
    sent_id = store.add("Sam", "+1555", "hi", "2026-12-28T16:59:00")
    store.set_status(sent_id, "unknown")
    store.set_handle(sent_id, "H1")
    handler("event", (Event("SendingSuccess", "H1", "sent", "SMS_GSM"),))
    assert store.get(sent_id).status == "sent"


def test_logs_types_and_folders_only(caplog):
    handler, _, _ = alerts()
    with caplog.at_level(logging.INFO):
        handler("connect")
        handler("event", (Event("NewMessage", "20000100003", "inbox", "SMS_GSM"),))
    text = caplog.text
    assert "message channel: connect" in text and "NewMessage (inbox)" in text
    assert "20000100003" not in text


def test_database_error_is_logged_not_raised(caplog):
    db = sqlite3.connect(":memory:")
    handler, _, inbox = alerts(db)
    db.close()
    handler("event", (Event("NewMessage", "1", "inbox", "SMS_GSM"),))  # must not raise
    assert inbox.schedule.texts  # the read is still asked for

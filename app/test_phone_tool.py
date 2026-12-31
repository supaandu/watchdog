import io
import json
import sqlite3

import phone_tool
from mns import Event
from phone_events import PhoneEventStore

SINCE = "2026-12-28T20:00:00"


def test_alert_checker_sees_the_listeners_saved_alert(tmp_path):
    path = tmp_path / "watchdog.db"
    db = sqlite3.connect(path)
    db.execute("PRAGMA journal_mode=WAL")
    events = PhoneEventStore(db)
    seen = phone_tool.alert_checker(path, SINCE)
    assert seen is not None and not seen("H1")
    events.record((Event("SendingSuccess", "H1", "sent", "SMS_GSM"),), SINCE)
    assert seen("H1")
    assert not seen("H2")


def test_alert_checker_never_creates_the_database(tmp_path):
    path = tmp_path / "missing.db"
    assert phone_tool.alert_checker(path, SINCE) is None
    assert not path.exists()


def closed_wal_database(path):
    db = sqlite3.connect(path)
    db.execute("PRAGMA journal_mode=WAL")
    PhoneEventStore(db).record((Event("SendingSuccess", "H1", "sent", "SMS_GSM"),), SINCE)
    db.close()  # a clean close removes the -wal and -shm files


def test_alert_checker_adds_no_files_when_no_listener_has_the_database_open(tmp_path):
    path = tmp_path / "watchdog.db"
    closed_wal_database(path)
    before = (sorted(p.name for p in tmp_path.iterdir()), path.read_bytes())
    assert before[0] == ["watchdog.db"]
    assert not phone_tool.alert_checker(path, SINCE)("H1")
    assert (sorted(p.name for p in tmp_path.iterdir()), path.read_bytes()) == before


def test_alert_checker_cannot_write(tmp_path, monkeypatch):
    path = tmp_path / "watchdog.db"
    live = sqlite3.connect(path)
    live.execute("PRAGMA journal_mode=WAL")
    PhoneEventStore(live)
    real_connect, failures = sqlite3.connect, []

    def spy(*args, **kwargs):
        db = real_connect(*args, **kwargs)
        try:
            db.execute("INSERT INTO phone_events (at, type, folder, handle) VALUES ('a', 'b', 'c', 'd')")
        except sqlite3.OperationalError as error:
            failures.append(str(error))
        return db

    monkeypatch.setattr(phone_tool.sqlite3, "connect", spy)
    assert not phone_tool.alert_checker(path, SINCE)("H1")
    assert failures and "readonly" in failures[0]


async def test_send_looks_for_its_alert_from_just_before_the_push(monkeypatch):
    calls = {}

    async def fake_send_text(client, number, text, on_pushed, before_push, alert_seen):
        before_push()
        on_pushed("H9")
        calls["seen"] = alert_seen("H9")
        return None

    async def fake_session(short_id, what, target, step_timeout, job):
        return await job(object())

    def fake_checker(path, since):
        calls["since"] = since
        return lambda handle: handle == "H9"

    monkeypatch.setattr(phone_tool.phone_ops, "send_text", fake_send_text)
    monkeypatch.setattr(phone_tool, "session", fake_session)
    monkeypatch.setattr(phone_tool, "alert_checker", fake_checker)
    monkeypatch.setattr(phone_tool.sys, "stdout", io.StringIO())
    answer = json.loads(await phone_tool.send({"number": "+15551234567", "text": "hi"}))
    assert answer == {"ok": True, "handle": "H9"}
    assert calls["seen"] is True
    assert calls["since"] and calls["since"][:4].isdigit()

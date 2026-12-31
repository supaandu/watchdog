"""Alerts the iPhone pushes to this PC's MNS service, and what they prove about our sends.

The listener saves each event's type, folder and the phone's message handle (no text, no
names). A SendingSuccess or SendingFailure for the handle the phone gave one of our sends is
exact evidence of how it went, so it settles 'Not sure' sends.
"""
import sqlite3

from mns import Event

SCHEMA = """
CREATE TABLE IF NOT EXISTS phone_events (
    id INTEGER PRIMARY KEY,
    at TEXT NOT NULL,
    type TEXT NOT NULL,
    folder TEXT NOT NULL,
    handle TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS phone_events_by_handle ON phone_events (handle);
"""
OUTCOMES = {"SendingSuccess": "sent", "SendingFailure": "failed"}
SETTLEABLE = ("sending", "unknown", "sent")  # never overrule the phone refusing a send outright


class PhoneEventStore:
    def __init__(self, db: sqlite3.Connection):
        self.db = db
        self.db.executescript(SCHEMA)

    def record(self, events: tuple[Event, ...], at: str) -> None:
        with self.db:
            self.db.executemany("INSERT INTO phone_events (at, type, folder, handle) VALUES (?, ?, ?, ?)",
                                [(at, e.type, e.folder, e.handle) for e in events])

    def count(self) -> int:
        return self.db.execute("SELECT COUNT(*) FROM phone_events").fetchone()[0]

    def purge(self, before: str) -> int:
        with self.db:
            return self.db.execute("DELETE FROM phone_events WHERE at < ?", (before,)).rowcount


def alert_after(db: sqlite3.Connection, handle: str, since: str) -> bool:
    """The phone has said how the send with this handle went, in an alert from `since` on.
    Read-only, so the phone helper can ask without creating anything."""
    has_table = db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'phone_events'").fetchone()
    if not has_table:
        return False
    kinds = ", ".join("?" for _ in OUTCOMES)
    row = db.execute(f"SELECT 1 FROM phone_events WHERE handle = ? AND type IN ({kinds}) AND at >= ? LIMIT 1",
                     (handle, *OUTCOMES, since)).fetchone()
    return row is not None


def apply_outcomes(db: sqlite3.Connection) -> int:
    """Settle our sends from the phone's latest sent/failed alert for their handle, counting only
    alerts from after the send (a handle could be reused). Returns the sends whose status changed."""
    PhoneEventStore(db)
    marks = ", ".join("?" for _ in SETTLEABLE)
    kinds = ", ".join("?" for _ in OUTCOMES)
    rows = db.execute(f"""
        SELECT s.id, s.status, (SELECT e.type FROM phone_events e
                                WHERE e.handle = s.handle AND e.type IN ({kinds}) AND e.at >= s.sent_at
                                ORDER BY e.at DESC, e.id DESC LIMIT 1)
        FROM sent s WHERE s.handle != '' AND s.status IN ({marks})""", (*OUTCOMES, *SETTLEABLE)).fetchall()
    changes = [(OUTCOMES[event], sent_id) for sent_id, status, event in rows
               if event is not None and OUTCOMES[event] != status]
    if changes:
        with db:
            db.executemany("UPDATE sent SET status = ? WHERE id = ?", changes)
    return len(changes)

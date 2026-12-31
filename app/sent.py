"""Texts sent from this PC, kept beside the received ones in the same local database."""
import sqlite3
from dataclasses import dataclass

SCHEMA = """
CREATE TABLE IF NOT EXISTS sent (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    number TEXT NOT NULL,
    text TEXT NOT NULL,
    sent_at TEXT NOT NULL,
    status TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS sent_by_time ON sent (sent_at);
"""
STATUSES = frozenset({"sending", "sent", "failed", "unknown"})


@dataclass(frozen=True)
class Sent:
    id: int
    name: str  # who it went to, as shown in the window
    number: str
    text: str
    sent_at: str
    status: str  # sending, sent, failed, or unknown (the link dropped mid-send)


class SentStore:
    def __init__(self, db: sqlite3.Connection):
        self.db = db
        self.db.executescript(SCHEMA)
        columns = {row[1] for row in self.db.execute("PRAGMA table_info(sent)")}
        if "handle" not in columns:  # the phone's id for the pushed message, to match its alerts
            with self.db:
                self.db.execute("ALTER TABLE sent ADD COLUMN handle TEXT NOT NULL DEFAULT ''")

    def add(self, name: str, number: str, text: str, at: str) -> int:
        with self.db:
            cursor = self.db.execute(
                "INSERT INTO sent (name, number, text, sent_at, status) VALUES (?, ?, ?, ?, 'sending')",
                (name, number, text, at))
        return cursor.lastrowid

    def set_status(self, sent_id: int, status: str) -> None:
        if status not in STATUSES:
            raise ValueError(f"unknown status {status!r}")
        with self.db:
            self.db.execute("UPDATE sent SET status = ? WHERE id = ?", (status, sent_id))

    def set_handle(self, sent_id: int, handle: str) -> None:
        with self.db:
            self.db.execute("UPDATE sent SET handle = ? WHERE id = ?", (handle, sent_id))

    def get(self, sent_id: int) -> Sent | None:
        row = self.db.execute(
            "SELECT id, name, number, text, sent_at, status FROM sent WHERE id = ?", (sent_id,)).fetchone()
        return Sent(*row) if row else None

    def between(self, start: str, end: str) -> list[Sent]:
        rows = self.db.execute(
            "SELECT id, name, number, text, sent_at, status FROM sent "
            "WHERE sent_at >= ? AND sent_at <= ? ORDER BY sent_at, id", (start, end))
        return [Sent(*row) for row in rows]

    def expire_sending(self, before: str) -> int:
        """Sends still 'sending' from before `before` lost their helper: they may or may not have gone."""
        with self.db:
            return self.db.execute(
                "UPDATE sent SET status = 'unknown' WHERE status = 'sending' AND sent_at < ?",
                (before,)).rowcount

    def purge(self, before: str) -> int:
        with self.db:
            return self.db.execute("DELETE FROM sent WHERE sent_at < ?", (before,)).rowcount

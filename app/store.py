"""Local SQLite store of received notifications. Nothing leaves this PC."""
import sqlite3
from dataclasses import dataclass

from records import Notification

SCHEMA = """
CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY,
    fingerprint TEXT NOT NULL UNIQUE,
    connection INTEGER NOT NULL,
    uid INTEGER NOT NULL,
    app TEXT NOT NULL,
    title TEXT NOT NULL,
    subtitle TEXT NOT NULL,
    message TEXT NOT NULL,
    posted_at TEXT NOT NULL,
    received_at TEXT NOT NULL,
    silent INTEGER NOT NULL,
    pre_existing INTEGER NOT NULL,
    removed_at TEXT
);
CREATE INDEX IF NOT EXISTS by_link ON notifications (connection, uid);
"""
FIELDS = ("connection", "uid", "app", "title", "subtitle", "message",
          "posted_at", "received_at", "silent", "pre_existing")


@dataclass(frozen=True)
class Stored:
    id: int
    notification: Notification
    removed_at: str | None  # set once the notification was cleared or read on the phone


class Store:
    def __init__(self, path: str):
        self.db = sqlite3.connect(path)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA)

    def __enter__(self) -> "Store":
        return self

    def __exit__(self, *_exc) -> None:
        self.db.close()

    def save(self, item: Notification) -> bool:
        """Insert a notification. Returns False if it was already known (replay or edit)."""
        with self.db:
            replayed = self.db.execute(
                "UPDATE notifications SET connection = ?, uid = ?, removed_at = NULL WHERE fingerprint = ?",
                (item.connection, item.uid, item.fingerprint))
            if replayed.rowcount:
                return False
            edited = self.db.execute(
                "UPDATE notifications SET fingerprint = ?, title = ?, subtitle = ?, message = ? "
                "WHERE connection = ? AND uid = ? AND removed_at IS NULL",
                (item.fingerprint, item.title, item.subtitle, item.message, item.connection, item.uid))
            if edited.rowcount:
                return False
            self.db.execute(
                f"INSERT INTO notifications (fingerprint, {', '.join(FIELDS)}) "
                f"VALUES (?, {', '.join('?' for _ in FIELDS)})",
                (item.fingerprint, *(getattr(item, name) for name in FIELDS)))
            return True

    def mark_removed(self, connection: int, uid: int, at: str) -> bool:
        with self.db:
            cursor = self.db.execute(
                "UPDATE notifications SET removed_at = ? "
                "WHERE connection = ? AND uid = ? AND removed_at IS NULL", (at, connection, uid))
            return cursor.rowcount > 0

    def recent(self, limit: int) -> list[Stored]:
        rows = self.db.execute(
            f"SELECT id, {', '.join(FIELDS)}, removed_at FROM notifications "
            "ORDER BY received_at DESC, id DESC LIMIT ?", (limit,))
        return [_stored(row) for row in rows]

    def by_ids(self, ids) -> dict[int, Stored]:
        wanted = list(ids)
        found: dict[int, Stored] = {}
        for start in range(0, len(wanted), 500):  # SQLite caps the number of ? per statement
            chunk = wanted[start:start + 500]
            rows = self.db.execute(
                f"SELECT id, {', '.join(FIELDS)}, removed_at FROM notifications "
                f"WHERE id IN ({','.join('?' * len(chunk))})", chunk)
            found.update((row[0], _stored(row)) for row in rows)
        return found

    def between(self, start: str, end: str) -> list[Stored]:
        """Notifications that arrived in [start, end], oldest first (ISO times).

        Backlog first seen after a reconnect counts only if the phone posted it inside the window.
        """
        rows = self.db.execute(
            f"SELECT id, {', '.join(FIELDS)}, removed_at FROM notifications "
            "WHERE received_at >= ? AND received_at <= ? AND (pre_existing = 0 OR posted_at >= ?) "
            "ORDER BY received_at, id", (start, end, start))
        return [_stored(row) for row in rows]

    def purge(self, before: str) -> int:
        """Delete notifications received before the given ISO time. Returns how many."""
        with self.db:
            return self.db.execute("DELETE FROM notifications WHERE received_at < ?", (before,)).rowcount


def _stored(row: tuple) -> Stored:
    values = dict(zip(FIELDS, row[1:-1]))
    notification = Notification(**{**values, "silent": bool(values["silent"]),
                                   "pre_existing": bool(values["pre_existing"])})
    return Stored(id=row[0], notification=notification, removed_at=row[-1])

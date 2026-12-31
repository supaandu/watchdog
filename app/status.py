"""Whether notifications are flowing, written by the listener and read by the window."""
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta

SCHEMA = """
CREATE TABLE IF NOT EXISTS link_status (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    flowing INTEGER NOT NULL,
    changed_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""
STALE_AFTER = timedelta(seconds=30)  # the listener writes every few seconds


@dataclass(frozen=True)
class LinkStatus:
    flowing: bool
    changed_at: str
    updated_at: str


@dataclass(frozen=True)
class LinkView:
    kind: str  # "flowing", "down" or "listener-off"
    since: str | None


class StatusStore:
    def __init__(self, db: sqlite3.Connection):
        self.db = db
        self.db.executescript(SCHEMA)

    def write(self, flowing: bool, now: datetime) -> None:
        at = now.isoformat(timespec="seconds")
        with self.db:
            self.db.execute(
                "INSERT INTO link_status (id, flowing, changed_at, updated_at) VALUES (1, ?, ?, ?) "
                "ON CONFLICT (id) DO UPDATE SET updated_at = excluded.updated_at, "
                "changed_at = CASE WHEN flowing = excluded.flowing THEN changed_at ELSE excluded.changed_at END, "
                "flowing = excluded.flowing", (int(flowing), at, at))

    def read(self) -> LinkStatus | None:
        row = self.db.execute("SELECT flowing, changed_at, updated_at FROM link_status WHERE id = 1").fetchone()
        return LinkStatus(bool(row[0]), row[1], row[2]) if row else None


def link_view(status: LinkStatus | None, now: datetime) -> LinkView:
    if status is None or now - datetime.fromisoformat(status.updated_at) > STALE_AFTER:
        return LinkView("listener-off", status.updated_at if status else None)
    return LinkView("flowing" if status.flowing else "down", status.changed_at)

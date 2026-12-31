"""Focus sessions and the "should this have interrupted me?" answers. Stored next to the notifications."""
import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id INTEGER PRIMARY KEY,
    sentence TEXT NOT NULL,
    started_at TEXT NOT NULL,
    planned_end TEXT NOT NULL,
    ended_at TEXT,
    summary_shown INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS feedback (
    session_id INTEGER NOT NULL REFERENCES sessions (id),
    notification_id INTEGER NOT NULL,
    should_interrupt INTEGER NOT NULL,
    answered_at TEXT NOT NULL,
    PRIMARY KEY (session_id, notification_id)
);
CREATE TABLE IF NOT EXISTS peeks (
    session_id INTEGER NOT NULL REFERENCES sessions (id),
    at TEXT NOT NULL
);
"""
TIME_PATTERN = re.compile(r"^\s*(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\s*$", re.IGNORECASE)


@dataclass(frozen=True)
class Session:
    id: int
    sentence: str
    started_at: str
    planned_end: str
    ended_at: str | None

    @property
    def end(self) -> str:
        """When it ended, or will end if it is still running."""
        return self.ended_at or self.planned_end


def iso(moment: datetime) -> str:
    return moment.isoformat(timespec="seconds")


def parse_until(text: str, now: datetime) -> datetime:
    """Read a clock time such as "17:30", "5pm" or "5:15 pm"; the next time it occurs."""
    match = TIME_PATTERN.match(text)
    if not match:
        raise ValueError(f"not a time: {text!r}")
    hour, minute, meridiem = int(match[1]), int(match[2] or 0), (match[3] or "").lower()
    if meridiem:
        if not 1 <= hour <= 12:
            raise ValueError(f"not a time: {text!r}")
        hours = [hour % 12 + (12 if meridiem == "pm" else 0)]
    elif hour <= 12:
        hours = [hour % 12, hour % 12 + 12]  # "5" means whichever 5 o'clock comes next
    else:
        hours = [hour]
    if hours[-1] > 23 or minute > 59:
        raise ValueError(f"not a time: {text!r}")
    targets = [now.replace(hour=h, minute=minute, second=0, microsecond=0) for h in hours]
    return min(t if t > now else t + timedelta(days=1) for t in targets)


class SessionStore:
    def __init__(self, db: sqlite3.Connection):
        self.db = db
        self.db.executescript(SCHEMA)

    def start(self, sentence: str, planned_end: datetime, now: datetime) -> Session:
        with self.db:
            self.db.execute("UPDATE sessions SET ended_at = ? WHERE ended_at IS NULL", (iso(now),))
            cursor = self.db.execute(
                "INSERT INTO sessions (sentence, started_at, planned_end) VALUES (?, ?, ?)",
                (sentence.strip(), iso(now), iso(planned_end)))
        return self.get(cursor.lastrowid)

    def get(self, session_id: int) -> Session | None:
        row = self.db.execute(
            "SELECT id, sentence, started_at, planned_end, ended_at FROM sessions WHERE id = ?",
            (session_id,)).fetchone()
        return Session(*row) if row else None

    def active(self, now: datetime) -> Session | None:
        """The running session. One whose end time has passed is closed at that end time."""
        overdue = self.db.execute("SELECT 1 FROM sessions WHERE ended_at IS NULL AND planned_end <= ?",
                                  (iso(now),)).fetchone()
        if overdue:  # write only when needed; the window polls this every 2 seconds
            with self.db:
                self.db.execute("UPDATE sessions SET ended_at = planned_end "
                                "WHERE ended_at IS NULL AND planned_end <= ?", (iso(now),))
        row = self.db.execute("SELECT id FROM sessions WHERE ended_at IS NULL "
                              "ORDER BY id DESC LIMIT 1").fetchone()
        return self.get(row[0]) if row else None

    def end(self, session_id: int, now: datetime) -> None:
        with self.db:
            self.db.execute("UPDATE sessions SET ended_at = ? WHERE id = ? AND ended_at IS NULL",
                            (iso(now), session_id))

    def pending_summary(self, now: datetime) -> Session | None:
        """The latest ended session whose summary has not been shown yet."""
        self.active(now)
        row = self.db.execute("SELECT id FROM sessions WHERE ended_at IS NOT NULL AND summary_shown = 0 "
                              "ORDER BY id DESC LIMIT 1").fetchone()
        return self.get(row[0]) if row else None

    def mark_summary_shown(self, session_id: int) -> None:
        with self.db:
            self.db.execute("UPDATE sessions SET summary_shown = 1 WHERE id = ?", (session_id,))

    def set_feedback(self, session_id: int, notification_id: int, should_interrupt: bool, now: datetime) -> None:
        with self.db:
            self.db.execute(
                "INSERT INTO feedback (session_id, notification_id, should_interrupt, answered_at) "
                "VALUES (?, ?, ?, ?) ON CONFLICT (session_id, notification_id) DO UPDATE SET "
                "should_interrupt = excluded.should_interrupt, answered_at = excluded.answered_at",
                (session_id, notification_id, int(should_interrupt), iso(now)))

    def add_peek(self, session_id: int, now: datetime) -> None:
        """You chose to see held messages during the session."""
        with self.db:
            self.db.execute("INSERT INTO peeks (session_id, at) VALUES (?, ?)", (session_id, iso(now)))

    def peeks(self, session_id: int) -> int:
        return self.db.execute("SELECT COUNT(*) FROM peeks WHERE session_id = ?", (session_id,)).fetchone()[0]

    def purge_feedback(self, before: str) -> int:
        """Old answers, and answers whose message is gone (its id may be reused). Returns how many."""
        with self.db:
            cursor = self.db.execute(
                "DELETE FROM feedback WHERE answered_at < ? "
                "OR notification_id NOT IN (SELECT id FROM notifications)", (before,))
        return cursor.rowcount

    def feedback(self, session_id: int) -> dict[int, bool]:
        rows = self.db.execute("SELECT notification_id, should_interrupt FROM feedback WHERE session_id = ?",
                               (session_id,))
        return {notification_id: bool(answer) for notification_id, answer in rows}

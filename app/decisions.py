"""What the breakthrough check decided for each notification, and whether the window has shown it.

Written by the listener, read by the window. One row per notification, ever: a replay is never re-decided.
"""
import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass

SCHEMA = """
CREATE TABLE IF NOT EXISTS decisions (
    notification_id INTEGER PRIMARY KEY,
    session_id INTEGER NOT NULL,
    decided_at TEXT NOT NULL,
    rule TEXT NOT NULL,
    ai TEXT NOT NULL,
    ai_why TEXT NOT NULL,
    final INTEGER NOT NULL,
    shown_at TEXT
);
CREATE INDEX IF NOT EXISTS decisions_by_session ON decisions (session_id);
"""
# Values of the `ai` column. "" means the AI was not asked.
AI_PENDING, AI_YES, AI_NO, AI_ERROR = "pending", "yes", "no", "error"
AI_SKIPPED = "skipped"  # queued for the AI, but the session ended, AI was turned off, or it was read first
AI_ASKED = (AI_YES, AI_NO, AI_ERROR)
COLUMNS = "notification_id, session_id, decided_at, rule, ai, ai_why, final"


@dataclass(frozen=True)
class Decision:
    notification_id: int
    session_id: int
    decided_at: str
    rule: str  # a triage_rules.RuleHit value, or "" if no rule matched
    ai: str  # one of the AI_* values, or ""
    ai_why: str  # the AI's one-line reason; may quote the message, so never logged
    final: bool  # True: interrupt


def _decision(row: tuple) -> Decision:
    return Decision(*row[:-1], final=bool(row[-1]))


class DecisionStore:
    def __init__(self, db: sqlite3.Connection):
        self.db = db
        self.db.executescript(SCHEMA)

    def save(self, decision: Decision) -> bool:
        """Record a decision. False if this notification was already decided (the first one stands)."""
        with self.db:
            cursor = self.db.execute(
                f"INSERT OR IGNORE INTO decisions ({COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (decision.notification_id, decision.session_id, decision.decided_at, decision.rule,
                 decision.ai, decision.ai_why, int(decision.final)))
            return cursor.rowcount > 0

    def get(self, notification_id: int) -> Decision | None:
        row = self.db.execute(f"SELECT {COLUMNS} FROM decisions WHERE notification_id = ?",
                              (notification_id,)).fetchone()
        return _decision(row) if row else None

    def decided(self, ids: Iterable[int]) -> set[int]:
        wanted = list(ids)
        found: set[int] = set()
        for start in range(0, len(wanted), 500):  # SQLite caps the number of ? per statement
            chunk = wanted[start:start + 500]
            rows = self.db.execute(
                f"SELECT notification_id FROM decisions WHERE notification_id IN ({','.join('?' * len(chunk))})",
                chunk)
            found.update(row[0] for row in rows)
        return found

    def set_ai(self, notification_id: int, answer: str, why: str, final: bool) -> None:
        """Fill in the AI's answer on a pending row. A rule's interruption is never taken back."""
        with self.db:
            self.db.execute(
                "UPDATE decisions SET ai = ?, ai_why = ?, final = MAX(final, ?) "
                "WHERE notification_id = ? AND ai = ?",
                (answer, why, int(final), notification_id, AI_PENDING))

    def pending_since(self, before: str) -> list[int]:
        """Rows still waiting for the AI that were decided before the given time (e.g. after a crash)."""
        rows = self.db.execute("SELECT notification_id FROM decisions WHERE ai = ? AND decided_at < ? "
                               "ORDER BY notification_id", (AI_PENDING, before))
        return [row[0] for row in rows]

    def unshown(self) -> list[Decision]:
        rows = self.db.execute(f"SELECT {COLUMNS} FROM decisions WHERE final = 1 AND shown_at IS NULL "
                               "ORDER BY notification_id")
        return [_decision(row) for row in rows]

    def mark_shown(self, ids: Iterable[int], at: str) -> None:
        with self.db:
            self.db.executemany("UPDATE decisions SET shown_at = ? WHERE notification_id = ? AND shown_at IS NULL",
                                [(at, nid) for nid in ids])

    def for_session(self, session_id: int) -> dict[int, Decision]:
        rows = self.db.execute(f"SELECT {COLUMNS} FROM decisions WHERE session_id = ?", (session_id,))
        return {row[0]: _decision(row) for row in rows}

    def purge(self, before: str) -> int:
        """Drop decisions older than the given time, and any whose notification is gone.

        The second part matters: notification ids can be reused after a purge, and a stale
        decision must never make a new notification look "already decided".
        """
        with self.db:
            old = self.db.execute("DELETE FROM decisions WHERE decided_at < ?", (before,)).rowcount
            orphans = self.db.execute(
                "DELETE FROM decisions WHERE notification_id NOT IN (SELECT id FROM notifications)").rowcount
        return old + orphans

    def ai_calls(self, session_id: int) -> int:
        """How many messages this session were (or are being) judged by the AI."""
        return self.db.execute(
            f"SELECT COUNT(*) FROM decisions WHERE session_id = ? AND ai IN ({','.join('?' * 4)})",
            (session_id, AI_PENDING, *AI_ASKED)).fetchone()[0]

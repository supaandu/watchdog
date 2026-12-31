"""Group members you confirmed and the group replies sent from this PC.

Only what you confirm is saved (names, or a number you typed for someone); nothing is stored
for a group until you confirm it. Sends are kept as long as sent texts, with the separate
thread a reply seems to have reached once that is spotted.
"""
import json
import sqlite3
from collections.abc import Iterable

from group_chat import GroupSend, unique

SCHEMA = """
CREATE TABLE IF NOT EXISTS group_members (
    chat TEXT PRIMARY KEY,
    names TEXT NOT NULL,
    confirmed_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS group_sends (
    sent_id INTEGER PRIMARY KEY,
    chat TEXT NOT NULL,
    names TEXT NOT NULL,
    sent_at TEXT NOT NULL,
    stray TEXT
);
"""


def _decode(raw: str) -> tuple[str, ...]:
    try:
        names = json.loads(raw)
    except json.JSONDecodeError:
        return ()
    return unique(n for n in names if isinstance(n, str)) if isinstance(names, list) else ()


class GroupStore:
    def __init__(self, db: sqlite3.Connection):
        self.db = db
        self.db.executescript(SCHEMA)
        columns = {row[1] for row in self.db.execute("PRAGMA table_info(group_sends)")}
        if "stray" not in columns:  # made by an earlier version
            with self.db:
                self.db.execute("ALTER TABLE group_sends ADD COLUMN stray TEXT")

    def members(self, chat: str) -> tuple[tuple[str, ...], str | None]:
        """(names, when you confirmed them) or ((), None) if never confirmed."""
        row = self.db.execute("SELECT names, confirmed_at FROM group_members WHERE chat = ?", (chat,)).fetchone()
        return (_decode(row[0]), row[1]) if row and row[1] else ((), None)  # an earlier version saved unconfirmed

    def all_members(self) -> dict[str, tuple[str, ...]]:
        return {chat: _decode(names) for chat, names in self.db.execute("SELECT chat, names FROM group_members")}

    def confirm(self, chat: str, names: Iterable[str], at: str) -> None:
        with self.db:
            self.db.execute("INSERT INTO group_members (chat, names, confirmed_at) VALUES (?, ?, ?) "
                            "ON CONFLICT (chat) DO UPDATE SET names = excluded.names, "
                            "confirmed_at = excluded.confirmed_at", (chat, json.dumps(list(unique(names))), at))

    def record_send(self, sent_id: int, chat: str, names: Iterable[str], at: str) -> None:
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO group_sends (sent_id, chat, names, sent_at) VALUES (?, ?, ?, ?)",
                            (sent_id, chat, json.dumps(list(unique(names))), at))

    def set_stray(self, sent_id: int, key: str) -> None:
        with self.db:
            self.db.execute("UPDATE group_sends SET stray = ? WHERE sent_id = ?", (key, sent_id))

    def sends_since(self, at: str) -> list[GroupSend]:
        rows = self.db.execute("SELECT sent_id, chat, names, sent_at, stray FROM group_sends WHERE sent_at >= ? "
                               "ORDER BY sent_at, sent_id", (at,))
        return [GroupSend(sent_id, chat, _decode(names), sent_at, stray) for sent_id, chat, names, sent_at, stray in rows]

    def purge_sends(self, before: str) -> int:
        with self.db:
            return self.db.execute("DELETE FROM group_sends WHERE sent_at < ?", (before,)).rowcount

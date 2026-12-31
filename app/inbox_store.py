"""Texts seen in the iPhone's inbox list, saved so ones without a notification still show.

iOS makes no notification for a text that arrives while its chat is open on the phone,
but the text still appears in the inbox list (the 10 newest received). The listener reads
that list regularly; texts that never matched a notification fill the gaps in History.
"""
from ios_text import TEXTS_APP, same_words
from group_chat import is_trigger
import sqlite3
from bisect import bisect_left, bisect_right
from functools import cache
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from address import same_address
from contacts import name_key
from mapmsg import Listed, normalize_number
from senders import map_time
from store import Stored

SCHEMA = """
CREATE TABLE IF NOT EXISTS inbox (
    handle TEXT PRIMARY KEY,
    number TEXT NOT NULL,
    text TEXT NOT NULL,
    received TEXT NOT NULL,
    read INTEGER NOT NULL,
    first_seen TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS inbox_by_time ON inbox (received);
"""
SAME_MESSAGE_SECONDS = 1
# The phone's two clocks can differ by more; beyond 1 s a copy needs the exact words and sender too.
SAME_WORDS_SECONDS = 5
# Hide by wording only if no other copy from the sender with those words is this near the notification.
ALONE_SECONDS = 15


@dataclass(frozen=True)
class InboxMessage:
    handle: str
    number: str  # a normalized phone number, or an email address as given
    text: str  # the phone's preview of the text; may be cut short for long messages
    received: str  # ISO time the phone received it
    read: bool


def _address(raw: str) -> str:
    try:
        return normalize_number(raw)
    except ValueError:
        return raw.strip()


class InboxStore:
    def __init__(self, db: sqlite3.Connection):
        self.db = db
        self.db.executescript(SCHEMA)

    def save(self, listed: list[Listed], seen_at: str) -> int:
        """Store new entries (first copy wins) and refresh read flags. Returns how many were new."""
        added = 0
        with self.db:
            for item in listed:
                received = map_time(item.datetime)
                if received is None or not item.handle:
                    continue
                added += self.db.execute(
                    "INSERT OR IGNORE INTO inbox (handle, number, text, received, read, first_seen) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (item.handle, _address(item.address), item.subject, received, int(item.read), seen_at)).rowcount
                self.db.execute("UPDATE inbox SET read = ? WHERE handle = ?", (int(item.read), item.handle))
        return added

    def between(self, start: str, end: str) -> list[InboxMessage]:
        rows = self.db.execute(
            "SELECT handle, number, text, received, read FROM inbox WHERE received >= ? AND received <= ? "
            "ORDER BY received, handle", (start, end))
        return [InboxMessage(h, n, t, r, bool(read)) for h, n, t, r, read in rows]

    def purge(self, before: str) -> int:
        with self.db:
            return self.db.execute("DELETE FROM inbox WHERE received < ?", (before,)).rowcount


def _moment(iso: str) -> datetime | None:
    try:
        return datetime.fromisoformat(iso[:19])
    except ValueError:
        return None


class _ByTime:
    """Things sorted by time, to find the ones within a few seconds of a moment."""

    def __init__(self, things: list, time_of: Callable[[object], str], key_of: Callable[[object], object]):
        timed = sorted(((m, key_of(t), t) for t in things if (m := _moment(time_of(t))) is not None),
                       key=lambda entry: (entry[0], entry[1]))
        self.times = [m for m, _key, _t in timed]
        self.items = [t for _m, _key, t in timed]

    def within(self, moment: datetime | None, seconds: float) -> list[tuple[float, object]]:
        if moment is None:
            return []
        reach = timedelta(seconds=seconds)
        low = bisect_left(self.times, max(moment, datetime.min + reach) - reach)
        high = bisect_right(self.times, min(moment, datetime.max - reach) + reach)
        return [(abs((self.times[i] - moment).total_seconds()), self.items[i]) for i in range(low, high)]


def _notes_by_time(texts: list[Stored]) -> _ByTime:
    return _ByTime(texts, lambda n: n.notification.posted_at, lambda n: n.id)


def _rows_by_time(rows: list[InboxMessage]) -> _ByTime:
    return _ByTime(rows, lambda r: r.received, lambda r: r.handle)


def _same_sender(title: str, number: str, name_for: Callable[[str], str | None] | None) -> bool:
    """The notification's title names the inbox copy's sender: their number (not in contacts),
    or the one contact name that number belongs to."""
    if same_address(title, number):
        return True
    name = name_for(number) if name_for is not None else None
    return name is not None and name_key(name) == name_key(title)


def _only_copy(row: InboxMessage, n: Stored, copies: _ByTime) -> bool:
    """No other inbox copy from this sender with these words is near the notification, so the
    notification cannot belong to a different one (attachments' copies can lag ~10 s)."""
    return not any(other.handle != row.handle and same_address(other.number, row.number)
                   and same_words(n.notification.message, other.text)
                   for _gap, other in copies.within(_moment(n.notification.posted_at), ALONE_SECONDS))


def _same_words_pairs(left: list[InboxMessage], hidden: list[InboxMessage], texts: _ByTime, copies: _ByTime,
                      taken: set[int], saved: dict[int, str],
                      name_for: Callable[[str], str | None] | None) -> set[str]:
    """Handles of leftover inbox copies that are a leftover notification's text a few seconds off.
    Same words (spacing aside; never empty), same sender, the sender's only such copy near it,
    each side used once, closest first. Copies the 1 s rule already hid take part too, so they
    use up their own notification instead of leaving it to hide a real repeat."""
    candidates = []
    for row, is_left in [(r, True) for r in left] + [(r, False) for r in hidden]:
        for gap, n in texts.within(_moment(row.received), SAME_WORDS_SECONDS):
            note = n.notification
            if ((is_left and n.id in taken) or not same_words(note.message, row.text)
                    or (n.id in saved and not same_address(saved[n.id], row.number))
                    or not _only_copy(row, n, copies) or not _same_sender(note.title, row.number, name_for)):
                continue
            candidates.append((gap, row.received, row.handle, n.id, is_left))
    matched, used, paired = set(), set(), set()
    for _gap, _received, handle, note_id, is_left in sorted(candidates):
        if handle not in matched and note_id not in used:
            matched.add(handle)
            used.add(note_id)
            if is_left:
                paired.add(handle)
    return paired


def _own_copy_elsewhere(n: Stored, row: InboxMessage, copies: _ByTime) -> bool:
    """The notification's own copy (its words) is listed from a different number than this row,
    within the time a copy can lag: then this row may be someone else's text."""
    return any(other.handle != row.handle and same_words(n.notification.message, other.text)
               and not same_address(other.number, row.number)
               for _gap, other in copies.within(_moment(n.notification.posted_at), ALONE_SECONDS))


def _hides(n: Stored, row: InboxMessage, copies: _ByTime, saved: dict[int, str]) -> bool:
    """A notification within 1 s hides an inbox copy, unless it is paired with a different number,
    or its own copy may be another number's listed text (then the same-words rule, which checks
    the sender, decides). A sender's own split message, e.g. a link whose notification shows the
    preview, still counts as one."""
    if n.id in saved:
        return same_address(saved[n.id], row.number)
    return not _own_copy_elsewhere(n, row, copies)


def inbox_only(rows: list[InboxMessage], notifications: list[Stored],
               saved: dict[int, str] | None = None,
               name_for: Callable[[str], str | None] | None = None) -> list[InboxMessage]:
    """Inbox texts that never made a text notification.

    First rule: a text notification within 1 s of the phone's receive time (see _hides). Second
    rule, for what is left on both sides: the same words from the same sender (name_for gives a
    number's contact name) within 5 s.
    """
    texts = _notes_by_time([n for n in notifications if n.notification.app == TEXTS_APP])
    copies = _rows_by_time(rows)
    saved = saved or {}
    name_for = cache(name_for) if name_for is not None else None  # a contacts lookup per number, not per pair
    left, hidden, taken = [], [], set()
    for row in rows:
        near = [n.id for _gap, n in texts.within(_moment(row.received), SAME_MESSAGE_SECONDS)
                if _hides(n, row, copies, saved)]
        taken.update(near)
        if near:
            hidden.append(row)
        elif not is_trigger(row.text):
            left.append(row)
    paired = _same_words_pairs(left, hidden, texts, copies, taken, saved, name_for)
    return [row for row in left if row.handle not in paired]

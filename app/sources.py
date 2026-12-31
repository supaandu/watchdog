"""The number each text actually came from, once paired, saved beside the notification.

Lets the pairing survive restarts and gives every conversation a known number.
"""
from ios_text import TEXTS_APP, same_words
import sqlite3
from datetime import datetime, timedelta

from senders import map_time
from address import address_of

SCHEMA = """
CREATE TABLE IF NOT EXISTS sources (
    notification_id INTEGER PRIMARY KEY,
    number TEXT NOT NULL
);
"""




PAIR_SECONDS = 1  # the phone stamps a notification and its inbox copy up to 1 s apart
ALONE_SECONDS = 15  # but a copy can lag more (attachments ~10 s): no one else may have those words this near


def _listed_by_moment(listed) -> dict[datetime, list[tuple[str, str]]]:
    by_moment: dict[datetime, list[tuple[str, str]]] = {}
    for _name, address, when, text in listed:
        moment = map_time(when)
        if moment:
            by_moment.setdefault(datetime.fromisoformat(moment[:19]), []).append((address, text))
    return by_moment


def _posted(item) -> datetime | None:
    try:
        return datetime.fromisoformat(item.notification.posted_at[:19])
    except ValueError:
        return None


def pair_new(items, known: set[int], listed: list[tuple[str, str, str, str]]) -> dict[int, str]:
    """Numbers for unpaired text notifications, from one inbox read of (name, address, MAP time,
    text). Saved for good, so strict: a listed text with the notification's words is within 1 s,
    every listed text with those words within 15 s comes from that one number or email, no other
    notification near it has those words, and the
    notification is far enough inside the read's time range that its own copy can't have left
    the list (older texts have, so a match there could be someone else's).
    """
    by_moment = _listed_by_moment(listed)
    if not by_moment:
        return {}
    oldest, reach, alone = min(by_moment), timedelta(seconds=PAIR_SECONDS), timedelta(seconds=ALONE_SECONDS)
    texts = [(item, posted) for item in items if item.notification.app == TEXTS_APP and (posted := _posted(item))]
    found = {}
    for item, posted in texts:
        if item.id in known or posted - reach < oldest:
            continue
        message = item.notification.message
        alike = [(moment, address) for moment, entries in by_moment.items() if abs(moment - posted) <= alone
                 for address, text in entries if same_words(message, text)]
        near = [(moment, address) for moment, address in alike if abs(moment - posted) <= reach]
        if not near or len({address for _m, address in alike}) != 1:
            continue
        rivals = [other for other, when in texts if other.id != item.id and same_words(other.notification.message, message)
                  and any(abs(when - moment) <= reach for moment, _a in near)]
        number = None if rivals else address_of(near[0][1])  # an email is only ever sent via your Shortcut
        if number:
            found[item.id] = number
    return found


class SourceStore:
    def __init__(self, db: sqlite3.Connection):
        self.db = db
        self.db.executescript(SCHEMA)

    def save(self, numbers: dict[int, str]) -> None:
        """First pairing wins: an existing number is never overwritten."""
        with self.db:
            self.db.executemany("INSERT OR IGNORE INTO sources (notification_id, number) VALUES (?, ?)",
                                list(numbers.items()))

    def by_id(self) -> dict[int, str]:
        """Notification id -> the number that text came from."""
        return dict(self.db.execute("SELECT notification_id, number FROM sources"))

    def known(self) -> set[int]:
        return {row[0] for row in self.db.execute("SELECT notification_id FROM sources")}

    def entries(self) -> list[tuple[str, str, str]]:
        """Saved pairings in the inbox list's shape: (name, number, MAP time)."""
        rows = self.db.execute(
            "SELECT s.number, n.posted_at FROM sources s JOIN notifications n ON n.id = s.notification_id")
        found = []
        for number, posted in rows:
            try:
                found.append(("", number, datetime.fromisoformat(posted[:19]).strftime("%Y%m%dT%H%M%S")))
            except ValueError:
                continue
        return found

    def purge_orphans(self) -> int:
        with self.db:
            return self.db.execute(
                "DELETE FROM sources WHERE notification_id NOT IN (SELECT id FROM notifications)").rowcount

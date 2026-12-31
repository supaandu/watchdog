"""Whether the iPhone has stopped answering for messages while notifications still flow.

The iPhone sometimes stops offering its messages and contacts connection to this PC while its
notification connection keeps working. Only turning Bluetooth off and on on the iPhone fixes it,
so the best this app can do is notice and say so. Only the messages service counts: the
listener's inbox reads and the window's sends write here (contacts are a separate service and
can work while messages do not). Refusals count per connection: toggling Bluetooth reconnects,
which starts the count again, so the warning goes away as soon as the user follows it.
"""
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta

from status import LinkView

SCHEMA = """
CREATE TABLE IF NOT EXISTS phone_health (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    refused_since TEXT NOT NULL,
    refused_last TEXT NOT NULL
);
"""
CONFIRM_AFTER = timedelta(minutes=1)  # two refusals this far apart: not a blip after a reconnect
STUCK_TEXT = "The iPhone stopped answering for messages. On your iPhone, turn Bluetooth off and on."
SEND_REFUSED_TEXT = ("The iPhone refused it. On your iPhone, turn Bluetooth off and on. "
                     "If that doesn't help, check the switches under this PC in its Bluetooth settings.")
REFUSAL_MARKS = ("does not offer", "-2147014788", "WinError 10108")  # bt_link's wording, WSASERVICE_NOT_FOUND


@dataclass(frozen=True)
class Refusals:
    since: str
    last: str


def is_refusal(error: str) -> bool:
    """The phone answered 'no such service', as opposed to a timeout or another failure."""
    return any(mark in error for mark in REFUSAL_MARKS)


def stuck_text(refusals: Refusals | None, link: LinkView) -> str | None:
    """The warning to show, or None. Only while notifications flow (otherwise the phone is just
    away), and only for refusals since the current connection began."""
    if refusals is None or link.kind != "flowing" or link.since is None or refusals.since < link.since:
        return None
    span = datetime.fromisoformat(refusals.last) - datetime.fromisoformat(refusals.since)
    return STUCK_TEXT if abs(span) >= CONFIRM_AFTER else None  # abs: the clock may have moved back


class PhoneHealthStore:
    def __init__(self, db: sqlite3.Connection):
        self.db = db
        self.db.executescript(SCHEMA)

    def refused(self, now: datetime, link_since: str | None) -> None:
        """link_since: when the current connection began; older refusals are forgotten."""
        at = now.isoformat(timespec="seconds")
        with self.db:
            self.db.execute(
                "INSERT INTO phone_health (id, refused_since, refused_last) VALUES (1, ?, ?) "
                "ON CONFLICT (id) DO UPDATE SET refused_last = excluded.refused_last, "
                "refused_since = CASE WHEN refused_since < ? THEN excluded.refused_since "
                "ELSE refused_since END", (at, at, link_since or ""))

    def answered(self) -> None:
        with self.db:
            self.db.execute("DELETE FROM phone_health")

    def read(self) -> Refusals | None:
        row = self.db.execute("SELECT refused_since, refused_last FROM phone_health WHERE id = 1").fetchone()
        return Refusals(row[0], row[1]) if row else None

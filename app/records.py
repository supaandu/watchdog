"""What the app keeps about one iPhone notification."""
import hashlib
from dataclasses import dataclass
from datetime import datetime

import ancs_protocol as ancs

PHONE_DATE = "%Y%m%dT%H%M%S"


@dataclass(frozen=True)
class Notification:
    connection: int  # which Bluetooth session delivered it; ANCS uids are only unique within one
    uid: int
    app: str
    title: str
    subtitle: str
    message: str
    posted_at: str  # phone clock, ISO 8601 when readable
    received_at: str  # PC clock, ISO 8601
    silent: bool
    pre_existing: bool

    @property
    def fingerprint(self) -> str:
        """Same notification replayed after a reconnect gives the same value."""
        key = "\x1f".join((self.app, self.posted_at, self.title, self.subtitle, self.message))
        return hashlib.sha256(key.encode("utf-8")).hexdigest()


def phone_time(raw: str) -> str:
    try:
        return datetime.strptime(raw, PHONE_DATE).isoformat()
    except ValueError:
        return raw


def from_ancs(event: ancs.Event, attrs: dict[int, str], connection: int, received: datetime) -> Notification:
    return Notification(
        connection=connection, uid=event.uid, app=attrs[ancs.APP_ID], title=attrs[ancs.TITLE],
        subtitle=attrs[ancs.SUBTITLE], message=attrs[ancs.MESSAGE], posted_at=phone_time(attrs[ancs.DATE]),
        received_at=received.isoformat(timespec="seconds"), silent=event.silent,
        pre_existing=event.pre_existing)

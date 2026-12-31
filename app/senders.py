"""Which number each recent text actually came from, read from the iPhone's inbox list.

Notifications carry only a display name, and the inbox list (the 10 newest received
messages) names senders only by number. Both carry the time the phone received the
message, to the second, so a notification is paired with its number by that time.
Only an unambiguous match counts. Kept in memory only.
"""
from datetime import datetime, timedelta

from mapmsg import normalize_number

UNADDRESSABLE = "unaddressable:"  # e.g. an iMessage from an email: kept so collisions are seen


def map_time(raw: str) -> str | None:
    """MAP's '20261223T224000' (maybe with a zone) -> '2026-12-23T22:40:00'."""
    try:
        return datetime.strptime(raw[:15], "%Y%m%dT%H%M%S").isoformat()
    except ValueError:
        return None


def _shifted(moment: str, seconds: int) -> str | None:
    try:
        return (datetime.fromisoformat(moment[:19]) + timedelta(seconds=seconds)).isoformat()
    except ValueError:
        return None


def _address(raw: str) -> str:
    try:
        return normalize_number(raw)
    except ValueError:
        return UNADDRESSABLE + raw


class SenderDirectory:
    def __init__(self, by_time: dict[str, frozenset[str]] | None = None):
        self._by_time = dict(by_time or {})

    def merged(self, entries: list[tuple[str, str, str]]) -> "SenderDirectory":
        by_time = dict(self._by_time)
        for _name, address, when in entries:
            moment = map_time(when)
            if moment is not None:
                by_time[moment] = by_time.get(moment, frozenset()) | {_address(address)}
        return SenderDirectory(by_time)

    def _at(self, moment: str | None) -> frozenset[str]:
        return self._by_time.get(moment, frozenset()) if moment else frozenset()

    def address_for(self, posted: str) -> str | None:
        """The number of the one text received at this time; exact second first, then ±1 s."""
        if not posted:
            return None
        found = self._at(_shifted(posted, 0))
        if not found:
            found = self._at(_shifted(posted, -1)) | self._at(_shifted(posted, 1))
        if len(found) != 1:
            return None
        address = next(iter(found))
        return None if address.startswith(UNADDRESSABLE) else address

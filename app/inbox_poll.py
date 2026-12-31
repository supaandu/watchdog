"""The listener's regular read of the iPhone's inbox list.

Saves texts that never made a notification (chat open on the phone) and pairs text
notifications with the number they came from, even while the window is closed.
"""
from ios_text import TEXTS_APP  # the inbox list holds 10 texts; older notifications cannot match
import asyncio
import logging
import sqlite3
from collections.abc import Callable
from datetime import datetime, timedelta

import phone_ops
from bt_link import MAP_MAS, STEP_SECONDS, BluetoothLink, find_one
from inbox_schedule import InboxSchedule
from inbox_store import InboxStore
from map_client import MapClient, MapError
from mapmsg import MAS_TARGET
from phone_health import PhoneHealthStore, is_refusal
from phone_lock import Busy, helper_waiting, phone_lock
from status import StatusStore
from sources import SourceStore, pair_new
from store import Store

READ_LIMIT_SECONDS = 30  # well under the 45 s a send waits for the lock
PAIR_BACK = timedelta(days=1)
UNPAIRED_WINDOW = timedelta(minutes=10)
log = logging.getLogger("watchdog.inbox")


async def read_listing():
    service = await find_one(MAP_MAS, "messages")
    link = await BluetoothLink.open(service, step_timeout=STEP_SECONDS)
    client = MapClient(link, target=MAS_TARGET)
    try:
        await client.connect()
        listed = await phone_ops.read_inbox(client)
        try:
            await client.disconnect()
        except (MapError, OSError, ValueError):
            pass
        return listed
    finally:
        link.close()


def record(store: Store, listed, now: datetime) -> tuple[int, int]:
    """Save inbox texts and new pairings. Returns (new inbox texts, new pairings)."""
    added = InboxStore(store.db).save(listed, now.isoformat(timespec="seconds"))
    sources = SourceStore(store.db)
    recent = store.between((now - PAIR_BACK).isoformat(timespec="seconds"), now.isoformat(timespec="seconds"))
    found = pair_new(recent, sources.known(), [(i.sender, i.address, i.datetime, i.subject) for i in listed])
    sources.save(found)
    return added, len(found)


async def locked_read():
    """One inbox read, holding the phone lock; Busy if a send or contacts job has it or wants it."""
    if helper_waiting():
        raise Busy("the window is about to use the phone")
    with phone_lock(0):
        return await asyncio.wait_for(read_listing(), READ_LIMIT_SECONDS)


def session_read(session):
    """Read over the listener's long-lived message connection. While it is down, fail with its
    reason instead of opening a one-off connection: churn is what that connection avoids."""
    async def read():
        return await session.use(phone_ops.read_inbox)
    return read


def unpaired_recent(store: Store, now: datetime) -> bool:
    """A one-to-one text from the last few minutes still has no number."""
    since = (now - UNPAIRED_WINDOW).isoformat(timespec="seconds")
    known = SourceStore(store.db).known()
    return any(item.id not in known and item.notification.app == TEXTS_APP and not item.notification.subtitle
               and not item.notification.pre_existing
               for item in store.between(since, now.isoformat(timespec="seconds")))


class InboxReader:
    """Feeds the schedule from what the listener sees, and reads when it is due."""

    def __init__(self, store: Store, read=locked_read):
        self.store, self.read = store, read
        self.health, self.status = PhoneHealthStore(store.db), StatusStore(store.db)
        self.schedule = InboxSchedule()
        self.was_connected = False
        self.last_text_id = self._latest_text_id()

    def _latest_text_id(self) -> int:
        row = self.store.db.execute(
            "SELECT MAX(id) FROM notifications WHERE app = ? AND pre_existing = 0", (TEXTS_APP,)).fetchone()
        return row[0] or 0

    async def step(self, now: datetime, connected: bool) -> None:
        if connected != self.was_connected:
            self.was_connected = connected
            self.schedule.connected(now) if connected else self.schedule.disconnected(now)
            if connected and self._refusing():
                self.schedule.recheck_soon(now)  # e.g. the user just toggled the iPhone's Bluetooth
        latest = self._latest_text_id()
        if latest > self.last_text_id:
            self.last_text_id = latest
            self.schedule.new_text(now)
        if not self.schedule.due(now):
            return
        try:
            listed = await self.read()
        except Busy:
            return  # a send is using the phone; try again on a later step
        except Exception as error:  # Bluetooth hiccups, the switch off, the phone not answering
            self.schedule.failed(now)
            log.info("inbox not read (next try in a few minutes): %s", str(error) or type(error).__name__)
            if is_refusal(str(error)):
                self._note(self._refused, now)
            return
        self._note(self.health.answered)
        try:
            added, paired = record(self.store, listed, now)
            unpaired = unpaired_recent(self.store, now)
        except Exception as error:  # e.g. the database is busy: back off rather than reread every step
            self.schedule.failed(now)
            log.warning("inbox read but not saved: %s", type(error).__name__)
            return
        if added or paired:
            log.info("inbox read: %d new texts seen, %d notifications paired", added, paired)
        self.schedule.succeeded(now, unpaired=unpaired)

    def _refused(self, now: datetime) -> None:
        status = self.status.read()
        self.health.refused(now, status.changed_at if status else None)

    def _refusing(self) -> bool:
        try:
            return self.health.read() is not None
        except sqlite3.Error:
            return False

    @staticmethod
    def _note(write: Callable[..., None], *args: object) -> None:
        """Phone health is a hint for the window: a busy database must not stop the reads."""
        try:
            write(*args)
        except sqlite3.Error as error:
            log.warning("phone health not saved: %s", type(error).__name__)

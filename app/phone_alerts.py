"""What the listener does with the iPhone's pushed alerts (MAP event reports).

Logs each alert's type and folder (never handles, names or text), saves it, settles our
sends from sent/failed alerts, and reads the inbox soon after a new message arrives, which
also catches texts that made no notification (their chat was open or muted on the phone).
"""
import logging
import sqlite3
from collections.abc import Callable
from datetime import datetime

from mns import Event
from phone_events import PhoneEventStore, apply_outcomes

log = logging.getLogger("watchdog.alerts")


class PhoneAlerts:
    def __init__(self, db: sqlite3.Connection, inbox=None, clock: Callable[[], datetime] = datetime.now):
        self.db, self.inbox, self.clock = db, inbox, clock

    def __call__(self, kind: str, events: tuple[Event, ...] = ()) -> None:
        if kind != "event":
            log.info("message channel: %s", kind)
            return
        now = self.clock()
        log.info("phone alert: %s", ", ".join(f"{e.type} ({e.folder})" for e in events) or "empty")
        if self.inbox is not None and any(e.type == "NewMessage" and e.folder == "inbox" for e in events):
            self.inbox.schedule.new_text(now)
        try:
            PhoneEventStore(self.db).record(events, now.isoformat(timespec="seconds"))
            settled = apply_outcomes(self.db)
        except sqlite3.Error as error:
            log.warning("phone alert not saved: %s", type(error).__name__)
            return
        if settled:
            log.info("phone alert settled %d send(s)", settled)

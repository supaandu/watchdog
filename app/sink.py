"""Connects an ANCS session to the store. Logs metadata only, never names or message text."""
import logging
from collections.abc import Callable
from datetime import datetime

import ancs_protocol as ancs
from group_chat import TEXTS_APP, is_trigger
from records import from_ancs
from store import Store

log = logging.getLogger("watchdog.sink")


class StoreSink:
    def __init__(self, store: Store, connection: int, clock: Callable[[], datetime] = datetime.now):
        self.store, self.connection, self.clock = store, connection, clock

    def on_added(self, event: ancs.Event, attrs: dict[int, str], arrived: datetime) -> None:
        item = from_ancs(event, attrs, self.connection, arrived)
        if item.app == TEXTS_APP and is_trigger(item.message):
            log.info("group-reply trigger to yourself uid=%d: not stored", item.uid)
            return
        is_new = self.store.save(item)
        log.info("%s %s uid=%d chars=%d silent=%s replay=%s",
                 "new" if is_new else "known", item.app, item.uid, len(item.message),
                 item.silent, item.pre_existing)

    def on_removed(self, uid: int) -> None:
        at = self.clock().isoformat(timespec="seconds")
        if self.store.mark_removed(self.connection, uid, at):
            log.info("removed on phone uid=%d", uid)

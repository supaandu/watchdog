import struct
from datetime import datetime

import ancs_protocol as ancs
from sink import StoreSink
from store import Store

ATTRS = {ancs.APP_ID: "com.apple.MobileSMS", ancs.TITLE: "Sam", ancs.SUBTITLE: "",
         ancs.MESSAGE: "secret plans", ancs.MESSAGE_SIZE: "12", ancs.DATE: "20261223T180000"}


def event(kind=0, uid=4):
    return ancs.parse_event(bytes([kind, 0, 4, 1]) + struct.pack("<I", uid))


def test_added_then_removed_is_stored_and_logged_without_text(caplog):
    caplog.set_level("INFO")
    with Store(":memory:") as store:
        sink = StoreSink(store, connection=1, clock=lambda: datetime(2026, 12, 23, 18, 5))
        sink.on_added(event(), ATTRS, datetime(2026, 12, 23, 18, 0, 3))
        sink.on_removed(4)
        (item,) = store.recent(10)
    assert item.notification.message == "secret plans"
    assert item.removed_at == "2026-12-23T18:05:00"
    assert "secret" not in caplog.text and "Sam" not in caplog.text
    assert "com.apple.MobileSMS" in caplog.text

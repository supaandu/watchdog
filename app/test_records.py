import struct
from datetime import datetime

import ancs_protocol as ancs
from records import from_ancs


def attrs(date="20261223T180000"):
    return {ancs.APP_ID: "com.apple.MobileSMS", ancs.TITLE: "Sam", ancs.SUBTITLE: "",
            ancs.MESSAGE: "hi", ancs.MESSAGE_SIZE: "2", ancs.DATE: date}


def event(flags=0, uid=5):
    return ancs.parse_event(bytes([0, flags, 4, 1]) + struct.pack("<I", uid))


def test_converts_phone_date_and_flags():
    item = from_ancs(event(flags=1), attrs(), connection=9, received=datetime(2026, 12, 23, 18, 0, 4))
    assert (item.uid, item.connection, item.silent, item.pre_existing) == (5, 9, True, False)
    assert (item.posted_at, item.received_at) == ("2026-12-23T18:00:00", "2026-12-23T18:00:04")


def test_unreadable_phone_date_is_kept_as_sent():
    item = from_ancs(event(), attrs(date="garbled"), connection=1, received=datetime(2026, 12, 23))
    assert item.posted_at == "garbled"


def test_fingerprint_ignores_link_details_but_not_content():
    one = from_ancs(event(uid=1), attrs(), connection=1, received=datetime(2026, 12, 23))
    two = from_ancs(event(flags=4, uid=2), attrs(), connection=2, received=datetime(2026, 12, 24))
    assert one.fingerprint == two.fingerprint
    other = from_ancs(event(), {**attrs(), ancs.MESSAGE: "bye"}, connection=1, received=datetime(2026, 12, 23))
    assert other.fingerprint != one.fingerprint

import sqlite3

import pytest

from group_chat import GroupSend
from group_store import GroupStore
from prefs import PrefStore


@pytest.fixture
def db():
    return sqlite3.connect(":memory:")


def test_a_group_starts_unknown_and_unconfirmed(db):
    assert GroupStore(db).members("Roommates") == ((), None)


def test_confirmed_members_are_kept_with_the_time(db):
    store = GroupStore(db)
    store.confirm("Roommates", ["Riley", "jo ", "Jo"], "2026-12-27T14:00:00")
    assert store.members("Roommates") == (("jo", "Riley"), "2026-12-27T14:00:00")
    assert store.all_members() == {"Roommates": ("jo", "Riley")}
    store.confirm("Roommates", ["Riley"], "2026-12-27T15:00:00")  # someone removed
    assert store.members("Roommates") == (("Riley",), "2026-12-27T15:00:00")


def test_group_sends_keep_where_a_stray_reply_went_and_can_be_purged(db):
    store = GroupStore(db)
    store.record_send(7, "Roommates", ["Riley", "Jo"], "2026-12-27T14:00:00")
    store.record_send(8, "Other", ["A", "B"], "2026-12-01T14:00:00")
    store.set_stray(7, "people:x")
    assert store.sends_since("2026-12-20T00:00:00") == [GroupSend(7, "Roommates", ("Jo", "Riley"),
                                                                  "2026-12-27T14:00:00", "people:x")]
    assert store.purge_sends(before="2026-12-20T00:00:00") == 1


def test_own_number_is_checked_and_saved(db):
    prefs = PrefStore(db)
    assert prefs.own_number() is None
    prefs.set_own_number("+1 (555) 123-4567")
    assert prefs.own_number() == "+15551234567"
    with pytest.raises(ValueError):
        prefs.set_own_number("not a number")
    prefs.set_own_number("")
    assert prefs.own_number() is None


def test_the_group_reply_secret_is_made_once_and_kept(db):
    prefs = PrefStore(db)
    token = prefs.group_token()
    assert len(token) == 6 and prefs.group_token() == token

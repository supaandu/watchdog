from dataclasses import replace

import pytest

from records import Notification
from store import Store

BASE = Notification(connection=1, uid=7, app="com.apple.MobileSMS", title="Sam", subtitle="",
                    message="dinner at 7?", posted_at="2026-12-23T18:00:00",
                    received_at="2026-12-23T18:00:04", silent=False, pre_existing=False)


@pytest.fixture
def store():
    with Store(":memory:") as opened:
        yield opened


def test_new_notification_is_saved_once(store):
    assert store.save(BASE) is True
    assert [item.notification for item in store.recent(10)] == [BASE]


def test_replay_after_reconnect_is_not_duplicated_and_follows_the_new_uid(store):
    store.save(BASE)
    replay = replace(BASE, connection=2, uid=3, pre_existing=True, received_at="2026-12-23T19:00:00")
    assert store.save(replay) is False
    assert len(store.recent(10)) == 1
    assert store.mark_removed(connection=2, uid=3, at="2026-12-23T19:05:00") is True


def test_removed_on_phone_is_marked_with_time(store):
    store.save(BASE)
    assert store.mark_removed(connection=1, uid=7, at="2026-12-23T18:01:00") is True
    assert store.recent(10)[0].removed_at == "2026-12-23T18:01:00"


def test_removal_from_another_connection_does_not_match(store):
    store.save(BASE)
    assert store.mark_removed(connection=2, uid=7, at="2026-12-23T18:01:00") is False


def test_replay_of_a_removed_notification_reopens_it(store):
    store.save(BASE)
    store.mark_removed(connection=1, uid=7, at="2026-12-23T18:01:00")
    store.save(replace(BASE, connection=2, uid=1, pre_existing=True))
    assert store.recent(10)[0].removed_at is None


def test_modified_notification_updates_in_place(store):
    store.save(BASE)
    edited = replace(BASE, message="dinner at 8?")
    assert store.save(edited) is False
    assert [item.notification.message for item in store.recent(10)] == ["dinner at 8?"]


def test_recent_is_newest_first_and_limited(store):
    for uid in range(3):
        store.save(replace(BASE, uid=uid, message=f"m{uid}", received_at=f"2026-12-23T18:0{uid}:00"))
    assert [item.notification.message for item in store.recent(2)] == ["m2", "m1"]


def test_purge_deletes_only_old_rows(store):
    store.save(replace(BASE, uid=1, message="old", received_at="2026-11-01T00:00:00"))
    store.save(replace(BASE, uid=2, message="new", received_at="2026-12-23T00:00:00"))
    assert store.purge(before="2026-12-01T00:00:00") == 1
    assert [item.notification.message for item in store.recent(10)] == ["new"]


def test_between_returns_rows_received_in_the_window_oldest_first(store):
    for uid, at in enumerate(["2026-12-23T13:59:59", "2026-12-23T14:00:00", "2026-12-23T14:30:00",
                              "2026-12-23T15:00:01"]):
        store.save(replace(BASE, uid=uid, message=f"m{uid}", received_at=at))
    got = store.between(start="2026-12-23T14:00:00", end="2026-12-23T15:00:00")
    assert [item.notification.message for item in got] == ["m1", "m2"]


def test_between_skips_old_backlog_first_seen_after_a_reconnect(store):
    store.save(replace(BASE, uid=1, message="old backlog", pre_existing=True,
                       posted_at="2026-12-23T09:00:00", received_at="2026-12-23T14:20:00"))
    store.save(replace(BASE, uid=2, message="sent during", pre_existing=True,
                       posted_at="2026-12-23T14:10:00", received_at="2026-12-23T14:20:00"))
    got = store.between(start="2026-12-23T14:00:00", end="2026-12-23T15:00:00")
    assert [item.notification.message for item in got] == ["sent during"]

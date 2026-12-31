import sqlite3

import pytest

from sent import SentStore


@pytest.fixture
def sent():
    return SentStore(sqlite3.connect(":memory:"))


def test_add_starts_as_sending(sent):
    sent_id = sent.add("Adrian Sorel", "+15551234567", "on my way", "2026-12-23T19:00:00")
    [item] = sent.between("2026-12-23T18:00:00", "2026-12-23T20:00:00")
    assert item.id == sent_id and item.status == "sending"
    assert (item.name, item.number, item.text) == ("Adrian Sorel", "+15551234567", "on my way")


def test_set_status_updates(sent):
    sent_id = sent.add("A", "123", "hi", "2026-12-23T19:00:00")
    sent.set_status(sent_id, "sent")
    assert sent.between("2026-12-23T00:00:00", "2026-12-24T00:00:00")[0].status == "sent"


def test_set_status_rejects_unknown_values(sent):
    sent_id = sent.add("A", "123", "hi", "2026-12-23T19:00:00")
    with pytest.raises(ValueError):
        sent.set_status(sent_id, "bogus")


def test_between_is_inclusive_and_ordered(sent):
    sent.add("A", "1", "late", "2026-12-23T19:30:00")
    sent.add("A", "1", "early", "2026-12-23T19:00:00")
    sent.add("A", "1", "outside", "2026-12-23T21:00:00")
    items = sent.between("2026-12-23T19:00:00", "2026-12-23T19:30:00")
    assert [i.text for i in items] == ["early", "late"]


def test_stale_sending_becomes_unknown(sent):
    old = sent.add("A", "1", "old", "2026-12-23T19:00:00")
    new = sent.add("A", "1", "new", "2026-12-23T19:04:30")
    assert sent.expire_sending(before="2026-12-23T19:02:00") == 1
    statuses = {i.id: i.status for i in sent.between("2026-12-23T00:00:00", "2026-12-24T00:00:00")}
    assert statuses == {old: "unknown", new: "sending"}


def test_purge_removes_old(sent):
    sent.add("A", "1", "old", "2026-11-01T00:00:00")
    sent.add("A", "1", "new", "2026-12-23T00:00:00")
    assert sent.purge(before="2026-12-01T00:00:00") == 1


def test_get_returns_one_or_none(sent):
    sent_id = sent.add("A", "1", "hi", "2026-12-23T19:00:00")
    assert sent.get(sent_id).text == "hi" and sent.get(999) is None

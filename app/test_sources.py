from dataclasses import replace

import pytest

from records import Notification
from senders import SenderDirectory
from sources import SourceStore
from store import Store

NOTE = Notification(connection=1, uid=1, app="com.apple.MobileSMS", title="Sam", subtitle="", message="hi",
                    posted_at="2026-12-23T22:40:00", received_at="2026-12-23T22:40:03", silent=False,
                    pre_existing=False)


@pytest.fixture
def store():
    with Store(":memory:") as s:
        yield s


def ids(store):
    return [item.id for item in store.recent(10)][::-1]


def test_saved_sources_come_back_as_directory_evidence(store):
    store.save(NOTE)
    store.save(replace(NOTE, uid=2, posted_at="2026-12-23T22:41:00", message="b"))
    first, second = ids(store)
    sources = SourceStore(store.db)
    sources.save({first: "+15551234567", second: "+15559990000"})
    directory = SenderDirectory().merged(sources.entries())
    assert directory.address_for("2026-12-23T22:40:00") == "+15551234567"
    assert directory.address_for("2026-12-23T22:41:00") == "+15559990000"


def test_saving_again_keeps_the_first_number(store):
    store.save(NOTE)
    (only,) = ids(store)
    sources = SourceStore(store.db)
    sources.save({only: "+15551234567"})
    sources.save({only: "+15550000000"})
    assert [e[1] for e in sources.entries()] == ["+15551234567"]
    assert sources.known() == {only}


def test_sources_of_purged_notifications_are_dropped(store):
    store.save(NOTE)
    (only,) = ids(store)
    sources = SourceStore(store.db)
    sources.save({only: "+15551234567"})
    store.purge(before="2026-12-24T00:00:00")
    assert sources.purge_orphans() == 1 and sources.entries() == []


def test_pairing_needs_a_listed_time_range_and_one_address_nearby():
    from types import SimpleNamespace
    from sources import pair_new
    def item(i, posted):
        return SimpleNamespace(id=i, notification=replace(NOTE, posted_at=posted))
    listed = [("", "+15551234567", "20261223T224000", "hi"), ("", "+15559990000", "20261223T224500", "hi")]
    found = pair_new([item(1, "2026-12-23T22:40:02"), item(2, "2026-12-23T22:45:00"),
                      item(3, "2026-12-23T22:30:00")], set(), listed)
    assert found == {2: "+15559990000"}  # 2 s off is too far; 22:30 is older than the list


def test_a_text_from_an_email_is_paired_to_that_email_and_reaches_the_reply_box():
    from types import SimpleNamespace
    from contacts import ContactBook
    from grouping import SenderGroup
    from pbap import Contact
    from reply_target import GroupContext, choose_target
    from types import MappingProxyType
    from sources import pair_new
    item = SimpleNamespace(id=7, notification=replace(NOTE, title="Bob", posted_at="2026-12-23T22:40:00"))
    found = pair_new([item], set(), [("", "+15550000000", "20261223T223000", "old"), ("", "Bob@Mail.com", "20261223T224000", "hi")])
    assert found == {7: "bob@mail.com"}
    bob = SenderGroup("Bob", (item,), ())
    book = ContactBook([Contact("Bob", ("+15551110000",))])
    target = choose_target(bob, SenderDirectory(), book, "", found, GroupContext("+15550001111", MappingProxyType({})))
    assert target.number == "bob@mail.com" and "check it's theirs" in target.note


def _item(i, posted, message="hi"):
    from types import SimpleNamespace
    return SimpleNamespace(id=i, notification=replace(NOTE, posted_at=posted, message=message))


def test_pairing_allows_one_second_of_clock_difference_when_the_words_agree():
    from sources import pair_new
    listed = [("", "+15550000000", "20261223T223000", "old"), ("", "+15551234567", "20261223T224000", "hi")]
    assert pair_new([_item(1, "2026-12-23T22:40:01")], set(), listed) == {1: "+15551234567"}


def test_pairing_needs_the_words_to_agree():
    from sources import pair_new
    listed = [("", "+15551234567", "20261223T224000", "something else")]
    assert pair_new([_item(1, "2026-12-23T22:40:00")], set(), listed) == {}


def test_a_busy_group_second_is_never_paired_to_the_wrong_person():
    # Sam's notification at :35; Quinn's different text is listed at :35, Sam's own copy at :36.
    from sources import pair_new
    listed = [("", "+15550000000", "20261229T222900", "old"),
              ("", "+15550000001", "20261229T222935", "quinn's text"), ("", "+15551234567", "20261229T222936", "hi")]
    assert pair_new([_item(1, "2026-12-29T22:29:35")], set(), listed) == {1: "+15551234567"}


def test_two_notifications_with_the_same_words_near_one_listed_copy_are_not_paired():
    # Morgan's "ok" at :35 and Sam's "ok" at :36; only Sam's copy is listed.
    from sources import pair_new
    listed = [("", "+15550000000", "20261229T222900", "old"), ("", "+15551234567", "20261229T222936", "ok")]
    notes = [_item(1, "2026-12-29T22:29:35", "ok"), _item(2, "2026-12-29T22:29:36", "ok")]
    assert pair_new(notes, set(), listed) == {}


def test_two_numbers_with_the_same_words_are_not_paired():
    from sources import pair_new
    listed = [("", "+15550000000", "20261229T222900", "old"), ("", "+15550000001", "20261229T222935", "ok"),
              ("", "+15551234567", "20261229T222936", "ok")]
    assert pair_new([_item(1, "2026-12-29T22:29:35", "ok")], set(), listed) == {}


def test_a_notification_at_the_edge_of_the_list_is_not_paired():
    # Its own copy, 1 s earlier, may already have left the 10-item list.
    from sources import pair_new
    listed = [("", "+15551234567", "20261229T222935", "hi")]
    assert pair_new([_item(1, "2026-12-29T22:29:35")], set(), listed) == {}


def test_a_cut_off_preview_or_extra_spacing_still_pairs():
    from ios_text import PREVIEW_CHARS
    from sources import pair_new
    long = "word " * 40
    listed = [("", "+15550000000", "20261223T223000", "old"), ("", "+15551234567", "20261223T224000", long[:PREVIEW_CHARS]), ("", "+15559990000", "20261223T225000", "ok ")]
    found = pair_new([_item(1, "2026-12-23T22:40:00", long), _item(2, "2026-12-23T22:50:00", "ok")], set(), listed)
    assert found == {1: "+15551234567", 2: "+15559990000"}


def test_someone_elses_same_words_nearby_blocks_the_pairing():
    # Ann's "ok" notification at :00; Bob's "ok" is listed at :00 (chat open, no notification) and
    # Ann's own copy lags to :03. Pairing to Bob would be permanent and wrong.
    from sources import pair_new
    listed = [("", "+15550000000", "20261229T215000", "old"), ("", "+15550000002", "20261229T220000", "ok"),
              ("", "+15550000001", "20261229T220003", "ok")]
    assert pair_new([_item(1, "2026-12-29T22:00:00", "ok")], set(), listed) == {}

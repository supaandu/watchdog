from datetime import datetime

import pytest

from contacts import ContactBook
from group_chat import chat_key
from group_flow import GroupReplies, Ready
from group_store import GroupStore
from pbap import Contact
from prefs import PrefStore
from records import Notification
from sent import SentStore
from store import Store, Stored

NOW = datetime(2026, 12, 27, 15, 0)
BOOK = ContactBook([Contact("Riley", ("5551110000",)), Contact("Jo", ("5552220000",)), Contact("Kim", ("5553330000",))])


def note(uid, title, subtitle, at="2026-12-27T14:00:00"):
    return Notification(connection=1, uid=uid, app="com.apple.MobileSMS", title=title, subtitle=subtitle,
                        message="hi", posted_at=at, received_at=at, silent=False, pre_existing=False)


def key_of(title, subtitle):
    return chat_key(Stored(1, note(1, title, subtitle), None))


@pytest.fixture
def setup(tmp_path):
    store = Store(str(tmp_path / "t.db"))
    prefs = PrefStore(store.db)
    prefs.set_own_number("5550001111")
    asked = []
    replies = GroupReplies(GroupStore(store.db), prefs, store, SentStore(store.db),
                           lambda chat, plan: asked.append(plan) or [*plan.members, "Kim"])
    return store, prefs, replies, asked


def test_without_your_number_nothing_is_sent(setup):
    _, prefs, replies, _ = setup
    prefs.set_own_number("")
    assert "one-time setup" in replies.prepare("Roommates", "hi", BOOK, NOW)


def test_first_reply_to_a_named_group_asks_then_sends_with_the_secret(setup):
    store, prefs, replies, asked = setup
    store.save(note(1, "Riley", "Roommates"))
    store.save(note(2, "Jo", "Roommates"))
    ready = replies.prepare("Roommates", "on my way", BOOK, NOW)
    assert len(asked) == 1 and asked[0].members == ("Jo", "Riley")
    assert ready == Ready("5550001111", f"#grp{prefs.group_token()} 5552220000,5553330000,5551110000 on my way",
                          ("Jo", "Kim", "Riley"))
    assert isinstance(replies.prepare("Roommates", "again", BOOK, NOW), Ready) and len(asked) == 1


def test_nothing_is_saved_for_a_group_when_you_cancel(setup):
    store, prefs, replies, _ = setup
    store.save(note(1, "Riley", "Roommates"))
    replies.ask_members = lambda chat, plan: None
    assert replies.prepare("Roommates", "hi", BOOK, NOW) == ""
    assert replies.groups.members("Roommates") == ((), None)


def test_someone_new_posting_means_you_are_asked_again(setup):
    store, _, replies, asked = setup
    replies.groups.confirm("Roommates", ["Jo", "Riley"], "2026-12-27T13:00:00")
    store.save(note(1, "Kim", "Roommates", at="2026-12-27T14:30:00"))
    assert isinstance(replies.prepare("Roommates", "hi", BOOK, NOW), Ready)
    assert len(asked) == 1 and asked[0].new == ("Kim",)


def test_an_unnamed_group_asks_once_too(setup):
    store, _, replies, asked = setup
    store.save(note(1, "Riley", "To you, Jo & Kim"))
    key = key_of("Riley", "To you, Jo & Kim")
    replies.ask_members = lambda chat, plan: asked.append(plan) or list(plan.members)
    assert isinstance(replies.prepare(key, "hi", BOOK, NOW), Ready) and len(asked) == 1
    assert isinstance(replies.prepare(key, "again", BOOK, NOW), Ready) and len(asked) == 1


def test_an_unnamed_group_not_fully_listed_is_refused(setup):
    store, _, replies, _ = setup
    store.save(note(1, "Riley", "To you, Jo & 3 others"))
    assert "didn't list everyone" in replies.prepare(key_of("Riley", "To you, Jo & 3 others"), "hi", BOOK, NOW)


def test_a_member_with_no_number_stops_the_send_with_a_reason(setup):
    store, _, replies, _ = setup
    replies.groups.confirm("Roommates", ["Riley", "Stranger"], "2026-12-27T13:00:00")
    result = replies.prepare("Roommates", "hi", BOOK, NOW)
    assert isinstance(result, str) and "Stranger" in result


def stray_setup(replies, store, status="sent"):
    sent_id = replies.sent.add("group:Roommates", "5550001111", "hi", "2026-12-27T14:10:00")
    replies.sent.set_status(sent_id, status)
    replies.groups.record_send(sent_id, "Roommates", ["Jo", "Riley"], "2026-12-27T14:10:00")
    store.save(note(2, "Jo", "To you & Riley", at="2026-12-27T14:20:00"))
    return sent_id


def test_a_stray_reply_is_shown_where_it_went_and_flagged_on_the_group(setup):
    store, _, replies, _ = setup
    sent_id = stray_setup(replies, store)
    context = replies.context(NOW)
    assert context.strays == {"Roommates": "Jo & Riley"}
    assert context.stray_sends == {sent_id: key_of("Jo", "To you & Riley")}


def test_a_stray_reply_stays_where_it_went_after_a_week(setup):
    store, _, replies, _ = setup
    sent_id = stray_setup(replies, store)
    replies.context(NOW)
    later = replies.context(datetime(2027, 1, 10, 12, 0))
    assert later.stray_sends == {sent_id: key_of("Jo", "To you & Riley")}


def test_failed_sends_are_never_strays(setup):
    store, _, replies, _ = setup
    stray_setup(replies, store, status="failed")
    assert replies.context(NOW).stray_sends == {}


def test_fixing_the_members_clears_the_warning_but_keeps_the_reply_where_it_went(setup):
    store, _, replies, _ = setup
    sent_id = stray_setup(replies, store)
    replies.groups.confirm("Roommates", ["Jo", "Riley", "Kim"], "2026-12-27T14:30:00")
    context = replies.context(NOW)
    assert context.strays == {} and sent_id in context.stray_sends
    assert context.members["Roommates"] == ("Jo", "Kim", "Riley")


def test_a_member_given_an_email_is_sent_there_but_shown_and_recorded_by_name(setup):
    store, prefs, replies, _ = setup
    store.save(note(1, "Riley", "Roommates"))
    replies.ask_members = lambda chat, plan: ["Jo", "Riley <riley@mail.com>"]
    ready = replies.prepare("Roommates", "hi", BOOK, NOW)
    assert ready.trigger == f"#grp{prefs.group_token()} 5552220000,riley@mail.com hi"
    assert ready.members == ("Jo", "Riley")
    assert replies.context(NOW).members["Roommates"] == ("Jo", "Riley")

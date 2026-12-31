from dataclasses import replace

import pytest

import group_chat as gc
from records import Notification
from store import Stored

BASE = Notification(connection=1, uid=1, app="com.apple.MobileSMS", title="Sam", subtitle="",
                    message="hi", posted_at="2026-12-27T14:01:00", received_at="2026-12-27T14:01:03",
                    silent=False, pre_existing=False)


def item(id_, title, subtitle, at="2026-12-27T14:01:03", app="com.apple.MobileSMS"):
    return Stored(id=id_, notification=replace(BASE, title=title, subtitle=subtitle, received_at=at, app=app),
                  removed_at=None)


@pytest.mark.parametrize("subtitle, names, others", [
    ("To you, Riley Ng & Jo Park", ("Riley Ng", "Jo Park"), 0),
    ("To you & Riley", ("Riley",), 0),
    ("To you, Riley, Jo & Kim", ("Riley", "Jo", "Kim"), 0),
    ("To you, Riley & 3 others", ("Riley",), 3),
    ("To you & 1 other", (), 1),
])
def test_unnamed_group_subtitles_list_the_other_people(subtitle, names, others):
    listed = gc.parse_unnamed(subtitle)
    assert listed.names == names and listed.others == others


@pytest.mark.parametrize("subtitle", ["", "Roommates", "To the moon", "Tomorrow & beyond"])
def test_names_and_ordinary_subtitles_are_not_unnamed_lists(subtitle):
    assert gc.parse_unnamed(subtitle) is None


def test_the_same_unnamed_group_is_one_thread_whoever_speaks():
    a = item(1, "Riley", "To you, Jo & Kim")
    b = item(2, "Jo", "To you, Riley & Kim")
    c = item(3, "Kim", "To you, Jo & Riley")
    assert gc.chat_key(a) == gc.chat_key(b) == gc.chat_key(c)
    assert gc.chat_label(gc.chat_key(a)) == "Jo, Kim & Riley"


def test_unsaved_numbers_and_commas_in_names_survive_the_key():
    key = gc.chat_key(item(1, "+1 (555) 111-0000", "To you, +1 (555) 222-0000 & Smith, MD"))
    names, others = gc.key_people(key)
    assert names == ("+1 (555) 111-0000", "+1 (555) 222-0000", "Smith, MD") and others == 0
    big = gc.chat_key(item(1, "Jo", "To you, Kim & 4 others"))
    assert gc.key_people(big) == (("Jo", "Kim"), 4) and not gc.is_complete(big)


def test_named_groups_are_keyed_by_name_and_one_to_one_has_no_chat():
    assert gc.chat_key(item(1, "Riley", "Roommates")) == "Roommates"
    assert gc.chat_key(item(1, "Riley", "")) == ""
    assert gc.chat_key(item(1, "Mum", "To you, Jo & Kim", app="com.apple.mobilephone")) == ""


def test_posters_include_everyone_who_posted_or_reacted_and_can_start_from_a_time():
    items = [item(1, "Riley", "Roommates", at="2026-12-27T10:00:00"), item(2, "Jo", "Roommates"),
             item(3, "Riley replied to you", "Roommates")]
    assert gc.posted("Roommates", items) == ("Jo", "Riley")
    assert gc.posted("Roommates", items, after="2026-12-27T12:00:00") == ("Jo", "Riley")
    assert gc.posted("Roommates", items[:1], after="2026-12-27T12:00:00") == ()


def test_trigger_text_carries_the_secret():
    assert gc.trigger_text(["+15551234567", "555-999-0000"], " on my way ", "a1b2c3") == \
        "#grpa1b2c3 +15551234567,5559990000 on my way"


@pytest.mark.parametrize("numbers, text, token", [
    ([], "hi", "a1b2c3"), (["5551234567", "+1 555 123 4567"], "hi", "a1b2c3"),
    (["Jo@Mail.com", "jo@mail.com"], "hi", "a1b2c3"), (["Jo"], "hi", "a1b2c3"),
    (["a@b.com,5551234567"], "hi", "a1b2c3"),
    (["5551234567", "5559990000"], "  ", "a1b2c3"), (["5551234567", "5559990000"], "hi", ""),
    (["5551234567", "5559990000"], "hi", "XYZ!!"),
])
def test_trigger_text_refuses_nobody_repeats_non_addresses_no_text_or_no_secret(numbers, text, token):
    with pytest.raises(ValueError):
        gc.trigger_text(numbers, text, token)


def test_trigger_text_takes_emails_and_a_single_person():
    assert gc.trigger_text(["Jo@Mail.com", "+15551234567"], "hi", "a1b2c3") == "#grpa1b2c3 jo@mail.com,+15551234567 hi"
    assert gc.trigger_text(["jo@mail.com"], "hi", "a1b2c3") == "#grpa1b2c3 jo@mail.com hi"


def test_the_shortcut_pattern_reads_back_every_trigger_we_make():
    import re
    pattern = re.compile(gc.SHORTCUT_PATTERN.format(keyword="#grpa1b2c3"))
    for to in (["jo@mail.com", "+15551234567"], ["5551234567", "5559990000"], ["kim.lee+x@mail.co.uk"]):
        match = pattern.match(gc.trigger_text(to, "line one\nline two", "a1b2c3"))
        assert match and match[1].split(",") == [a.lower() if "@" in a else a for a in to]
        assert match[2] == "line one\nline two"


def test_a_trigger_texted_to_yourself_is_recognised():
    assert gc.is_trigger("#grpa1b2c3 jo@mail.com,+15551234567 on my way")
    assert gc.is_trigger("#grpa1b2c3 jo@mail.com on my way")
    assert gc.is_trigger("#grpa1b2c3 +15551234567,5559990000 on my way")
    assert gc.is_trigger("#grp +15551234567,5559990000 hi")
    assert not gc.is_trigger("#grp is a hashtag") and not gc.is_trigger("hello")
    assert not gc.is_trigger("#grp lol see you there") and not gc.is_trigger("#grp 5 cats lol")


def send(at="2026-12-27T14:00:00"):
    return gc.GroupSend(sent_id=7, chat="Roommates", names=("Jo", "Riley"), sent_at=at)


def test_a_reply_that_reached_a_new_separate_thread_is_spotted():
    stray_thread = item(5, "Jo", "To you & Riley", at="2026-12-27T14:03:00")
    assert gc.stray_reply(send(), [stray_thread, item(6, "Riley", "Roommates", at="2026-12-27T14:04:00")]) == \
        gc.chat_key(stray_thread)


def test_a_side_thread_that_existed_before_the_reply_is_not_evidence():
    older = item(4, "Riley", "To you & Jo", at="2026-12-27T09:00:00")
    newer = item(5, "Jo", "To you & Riley", at="2026-12-27T14:03:00")
    assert gc.stray_reply(send(), [older, newer]) is None


def test_different_people_or_much_later_messages_are_not_evidence():
    assert gc.stray_reply(send(), [item(5, "Jo", "To you, Riley & Kim", at="2026-12-27T14:03:00")]) is None
    assert gc.stray_reply(send(), [item(5, "Jo", "To you & Riley", at="2027-01-09T14:03:00")]) is None


def test_replies_to_unnamed_groups_are_never_strays():
    key = gc.chat_key(item(1, "Jo", "To you & Riley"))
    unnamed_send = gc.GroupSend(7, key, ("Jo", "Riley"), "2026-12-27T14:00:00")
    assert gc.stray_reply(unnamed_send, [item(5, "Riley", "To you & Jo", at="2026-12-27T14:03:00")]) is None


@pytest.mark.parametrize("subtitle", ["Replied to you – Weekend Crew", "Replied to Taylor Brooks – Weekend Crew",
                                      "Mentioned you – Weekend Crew", "Replied to Casey  Moore — Weekend Crew", "Weekend Crew"])
def test_replies_and_mentions_stay_in_their_group(subtitle):
    assert gc.chat_key(item(1, "Morgan", subtitle)) == "Weekend Crew"


def test_a_reply_inside_an_unnamed_group_stays_in_it():
    plain = gc.chat_key(item(1, "Riley", "To you, Jo & Kim"))
    assert gc.chat_key(item(2, "Riley", "Replied to you – To you, Jo & Kim")) == plain

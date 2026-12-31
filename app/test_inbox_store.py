from dataclasses import replace

import pytest

from inbox_store import InboxMessage, InboxStore, inbox_only
from mapmsg import Listed
from records import Notification
from store import Store, Stored


@pytest.fixture
def inbox():
    with Store(":memory:") as store:
        yield InboxStore(store.db)


def listed(handle, when, text="hi", address="+15551234567", read=True):
    return Listed(handle=handle, subject=text, datetime=when, sender=address, address=address, read=read)


def test_save_keeps_each_message_once_and_reads_back(inbox):
    inbox.save([listed("A1", "20261223T224000"), listed("A2", "20261223T224100", "yo")], "2026-12-23T22:42:00")
    inbox.save([listed("A2", "20261223T224100", "yo")], "2026-12-23T22:43:00")
    found = inbox.between("2026-12-23T00:00:00", "2026-12-24T00:00:00")
    assert [(m.handle, m.received, m.text, m.number) for m in found] == [
        ("A1", "2026-12-23T22:40:00", "hi", "+15551234567"), ("A2", "2026-12-23T22:41:00", "yo", "+15551234567")]


def test_unreadable_times_are_skipped(inbox):
    inbox.save([listed("B", "garbage")], "2026-12-23T22:42:00")
    assert inbox.between("2000-01-01T00:00:00", "2100-01-01T00:00:00") == []


def test_purge_removes_old(inbox):
    inbox.save([listed("A", "20261101T000000"), listed("B", "20261223T000000")], "2026-12-23T22:42:00")
    assert inbox.purge(before="2026-12-01T00:00:00") == 1


NOTE = Notification(connection=1, uid=1, app="com.apple.MobileSMS", title="Sam", subtitle="", message="hi",
                    posted_at="2026-12-23T22:40:00", received_at="2026-12-23T22:40:03", silent=False,
                    pre_existing=False)


def message(handle, received):
    return InboxMessage(handle, "+15551234567", "t", received, True)


def test_inbox_only_drops_messages_that_also_made_a_notification():
    rows = [message("A", "2026-12-23T22:40:01"), message("B", "2026-12-23T22:45:00")]
    notes = [Stored(1, NOTE, None), Stored(2, replace(NOTE, app="com.apple.mobilephone",
                                                       posted_at="2026-12-23T22:45:00"), None)]
    assert [m.handle for m in inbox_only(rows, notes)] == ["B"]  # a call at 22:45 is not a text


def test_a_notification_paired_to_another_number_does_not_hide_an_inbox_text():
    rows = [message("A", "2026-12-23T22:40:01")]
    notes = [Stored(1, NOTE, None)]
    assert inbox_only(rows, notes, {1: "+15559990000"}) == rows
    assert inbox_only(rows, notes, {1: "+15551234567"}) == []


# --- wording rule: an inbox copy a few seconds from its notification (exact words, same sender) ---

MORGAN = "+14155550100"
GROUP_NOTE = replace(NOTE, title="Morgan Hale", subtitle="Weekend Crew", message="I’m so tired",
                     posted_at="2026-12-28T20:13:25")


def copy(handle, received, text="I’m so tired", number=MORGAN):
    return InboxMessage(handle, number, text, received, False)


def names(number):
    return {MORGAN: "Morgan Hale"}.get(number)


def note(id_, **changes):
    return Stored(id_, replace(GROUP_NOTE, **changes), None)


def shown(rows, notes, saved=None, name_for=names):
    return [r.handle for r in inbox_only(rows, notes, saved, name_for)]


def test_same_words_same_sender_two_seconds_apart_is_one_text():
    assert shown([copy("A", "2026-12-28T20:13:27")], [note(1)]) == []


def test_limit_is_inclusive_and_beyond_it_both_show():
    assert shown([copy("A", "2026-12-28T20:13:30")], [note(1)]) == []  # 5 s
    assert shown([copy("A", "2026-12-28T20:13:31")], [note(1)]) == ["A"]  # 6 s
    assert shown([copy("A", "2026-12-28T20:13:20")], [note(1)]) == []  # notification later by 5 s also counts


def test_different_or_cut_words_never_match():
    assert shown([copy("A", "2026-12-28T20:13:27", "I’m so tired lol")], [note(1)]) == ["A"]
    assert shown([copy("A", "2026-12-28T20:13:27", "I’m")], [note(1)]) == ["A"]  # a cut-off preview
    assert shown([copy("A", "2026-12-28T20:13:27", "i’m so tired")], [note(1)]) == ["A"]  # case counts


def test_a_different_sender_never_matches():
    assert shown([copy("A", "2026-12-28T20:13:27", number="+14155550199")], [note(1)]) == ["A"]
    assert shown([copy("A", "2026-12-28T20:13:27")], [note(1, title="Morgan Lee")]) == ["A"]


def test_without_contacts_it_cannot_confirm_the_sender_so_both_show():
    assert shown([copy("A", "2026-12-28T20:13:27")], [note(1)], name_for=None) == ["A"]
    assert shown([copy("A", "2026-12-28T20:13:27")], [note(1)], name_for=lambda n: None) == ["A"]


def test_a_sender_not_in_contacts_matches_by_the_number_in_the_title():
    unknown = note(1, title="+1 (415) 555-0100")
    assert shown([copy("A", "2026-12-28T20:13:27")], [unknown], name_for=lambda n: None) == []


def test_name_spacing_case_and_reply_wording_are_ignored_like_everywhere_else():
    assert shown([copy("A", "2026-12-28T20:13:27")], [note(1, title="morgan  hale replied to you")]) == []


def test_two_identical_texts_near_one_notification_both_show():
    rows = [copy("A", "2026-12-28T20:13:27"), copy("B", "2026-12-28T20:13:28")]
    assert shown(rows, [note(1)]) == ["A", "B"]  # can't tell which one it was: hide neither


def test_each_notification_and_each_copy_is_used_once():
    rows = [copy("A", "2026-12-28T20:13:27"), copy("B", "2026-12-28T20:13:47")]
    notes = [note(1), note(2, posted_at="2026-12-28T20:13:45")]
    assert shown(rows, notes) == []
    assert shown(rows, [note(1)]) == ["B"]


def test_closest_notification_wins_and_the_result_does_not_depend_on_order():
    rows = [copy("A", "2026-12-28T20:13:27")]
    notes = [note(1, posted_at="2026-12-28T20:13:30"), note(2, posted_at="2026-12-28T20:13:24")]
    assert shown(rows, notes) == shown(rows, list(reversed(notes))) == []
    two = [copy("A", "2026-12-28T20:13:27"), copy("B", "2026-12-28T20:13:47")]
    notes = [note(1, posted_at="2026-12-28T20:13:25"), note(2, posted_at="2026-12-28T20:13:45")]
    assert shown(two, notes) == shown(list(reversed(two)), list(reversed(notes))) == []


def test_a_notification_taken_by_the_one_second_rule_is_not_reused():
    rows = [copy("A", "2026-12-28T20:13:25"), copy("B", "2026-12-28T20:13:28")]
    assert shown(rows, [note(1)]) == ["B"]


def test_the_one_second_rule_is_unchanged_and_still_not_one_to_one():
    rows = [copy("A", "2026-12-28T20:13:25", "x"), copy("B", "2026-12-28T20:13:26", "y")]
    assert shown(rows, [note(1)]) == []  # as before: both hidden by one nearby notification


def test_empty_text_never_matches_by_wording():
    assert shown([copy("A", "2026-12-28T20:13:27", "")], [note(1, message="")]) == ["A"]


def test_a_notification_paired_to_another_number_is_not_used_by_wording():
    assert shown([copy("A", "2026-12-28T20:13:27")], [note(1)], saved={1: "+14155550199"}) == ["A"]
    assert shown([copy("A", "2026-12-28T20:13:27")], [note(1)], saved={1: MORGAN}) == []


def test_only_text_notifications_count():
    assert shown([copy("A", "2026-12-28T20:13:27")], [note(1, app="com.apple.mobilephone")]) == ["A"]


def test_unreadable_times_never_match():
    assert shown([copy("A", "garbage")], [note(1)]) == ["A"]


def test_name_shared_by_two_contacts_cannot_confirm():
    from contacts import ContactBook
    from pbap import Contact
    book = ContactBook([Contact("Morgan Hale", (MORGAN,)), Contact("JK", (MORGAN,))])
    assert shown([copy("A", "2026-12-28T20:13:27")], [note(1)], name_for=book.only_name_for_number) == ["A"]
    twins = ContactBook([Contact("Morgan Hale", (MORGAN,)), Contact("Morgan Hale", ("+14155550177",))])
    assert shown([copy("A", "2026-12-28T20:13:27")], [note(1)], name_for=twins.only_name_for_number) == ["A"]
    one = ContactBook([Contact("Morgan Hale", (MORGAN,))])
    assert shown([copy("A", "2026-12-28T20:13:27")], [note(1)], name_for=one.only_name_for_number) == []


def test_a_copy_hidden_by_another_notification_still_claims_its_own_so_a_real_repeat_shows():
    # A (:27) is Morgan's group text; Sam's notification at :28 already hides it under the 1 s rule.
    # B (:30) is Morgan's real second "I'm so tired" with no notification: it must still show.
    rows = [copy("A", "2026-12-28T20:13:27"), copy("B", "2026-12-28T20:13:30")]
    notes = [note(1), note(2, title="Sam Lee", message="other", posted_at="2026-12-28T20:13:28")]
    assert shown(rows, notes) == ["B"]


def test_extreme_times_never_crash():
    rows = [copy("A", "0001-01-01T00:00:00"), copy("B", "9999-12-31T23:59:59")]
    assert shown(rows, [note(1, posted_at="0001-01-01T00:00:03")]) == ["B"]  # A pairs by wording
    assert shown(rows, [note(1, posted_at="9999-12-31T23:59:58")]) == ["A"]  # B hidden by the 1 s rule


def test_a_trailing_space_in_the_inbox_copy_is_still_the_same_text():
    assert shown([copy("A", "2026-12-28T20:13:27", "I’m so tired ")], [note(1)]) == []


def test_same_attachment_same_sender_seconds_apart_is_one_text():
    movie = note(1, message="Attachment: 1 Movie")
    assert shown([copy("A", "2026-12-28T20:13:27", "Attachment: 1 Movie")], [movie]) == []


def test_two_attachments_near_one_notification_both_show():
    movie = note(1, message="Attachment: 1 Movie")
    rows = [copy("A", "2026-12-28T20:13:27", "Attachment: 1 Movie"),
            copy("B", "2026-12-28T20:13:29", "Attachment: 1 Movie")]
    assert shown(rows, [movie]) == ["A", "B"]  # can't tell which: hide neither


def test_duplicate_cards_of_one_person_still_confirm_the_sender():
    from contacts import ContactBook
    from pbap import Contact
    cards = ContactBook([Contact("Morgan  Hale", (MORGAN,)), Contact("Morgan Hale", (MORGAN,)),
                         Contact("Morgan Hale", (MORGAN, "+14155550177"))])
    assert shown([copy("A", "2026-12-28T20:13:27")], [note(1)], name_for=cards.only_name_for_number) == []


def test_a_late_attachment_copy_keeps_a_second_real_photo_visible():
    # The group photo's own copy arrives 8 s late; a second real photo at :04 had no notification.
    photo = note(1, message="Attachment: 1 Image", posted_at="2026-12-28T20:13:00")
    rows = [copy("own", "2026-12-28T20:13:08", "Attachment: 1 Image"), copy("real", "2026-12-28T20:13:04", "Attachment: 1 Image")]
    assert sorted(shown(rows, [photo])) == ["own", "real"]


def test_a_notification_whose_own_copy_is_there_never_hides_a_different_text():
    # Sam's "hi" and its copy at :35; Quinn's different text at :36 had no notification (chat open).
    notes = [note(1, title="Sam Lee", message="hi", posted_at="2026-12-28T20:13:35")]
    rows = [copy("sam", "2026-12-28T20:13:35", "hi", "+14155550101"), copy("quinn", "2026-12-28T20:13:36", "are you ok?", "+14155550102")]
    assert shown(rows, notes) == ["quinn"]


def test_a_notification_without_its_own_copy_still_hides_as_before():
    # A tapback: the two copies word it differently, so the 1 s rule still treats them as one.
    notes = [note(1, message="Sam Lee loved “hi”", posted_at="2026-12-28T20:13:35")]
    assert shown([copy("A", "2026-12-28T20:13:35", "Sam loved “hi”")], notes) == []


def test_a_senders_link_whose_notification_shows_the_preview_stays_one_text():
    # Morgan sends "check this" and a link; iOS notifies "check this" and the link as "Instagram: Reel…",
    # but lists the link as its address. The link copy is still hidden by the 1 s rule, as before.
    notes = [note(1, message="check this", posted_at="2026-12-28T19:17:08"),
             note(2, message="Instagram: Reel · cats", posted_at="2026-12-28T19:17:07")]
    rows = [copy("text", "2026-12-28T19:17:09", "check this"), copy("link", "2026-12-28T19:17:09", "https://x.com/r/1")]
    assert shown(rows, notes) == []


OTHER = "+14155550111"  # someone else in the chat, whose texts here made no notification


def test_someone_elses_same_words_in_the_same_second_are_not_hidden_by_time():
    # Morgan's "ok" notification at :00; another person's "ok" listed at :00 (their chat was open),
    # Morgan's own copy lags to :02. The other person's text must show; Morgan's copy is his.
    notes = [note(1, message="ok", posted_at="2026-12-28T20:13:00")]
    rows = [copy("other", "2026-12-28T20:13:00", "ok", number=OTHER), copy("his", "2026-12-28T20:13:02", "ok")]
    assert shown(rows, notes) == ["other"]


def test_a_different_text_in_the_same_second_shows_when_the_notifications_copy_lags():
    notes = [note(1, message="hello", posted_at="2026-12-28T20:13:00")]
    rows = [copy("other", "2026-12-28T20:13:00", "call me", number=OTHER), copy("his", "2026-12-28T20:13:02", "hello")]
    assert shown(rows, notes) == ["other"]

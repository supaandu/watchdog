from contacts import ContactBook
from grouping import SenderGroup
from inbox_store import InboxMessage
from pbap import Contact
from reply_target import choose_target
from senders import SenderDirectory


def test_thread_seen_only_in_the_phone_inbox_replies_to_that_number():
    group = SenderGroup("+15550009999", (), (), inbox=(InboxMessage("H", "+15550009999", "t", "2026-12-23T22:00:00", True),))
    target = choose_target(group, SenderDirectory(), ContactBook([]), "")
    assert target.number == "+15550009999"


def test_an_email_thread_is_replied_to_directly_without_any_setup():
    group = SenderGroup("al@icloud.com", (), (), inbox=(InboxMessage("H", "al@icloud.com", "t", "2026-12-23T22:00:00", True),))
    target = choose_target(group, SenderDirectory(), ContactBook([Contact("x", ("1",))]), "")
    assert target.number == "al@icloud.com" and "Shortcut" not in target.note


from dataclasses import replace  # noqa: E402

from records import Notification  # noqa: E402
from store import Stored  # noqa: E402

NOTE = Notification(connection=1, uid=1, app="com.apple.MobileSMS", title="Bob", subtitle="", message="hi",
                    posted_at="2026-12-23T10:00:01", received_at="2026-12-23T10:00:02", silent=False,
                    pre_existing=False)


def test_saved_pairing_of_another_text_one_second_away_is_never_used():
    bob = SenderGroup("Bob", (Stored(7, NOTE, None),), ())
    saved = {6: "+15551234567"}  # Sam's text at 10:00:00, paired earlier
    target = choose_target(bob, SenderDirectory(), ContactBook([]), "", saved)
    assert target.number is None  # Bob is not in contacts and has no pairing of his own


def test_saved_pairing_of_this_text_is_used():
    bob = SenderGroup("Bob", (Stored(7, NOTE, None),), ())
    target = choose_target(bob, SenderDirectory(), ContactBook([]), "", {7: "+15559990000"})
    assert target.number == "+15559990000"


def test_newer_chat_open_text_decides_the_number():
    book = ContactBook([Contact("Bob", ("+15551110000", "+15552220000"))])
    newer = InboxMessage("H", "+15552220000", "t", "2026-12-23T11:00:00", True)
    bob = SenderGroup("Bob", (Stored(7, NOTE, None),), (), inbox=(newer,))
    assert choose_target(bob, SenderDirectory(), book, "").number == "+15552220000"


def test_newer_chat_open_text_from_an_unsaved_number_blocks():
    book = ContactBook([Contact("Bob", ("+15551110000",))])
    newer = InboxMessage("H", "+15558887777", "t", "2026-12-23T11:00:00", True)
    bob = SenderGroup("Bob", (Stored(7, NOTE, None),), (), inbox=(newer,))
    assert choose_target(bob, SenderDirectory(), book, "").number is None


def test_reply_based_on_a_phone_list_text_warns_it_may_have_been_a_group():
    group = SenderGroup("+15550009999", (), (), inbox=(InboxMessage("H", "+15550009999", "t", "2026-12-23T22:00:00", True),))
    assert "group chat" in choose_target(group, SenderDirectory(), ContactBook([]), "").note


# --- group replies through the iPhone Shortcut ----------------------------------------
from reply_target import GroupContext  # noqa: E402

CREW = SenderGroup("Roommates", (Stored(7, replace(NOTE, subtitle="Roommates"), None),), (), chat="Roommates")


def test_a_group_needs_your_own_number_first():
    target = choose_target(CREW, SenderDirectory(), None, "")
    assert target.number is None and "Group replies" in target.note


def test_a_group_reply_goes_to_your_own_number_for_the_shortcut():
    target = choose_target(CREW, SenderDirectory(), None, "", groups=GroupContext("+15550001111", {}))
    assert target == type(target)("group:Roommates", "+15550001111",
                                  "Reply to Roommates (group) through your iPhone Shortcut, "
                                  "you'll confirm who's in it first.")
    known = choose_target(CREW, SenderDirectory(), None, "",
                          groups=GroupContext("+15550001111", {}, {}, {"Roommates": ("Jo", "Kim", "Riley")}))
    assert known.note.endswith("to Jo, Kim & Riley.")  # you always see who it goes to


def test_a_reply_that_reached_a_separate_thread_is_flagged_on_the_group():
    target = choose_target(CREW, SenderDirectory(), None, "",
                           groups=GroupContext("+15550001111", {"Roommates": "Jo & Riley"}))
    assert target.number == "+15550001111"
    assert "separate thread (Jo & Riley)" in target.note and "Members" in target.note and "may" in target.note


from types import MappingProxyType  # noqa: E402

from reply_target import NO_GROUPS  # noqa: E402

SET_UP = GroupContext("+15550001111", MappingProxyType({}))


def test_a_person_who_texts_from_an_email_is_replied_to_at_it():
    group = SenderGroup("al@icloud.com", (), (), inbox=(InboxMessage("H", "Al@iCloud.com", "t", "2026-12-23T22:00:00", True),))
    target = choose_target(group, SenderDirectory(), ContactBook([]), "", groups=SET_UP)
    assert target.number == "al@icloud.com" and "group chat" in target.note


def test_an_email_titled_notification_thread_replies_to_that_email():
    al = SenderGroup("al@icloud.com", (Stored(7, replace(NOTE, title="al@icloud.com"), None),), ())
    assert choose_target(al, SenderDirectory(), ContactBook([]), "").number == "al@icloud.com"
    assert choose_target(al, SenderDirectory(), None, "contacts not loaded").number == "al@icloud.com"


def test_an_email_never_borrows_a_contact_by_its_digits():
    book = ContactBook([Contact("Sam", ("5551234567",))])
    group = SenderGroup("user5551234567@mail.com", (), (),
                        inbox=(InboxMessage("H", "user5551234567@mail.com", "t", "2026-12-23T22:00:00", True),))
    target = choose_target(group, SenderDirectory(), book, "", groups=SET_UP)
    assert target.name == "user5551234567@mail.com" and target.number == "user5551234567@mail.com"


def test_phone_numbers_never_go_through_the_shortcut():
    group = SenderGroup("+15550009999", (), (), inbox=(InboxMessage("H", "+15550009999", "t", "2026-12-23T22:00:00", True),))
    for context in (NO_GROUPS, SET_UP):
        assert "Shortcut" not in choose_target(group, SenderDirectory(), ContactBook([]), "", groups=context).note


def test_a_saved_contact_texting_from_an_email_shows_it_to_check():
    book = ContactBook([Contact("Bob", ("+15551110000",))])
    bob = SenderGroup("Bob", (Stored(7, NOTE, None),), ())
    target = choose_target(bob, SenderDirectory(), book, "", {7: "bob@mail.com"})
    assert target.number == "bob@mail.com" and "check" in target.note
import pytest
from dataclasses import replace

from contacts import ContactBook
from group_chat import chat_key
from group_send import plan
from pbap import Contact
from records import Notification
from store import Stored

BASE = Notification(connection=1, uid=1, app="com.apple.MobileSMS", title="Sam", subtitle="",
                    message="hi", posted_at="2026-12-27T14:01:00", received_at="2026-12-27T14:01:03",
                    silent=False, pre_existing=False)
BOOK = ContactBook([Contact("Riley", ("5551110000",)), Contact("Jo", ("+15552220000",)),
                    Contact("Kim", ("5553330000",)), Contact("Twin", ("5554440000",)), Contact("Twin", ("5555550000",)),
                    Contact("Max", ("5556660000", "5557770000"))])


def item(id_, title, subtitle, at="2026-12-27T14:01:03"):
    return Stored(id_, replace(BASE, title=title, subtitle=subtitle, received_at=at), None)


def test_a_named_group_must_be_confirmed_the_first_time():
    items = [item(1, "Riley", "Roommates"), item(2, "Jo", "Roommates")]
    p = plan("Roommates", items, (), None, BOOK)
    assert p.members == ("Jo", "Riley") and not p.confirmed and p.posted == ("Jo", "Riley")


def test_confirmed_members_are_used_exactly_including_people_you_removed():
    items = [item(1, "Riley", "Roommates", at="2026-12-27T09:00:00"), item(2, "Gone", "Roommates", at="2026-12-27T09:30:00")]
    p = plan("Roommates", items, ("Jo", "Riley"), "2026-12-27T10:00:00", BOOK)
    assert p.ready and p.members == ("Jo", "Riley") and p.addresses == ("+15552220000", "5551110000")


def test_someone_new_posting_after_you_confirmed_means_asking_again():
    items = [item(1, "Riley", "Roommates"), item(2, "Kim", "Roommates", at="2026-12-27T12:00:00")]
    p = plan("Roommates", items, ("Jo", "Riley"), "2026-12-27T10:00:00", BOOK)
    assert not p.confirmed and p.new == ("Kim",) and p.members == ("Jo", "Kim", "Riley") and not p.ready


def test_a_member_saved_as_a_number_covers_their_posts():
    items = [item(1, "Max", "Roommates", at="2026-12-27T12:00:00")]
    p = plan("Roommates", items, ("5557770000", "Jo"), "2026-12-27T10:00:00",
             ContactBook([Contact("Max", ("5556660000", "5557770000")), Contact("Jo", ("5552220000",))]))
    assert p.ready and p.new == ()


def test_a_member_with_several_numbers_is_never_guessed():
    p = plan("Roommates", [], ("Max", "Jo"), "2026-12-27T10:00:00", BOOK)
    assert not p.ready and any("Max has 2 numbers" in why for why in p.problems)


def test_an_unnamed_group_is_confirmed_once_and_ignores_saved_names():
    items = [item(1, "Riley", "To you, Jo & Kim")]
    key = chat_key(items[0])
    assert not plan(key, items, ("Someone Who Left",), None, BOOK).confirmed
    later = plan(key, items, ("Someone Who Left",), "2026-12-27T10:00:00", BOOK)
    assert later.ready and later.members == ("Jo", "Kim", "Riley")


def test_an_unnamed_group_ios_did_not_list_fully_can_never_be_ready():
    items = [item(1, "Riley", "To you, Jo & 3 others")]
    p = plan(chat_key(items[0]), items, (), "2026-12-27T10:00:00", BOOK)
    assert p.partial and not p.ready


def test_unknown_or_ambiguous_names_stop_the_send():
    p = plan("Roommates", [], ("Twin", "Stranger", "Jo"), "2026-12-27T10:00:00", BOOK)
    assert not p.ready and len(p.problems) == 2


def test_a_member_named_by_a_number_uses_that_number():
    p = plan("Roommates", [], ("+1 (555) 999-0000", "Jo"), "2026-12-27T10:00:00", BOOK)
    assert p.ready and "+15559990000" in p.addresses


def test_your_own_number_is_never_a_recipient():
    p = plan("Roommates", [], ("Jo", "Kim", "5550001111"), "2026-12-27T10:00:00", BOOK, own_number="+15550001111")
    assert p.addresses == ("+15552220000", "5553330000")


def test_without_contacts_names_cannot_be_sent_to():
    p = plan("Roommates", [], ("Jo", "Kim"), "2026-12-27T10:00:00", None)
    assert not p.ready and len(p.problems) == 2


def test_the_same_number_saved_twice_in_different_formats_is_one_number():
    book = ContactBook([Contact("Jo", ("+15552220000", "5552220000")), Contact("Kim", ("5553330000",))])
    assert plan("Roommates", [], ("Jo", "Kim"), "2026-12-27T10:00:00", book).ready


def test_you_choose_the_number_for_someone_with_several_in_an_unnamed_group():
    items = [item(1, "Max", "To you & Jo")]
    key = chat_key(items[0])
    assert not plan(key, items, (), "2026-12-27T10:00:00", BOOK).ready
    p = plan(key, items, ("5557770000",), "2026-12-27T10:00:00", BOOK)
    assert p.ready and p.members == ("Jo", "Max") and p.addresses == ("+15552220000", "5557770000")


def test_a_chosen_number_in_a_named_group_is_not_sent_twice():
    p = plan("Roommates", [], ("Max", "5557770000", "Jo"), "2026-12-27T10:00:00", BOOK)
    assert p.ready and sorted(p.addresses) == ["+15552220000", "5557770000"]


def test_a_member_who_texts_from_an_email_is_reached_at_that_email():
    items = [item(1, "Riley", "Roommates"), item(2, "Devon.Lark@Mail.com", "Roommates")]
    p = plan("Roommates", items, ("Devon.Lark@Mail.com", "Riley"), "2026-12-27T10:00:00", BOOK)
    assert p.ready and p.addresses == ("devon.lark@mail.com", "5551110000")


def test_an_email_member_is_not_mistaken_for_your_own_number():
    items = [item(1, "Riley", "Roommates")]
    p = plan("Roommates", items, ("user5551110000@mail.com", "Riley", "Jo"), "2026-12-27T10:00:00", BOOK,
             own_number="5551110000")
    assert p.addresses == ("user5551110000@mail.com", "+15552220000")  # Riley is you here; the email isn't


def test_email_members_work_without_contacts_but_names_still_need_them():
    items = [item(1, "a@mail.com", "Roommates"), item(2, "b@mail.com", "Roommates"), item(3, "Jo", "Roommates")]
    both = plan("Roommates", items[:2], ("a@mail.com", "b@mail.com"), "2026-12-27T10:00:00", None)
    assert both.ready and both.addresses == ("a@mail.com", "b@mail.com")
    mixed = plan("Roommates", items, ("a@mail.com", "b@mail.com", "Jo"), "2026-12-27T10:00:00", None)
    assert not mixed.ready and any("Jo" in p for p in mixed.problems)


def test_a_member_given_an_email_stays_that_person_when_they_post_by_name():
    from group_send import member_choice
    bob = member_choice("Riley", "riley@mail.com")
    items = [item(1, "Riley", "Roommates", at="2026-12-27T12:00:00")]  # posts as "Riley" after you chose
    p = plan("Roommates", items, (bob, "Jo"), "2026-12-27T10:00:00", BOOK)
    assert p.confirmed and p.new == () and p.ready
    assert sorted(p.addresses) == ["+15552220000", "riley@mail.com"]  # once, at the email, never also the phone


def test_an_unnamed_group_member_can_be_given_their_email():
    from group_send import member_choice
    items = [item(1, "Riley", "To you & Jo")]
    p = plan(chat_key(items[0]), items, (member_choice("Riley", "riley@mail.com"),), "2026-12-27T10:00:00", BOOK)
    assert p.ready and sorted(p.addresses) == ["+15552220000", "riley@mail.com"]


def test_choices_read_back_and_bad_ones_are_plain_names():
    from group_send import member_choice, split_choice
    assert split_choice(member_choice("Riley", "Riley@Mail.com")) == ("Riley", "riley@mail.com")
    assert split_choice("Riley") == ("Riley", None)
    assert split_choice("Riley <not an address>") == ("Riley <not an address>", None)
    with pytest.raises(ValueError):
        member_choice("Riley", "nope")

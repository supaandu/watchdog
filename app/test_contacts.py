from contacts import ContactBook
from pbap import Contact

BOOK = ContactBook([
    Contact("Adrian Sorel", ("+1 (555) 123-4567", "555 000 1111")),
    Contact("Sam Lee", ("555 222 3333",)),
    Contact("Sam Lee", ("555 444 5555",)),
    Contact("Mom", ()),
    Contact("Adam West", ("555 999 0000",)),
])


def test_number_for_matches_full_name_ignoring_case_and_spaces():
    assert BOOK.number_for(" adrian  SOREL ") == "+15551234567"


def test_number_for_unknown_name_is_none():
    assert BOOK.number_for("Nobody") is None


def test_number_for_duplicate_names_is_none():
    assert BOOK.number_for("Sam Lee") is None


def test_number_for_contact_without_number_is_none():
    assert BOOK.number_for("Mom") is None


def test_number_for_title_that_is_a_number_uses_it():
    assert BOOK.number_for("+1 (555) 777-8888") == "+15557778888"


def test_reason_explains_missing_number():
    assert "not in your contacts" in BOOK.why_no_number("Nobody")
    assert "more than one" in BOOK.why_no_number("Sam Lee")
    assert "no phone number" in BOOK.why_no_number("Mom")


def test_search_puts_name_starts_first():
    assert [c.name for c in BOOK.search("ad")] == ["Adam West", "Adrian Sorel"]


def test_search_finds_words_inside_names_and_skips_numberless():
    assert [c.name for c in BOOK.search("sor")] == ["Adrian Sorel"]
    assert BOOK.search("mom") == []


def test_search_blank_is_empty_and_limited():
    assert BOOK.search("  ") == []
    assert len(BOOK.search("a", limit=1)) == 1


def test_empty_book_reports_not_loaded():
    assert ContactBook([]).loaded is False and BOOK.loaded is True


def test_numbers_for_lists_every_textable_number_of_one_contact():
    assert BOOK.numbers_for("Adrian Sorel") == ("+15551234567", "5550001111")
    assert BOOK.numbers_for("Sam Lee") == () and BOOK.numbers_for("Nobody") == ()


def test_same_number_ignores_country_code_and_formatting():
    from contacts import same_number
    assert same_number("+15551234567", "5551234567")
    assert same_number("+1 (555) 123-4567", "15551234567")
    assert not same_number("+15551234567", "+15551234568")
    assert not same_number("1234567", "+15551234567")  # too short to trust a suffix match


def test_name_for_number_finds_the_one_contact_with_it():
    assert BOOK.name_for_number("+15551234567") == "Adrian Sorel"
    assert BOOK.name_for_number("15550001111") == "Adrian Sorel"
    assert BOOK.name_for_number("+15559999999") is None
    shared = ContactBook([Contact("A", ("5551110000",)), Contact("B", ("+1 555 111 0000",))])
    assert shared.name_for_number("5551110000") is None


def test_an_email_is_never_the_same_as_a_phone_number():
    from contacts import ContactBook, same_number
    from pbap import Contact
    assert not same_number("user5551234567@mail.com", "+15551234567")
    book = ContactBook([Contact("Sam", ("5551234567",))])
    assert book.name_for_number("user5551234567@mail.com") is None


def test_only_name_for_number_needs_every_card_with_that_name_to_have_the_number():
    book = ContactBook([Contact("Morgan Hale", ("+1 415 555 0100",)), Contact("Alex", ("+1 415 555 0101",)),
                        Contact("Alex", ("+1 415 555 0102",))])
    assert book.only_name_for_number("+14155550100") == "Morgan Hale"
    assert book.only_name_for_number("+14155550101") is None  # two people called Alex
    assert book.only_name_for_number("+14155550199") is None
    cards = ContactBook([Contact("Kim Lee", ("+1 415 555 0103",)), Contact("Kim  Lee", ("+14155550103", "+14155550104"))])
    assert cards.only_name_for_number("+14155550103") == "Kim Lee"  # duplicate cards of one person
    assert cards.only_name_for_number("+14155550104") is None  # the other card lacks this number
    no_number = ContactBook([Contact("Kim Lee", ("+14155550103",)), Contact("Kim Lee", ())])
    assert no_number.only_name_for_number("+14155550103") is None  # can't show that card is the same person


def test_the_number_index_finds_exactly_what_comparing_every_contact_finds():
    from hypothesis import given, settings, strategies as st
    from prop_budget import examples
    from contacts import same_number
    numbers = st.sampled_from(["+1 415 555 0100", "4155550100", "14155550100", "555 0100", "5550100", "+44 20 7946 0958",
                               "2079460958", "a@b.com", "", "911", "+1 (415) 555-0199", "0014155550100"])

    @settings(max_examples=examples(300), deadline=None)
    @given(st.lists(st.tuples(st.sampled_from(["Al", "Bo", "al"]), st.lists(numbers, max_size=3)), max_size=6), numbers)
    def check(cards, query):
        book = ContactBook([Contact(n, tuple(nums)) for n, nums in cards])
        slow = [c for c in book.contacts if any(same_number(query, x) for x in c.numbers)]
        assert book._with_number(query) == slow
    check()

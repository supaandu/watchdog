import pytest

from address import address_of, email_of, is_email, same_address, typed_number


@pytest.mark.parametrize("text, expected", [
    ("Someone@Example.COM", "someone@example.com"),
    ("  first.last+tag@mail.co.uk ", "first.last+tag@mail.co.uk"),
])
def test_emails_are_recognised_and_kept_in_one_form(text, expected):
    assert email_of(text) == expected and address_of(text) == expected and is_email(expected)


@pytest.mark.parametrize("text", ["not an email", "a@b", "a@@b.com", "@b.com", "a b@c.com", "a,b@c.com",
                                  "a@b.com,c@d.com", "x@y.com\nTEL:5551234567", "", "Jo"])
def test_anything_else_is_not_an_email(text):
    assert email_of(text) is None


def test_numbers_still_work_and_short_ones_are_a_search():
    assert typed_number("+1 (555) 123-4567") == "+15551234567" == address_of("+1 (555) 123-4567")
    assert typed_number("5551") is None and address_of("Jo") is None


def test_an_email_with_digits_never_matches_a_phone_number():
    assert not same_address("user1234567@gmail.com", "+15551234567")
    assert not same_address("+15551234567", "user5551234567@gmail.com")


def test_same_address_compares_like_with_like():
    assert same_address("Jo@Mail.com", "jo@mail.com") and not same_address("jo@mail.com", "jo2@mail.com")
    assert same_address("(555) 123-4567", "+15551234567")

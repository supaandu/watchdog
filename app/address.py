"""Where a text can go: a phone number or an email address (an Apple ID). Pure logic.

Phone numbers are compared by their digits; emails by their whole address, ignoring case.
The two never match each other, even when an email happens to contain the same digits.
"""
import re

from contacts import same_number
from mapmsg import normalize_number

MIN_TYPED_DIGITS = 7  # a typed number shorter than this is treated as a search, not a recipient
# Strict on purpose: no spaces, commas or line breaks, so an address can't smuggle anything
# into a Shortcut trigger or a message.
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")


def typed_number(text: str) -> str | None:
    try:
        number = normalize_number((text or "").strip())
    except ValueError:
        return None
    return number if len(re.sub(r"\D", "", number)) >= MIN_TYPED_DIGITS else None


def email_of(text: str) -> str | None:
    candidate = (text or "").strip()
    return candidate.lower() if EMAIL.fullmatch(candidate) else None


def is_email(address: str) -> bool:
    return email_of(address) is not None


def address_of(text: str) -> str | None:
    """A full phone number or an email address in one form, or None."""
    return typed_number(text) or email_of(text)


def same_address(a: str, b: str) -> bool:
    if is_email(a) or is_email(b):
        return email_of(a) is not None and email_of(a) == email_of(b)
    return same_number(a, b)

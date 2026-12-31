"""What a group reply needs before it may go: the members, one address each, and your confirmation.

Never guesses. A member needs exactly one address: their email if that is what they text
from, else a number (a contact with several numbers must be replaced by the number to use).
A named group's members are what you confirmed; anyone seen posting since then means you
are asked again. An unnamed group's people are the ones iOS
listed; you confirm them once, and a listing cut short ("& 3 others") can't be replied to.
"""
import re
from collections.abc import Iterable
from dataclasses import dataclass

from address import address_of, same_address, typed_number
from contacts import ContactBook, name_key
from group_chat import UNNAMED_PREFIX, is_complete, key_people, posted, unique
from store import Stored


@dataclass(frozen=True)
class Plan:
    chat: str
    members: tuple[str, ...]  # who it would go to (or the suggestion, when not confirmed)
    confirmed: bool
    addresses: tuple[str, ...]  # each member's number or email, when each has exactly one
    problems: tuple[str, ...]  # why it can't go, one line per member or issue
    new: tuple[str, ...] = ()  # seen posting since you confirmed: why you are asked again
    posted: tuple[str, ...] = ()  # seen posting or reacting in this thread

    @property
    def partial(self) -> bool:
        """An unnamed group iOS listed only in part: its people can't be known."""
        return self.chat.startswith(UNNAMED_PREFIX) and not is_complete(self.chat)

    @property
    def ready(self) -> bool:
        return self.confirmed and not self.problems and not self.partial and len(self.addresses) >= 2


CHOICE = re.compile(r"^(?P<name>.+?) <(?P<address>[^<>]+)>$")


def member_choice(name: str, address: str) -> str:
    """A saved member reached at a chosen address: 'Riley <riley@mail.com>'."""
    chosen = address_of(address)
    if chosen is None:
        raise ValueError("not a full phone number or email address")
    return f"{name} <{chosen}>"


def split_choice(entry: str) -> tuple[str, str | None]:
    """(the person, their chosen address) for a saved member; address None when none was chosen."""
    match = CHOICE.match(entry or "")
    if match is None or address_of(match["address"]) is None:
        return entry, None
    return match["name"], address_of(match["address"])


def person(entry: str) -> str:
    return split_choice(entry)[0]


def _distinct(numbers: Iterable[str]) -> list[str]:
    """The same number saved twice in different formats counts once."""
    kept: list[str] = []
    for number in numbers:
        if not any(same_address(number, k) for k in kept):
            kept.append(number)
    return kept


def saved_numbers(member: str, book: ContactBook | None) -> int:
    """How many different numbers your contacts have for this member."""
    return len(_distinct(book.numbers_for(person(member)))) if book is not None else 0


def address_for(member: str, book: ContactBook | None,
                chosen: Iterable[str] = ()) -> tuple[str | None, str | None]:
    """(number or email, None) or (None, why not). `chosen`: numbers you typed in the members box.

    A member iOS shows as an email or a number (not in your contacts) is reached at exactly that;
    a member you gave an address ('Riley <riley@mail.com>', here or in `chosen`) at that address.
    """
    member, given = split_choice(member)
    given = given or next((a for n, a in map(split_choice, chosen) if a and name_key(n) == name_key(member)), None)
    if given:
        return given, None
    typed = address_of(member)
    if typed:
        return typed, None
    if book is None:
        return None, f"{member}: contacts are not loaded"
    numbers = _distinct(book.numbers_for(member))
    if len(numbers) == 1:
        return numbers[0], None
    picked = [n for n in numbers if any(same_address(n, c) for c in (typed_number(x) for x in chosen) if c)]
    if len(picked) == 1:
        return picked[0], None
    if numbers:
        return None, f"{member} has {len(numbers)} numbers; click Members… and type the one to use"
    return None, f"{member}: {book.why_no_number(member).split(';')[0]}"


def _covers(saved: Iterable[str], person: str, book: ContactBook | None) -> bool:
    """A saved entry is this person: same name, or a number saved for them in your contacts."""
    for entry in saved:
        if name_key(split_choice(entry)[0]) == name_key(person):
            return True
        number = typed_number(entry)
        if number and book is not None and book.name_for_number(number) == person:
            return True
    return False


def plan(chat: str, items: Iterable[Stored], saved: tuple[str, ...], confirmed_at: str | None,
         book: ContactBook | None, own_number: str | None = None) -> Plan:
    items = list(items)
    seen = posted(chat, items)
    if chat.startswith(UNNAMED_PREFIX):
        members, new = key_people(chat)[0], ()
        confirmed = confirmed_at is not None
    elif confirmed_at is None:
        members, new, confirmed = unique((*saved, *seen)), (), False
    else:
        new = tuple(p for p in posted(chat, items, after=confirmed_at) if not _covers(saved, p, book))
        members, confirmed = (unique((*saved, *new)) if new else saved), not new
    addresses, problems = [], []
    for member in members:
        address, why = address_for(member, book, saved)
        if why:
            problems.append(why)
        elif own_number and same_address(address, own_number):
            continue  # you are not a recipient of your own reply
        elif not any(same_address(address, a) for a in addresses):  # a chosen number and its person: once
            addresses.append(address)
    return Plan(chat, tuple(members), confirmed, tuple(addresses), tuple(problems), new, seen)

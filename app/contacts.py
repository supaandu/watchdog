"""The iPhone's contacts, held in memory only: name -> number for replies, and search."""
from ios_text import REPLY_WORDING
import re

from mapmsg import normalize_number
from pbap import Contact

SPACES = re.compile(r"\s+")
SEARCH_LIMIT = 20




def name_key(name: str) -> str:
    """How names are compared: spacing and case ignored, iOS's 'replied to you' dropped."""
    return REPLY_WORDING.sub("", SPACES.sub(" ", name).strip()).casefold()


_key = name_key
TRUSTED_SUFFIX_DIGITS = 10


def _digits_key(number: str) -> str:
    """Numbers that can be the same_number share this key: the last 10 digits, or all if fewer."""
    if "@" in number:
        return ""
    digits = re.sub(r"\D", "", number)
    return digits[-TRUSTED_SUFFIX_DIGITS:]


def same_number(a: str, b: str) -> bool:
    """+1 (555) 123-4567 and 5551234567 are the same; short numbers must match exactly.
    An email address is never a phone number, whatever digits it contains."""
    if "@" in a or "@" in b:
        return False
    x, y = re.sub(r"\D", "", a), re.sub(r"\D", "", b)
    if x == y:
        return bool(x)
    shorter, longer = sorted((x, y), key=len)
    return len(shorter) >= TRUSTED_SUFFIX_DIGITS and longer.endswith(shorter)


class ContactBook:
    def __init__(self, contacts: list[Contact]):
        self.contacts = tuple(contacts)
        self._by_name: dict[str, list[Contact]] = {}
        self._by_digits: dict[str, list[Contact]] = {}
        for contact in self.contacts:
            self._by_name.setdefault(_key(contact.name), []).append(contact)
            for key in {_digits_key(n) for n in contact.numbers} - {""}:
                self._by_digits.setdefault(key, []).append(contact)

    @property
    def loaded(self) -> bool:
        return bool(self.contacts)

    def _textable(self, contact: Contact) -> str | None:
        for number in contact.numbers:
            try:
                return normalize_number(number)
            except ValueError:
                continue
        return None

    def _with_number(self, number: str) -> list[Contact]:
        """Contacts that have this number (same_number), found through an index, in book order."""
        found = {id(c) for c in self._by_digits.get(_digits_key(number), ())
                 if any(same_number(number, n) for n in c.numbers)}
        return [c for c in self.contacts if id(c) in found]

    def name_for_number(self, number: str) -> str | None:
        """The name of the one contact that has this number, or None."""
        names = [c.name for c in self._with_number(number)]
        return names[0] if names and len({_key(n) for n in names}) == 1 else None  # spacing/case aside

    def only_name_for_number(self, number: str) -> str | None:
        """The number's contact name, only if every card with that name has this number too
        (duplicate cards of one person are fine): a name that also belongs to a card without
        this number cannot prove who a notification came from."""
        name = self.name_for_number(number)
        if name is None:
            return None
        cards = self._by_name.get(_key(name), [])
        return name if cards and all(any(same_number(number, n) for n in c.numbers) for c in cards) else None

    def count(self, title: str) -> int:
        """How many contacts have this name."""
        return len(self._by_name.get(_key(title), []))

    def numbers_for(self, title: str) -> tuple[str, ...]:
        """Every textable number of the one contact with this name; () if none or ambiguous."""
        matches = self._by_name.get(_key(title), [])
        if len(matches) != 1:
            return ()
        found = []
        for number in matches[0].numbers:
            try:
                found.append(normalize_number(number))
            except ValueError:
                continue
        return tuple(found)

    def number_for(self, title: str) -> str | None:
        """The number to text for a notification title, or None if unknown or ambiguous."""
        matches = self._by_name.get(_key(title), [])
        if len(matches) == 1:
            return self._textable(matches[0])
        if not matches:
            try:
                return normalize_number(title.strip())
            except ValueError:
                return None
        return None

    def why_no_number(self, title: str) -> str:
        matches = self._by_name.get(_key(title), [])
        if len(matches) > 1:
            return f"more than one contact is called {title}; use New message"
        if matches:
            return f"{title} has no phone number in your contacts"
        return f"{title} is not in your contacts; use New message"

    def search(self, text: str, limit: int = SEARCH_LIMIT) -> list[Contact]:
        """Contacts with a textable number whose name or a word in it starts with `text`."""
        query = _key(text)
        if not query:
            return []
        starts, words = [], []
        for contact in self.contacts:
            key = _key(contact.name)
            if self._textable(contact) is None:
                continue
            if key.startswith(query):
                starts.append(contact)
            elif any(word.startswith(query) for word in key.split(" ")):
                words.append(contact)
        ordered = sorted(starts, key=lambda c: _key(c.name)) + sorted(words, key=lambda c: _key(c.name))
        return ordered[:limit]

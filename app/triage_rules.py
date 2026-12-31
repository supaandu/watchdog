"""The fixed breakthrough rules: calls, people you always want to hear from, and urgent words. Pure logic.

These are checked before any AI. The AI may only add interruptions on top of them, never remove one.
"""
from ios_text import REPLY_WORDING, TEXTS_APP
import re
from collections.abc import Iterable
from enum import Enum

from grouping import PEOPLE_APPS
from records import Notification

CALL_APPS = frozenset({"com.apple.mobilephone", "com.apple.facetime", ""})
URGENT_WORDS = re.compile(r"\b(?:urgent(?:ly)?|emergency|asap|call\s+me|911|hospital)\b", re.IGNORECASE)


class RuleHit(str, Enum):
    CALL = "call"
    ALWAYS = "always"
    URGENT = "urgent"


def name_key(name: str) -> str:
    return " ".join(name.split()).casefold()


class AlwaysList:
    """People whose messages always get through. Matched on the whole name, ignoring case and spacing."""

    def __init__(self, names: Iterable[str]):
        self.keys = frozenset(key for key in (name_key(n) for n in names) if key)

    def __len__(self) -> int:
        return len(self.keys)

    def __contains__(self, name: str) -> bool:
        return name_key(name) in self.keys


def person_of(note: Notification) -> str:
    """Who sent it. For a group text the title is the person and the subtitle the group."""
    return REPLY_WORDING.sub("", note.title) if note.app == TEXTS_APP else note.title


def rule_hit(note: Notification, always: AlwaysList) -> RuleHit | None:
    """The first rule that lets this notification interrupt, or None."""
    if note.app in CALL_APPS:
        return RuleHit.CALL
    if note.app not in PEOPLE_APPS:
        return None  # shops, games and news never break through on a name or a word
    if person_of(note) in always:
        return RuleHit.ALWAYS
    if URGENT_WORDS.search(note.message):
        return RuleHit.URGENT
    return None


def may_ask_ai(note: Notification) -> bool:
    """Only messages from people go to the AI: fewer calls, and less text for strangers to aim at it."""
    return note.app in PEOPLE_APPS and note.app not in CALL_APPS and bool(note.message.strip())

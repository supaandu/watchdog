"""Group chats: which thread a message belongs to, who is in it, and the Shortcut trigger. Pure logic.

Named groups: iOS puts the group's name in the subtitle and never lists the people, so members
are learned from who posts or reacts, and you confirm them. Unnamed groups: the subtitle lists
everyone except the sender, from the sender's side ("To you, Jo & Kim"), so the thread is keyed
by the full set of people. Replies go out through an iPhone Shortcut: Watchdog texts you
"#grp<secret> <numbers/emails> <text>" and the automation sends <text> to exactly those;
iMessage puts it in the thread with exactly those people. The secret stops anyone else's text
from driving your automation.
"""
import json
import re
import secrets
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta

from address import EMAIL, MIN_TYPED_DIGITS, address_of, same_address
from contacts import name_key
from ios_text import CONTEXT, OTHERS, TEXTS_APP, UNNAMED, without_reply_wording
from store import Stored

GROUP_KEYWORD = "#grp"
UNNAMED_PREFIX = "people:"  # chat keys of unnamed groups: people:{"n": [...], "o": 0}
SENT_PREFIX = "group:"  # Sent.name of a reply to a group
STRAY_WITHIN = timedelta(days=7)
TOKEN = re.compile(r"[0-9a-f]{6,32}")
_ADDRESS = rf"(?:\+?[0-9]{{{MIN_TYPED_DIGITS},}}|{EMAIL.pattern})"
ANY_TRIGGER = re.compile(rf"^#grp[0-9a-f]* {_ADDRESS}(?:,{_ADDRESS})* ")
# What your iPhone automation's Match Text uses ({keyword} = "#grp" + your secret). Group 1: the
# addresses, comma separated; group 2: the message. Shown in the setup box, so it is never retyped.
SHORTCUT_PATTERN = r"^{keyword} (\S+) ([\s\S]+)$"


@dataclass(frozen=True)
class Listed:
    names: tuple[str, ...]
    others: int  # "& 3 others": people iOS left out of the list


@dataclass(frozen=True)
class GroupSend:
    sent_id: int
    chat: str
    names: tuple[str, ...]  # who the reply went to
    sent_at: str
    stray: str | None = None  # chat key of the separate thread it seems to have reached, once spotted


def new_token() -> str:
    return secrets.token_hex(3)


def is_trigger(text: str) -> bool:
    """A Shortcut trigger texted to yourself: never shown or judged as a message."""
    return bool(ANY_TRIGGER.match(text or ""))


def parse_unnamed(subtitle: str) -> Listed | None:
    match = UNNAMED.match(subtitle or "")
    if match is None:
        return None
    names = [n.strip() for n in (match["some"] or "").split(",") if n.strip()]
    last, others = match["last"].strip(), 0
    counted = OTHERS.match(last)
    if counted:
        others = int(counted["count"])
    else:
        names.append(last)
    return Listed(tuple(names), others)


def sender(item: Stored) -> str:
    return without_reply_wording(item.notification.title or "Unknown")


def unique(names: Iterable[str]) -> tuple[str, ...]:
    """Trimmed, repeats (any case or spacing) dropped, sorted."""
    kept: dict[str, str] = {}
    for name in names:
        cleaned = " ".join(name.split())
        if cleaned:
            kept.setdefault(name_key(cleaned), cleaned)
    return tuple(sorted(kept.values(), key=name_key))


def chat_key(item: Stored) -> str:
    """'' for one-to-one; the group's name; or 'people:{…}' for an unnamed group."""
    note = item.notification
    if note.app != TEXTS_APP or not note.subtitle:
        return ""
    context = CONTEXT.match(note.subtitle)
    subtitle = context["chat"] if context else note.subtitle
    listed = parse_unnamed(subtitle)
    if listed is None:
        return subtitle
    names = unique((sender(item), *listed.names))
    return UNNAMED_PREFIX + json.dumps({"n": list(names), "o": listed.others}, ensure_ascii=False)


def key_people(key: str) -> tuple[tuple[str, ...], int]:
    """(names, people iOS left out) of an unnamed key; ((), 0) for anything else."""
    if not key.startswith(UNNAMED_PREFIX):
        return (), 0
    try:
        data = json.loads(key[len(UNNAMED_PREFIX):])
        names, others = data["n"], int(data["o"])
    except (ValueError, KeyError, TypeError):
        return (), 0
    return tuple(n for n in names if isinstance(n, str)), others


def chat_label(key: str) -> str:
    if not key.startswith(UNNAMED_PREFIX):
        return key
    names, others = key_people(key)
    shown = [*names, f"{others} others"] if others else list(names)
    if not shown:
        return "Unnamed group"
    return shown[0] if len(shown) == 1 else f"{', '.join(shown[:-1])} & {shown[-1]}"


def posted(key: str, items: Iterable[Stored], after: str | None = None) -> tuple[str, ...]:
    """Everyone seen posting or reacting in this thread (after a time, if given)."""
    return unique(sender(i) for i in items
                  if chat_key(i) == key and (after is None or i.notification.received_at > after))


def is_complete(key: str) -> bool:
    """An unnamed group whose notification listed everyone."""
    names, others = key_people(key)
    return bool(names) and others == 0


def trigger_text(recipients: Iterable[str], text: str, token: str) -> str:
    """What to text yourself so your Shortcut sends `text` to exactly these numbers/emails."""
    if not TOKEN.fullmatch(token or ""):
        raise ValueError("the Shortcut secret is missing")
    addresses = [address_of(r) for r in recipients]
    if not addresses or None in addresses:
        raise ValueError("every recipient needs a full phone number or email address")
    if any(same_address(a, b) for i, a in enumerate(addresses) for b in addresses[i + 1:]):
        raise ValueError("two recipients share a number or email")
    text = text.strip()
    if not text:
        raise ValueError("the message is empty")
    return f"{GROUP_KEYWORD}{token} {','.join(addresses)} {text}"


def stray_reply(send: GroupSend, items: Iterable[Stored]) -> str | None:
    """The separate unnamed thread a group reply seems to have reached, or None.

    Evidence: an unnamed thread whose people are exactly the people the reply went to, with
    no message before the reply (so not an older side thread) and one within a week after it.
    """
    people = {name_key(n) for n in send.names}
    start = datetime.fromisoformat(send.sent_at)
    times: dict[str, list[datetime]] = {}
    for i in items:
        key = chat_key(i)
        if key and key != send.chat and is_complete(key) and {name_key(n) for n in key_people(key)[0]} == people:
            times.setdefault(key, []).append(datetime.fromisoformat(i.notification.received_at))
    for key, seen in times.items():
        if min(seen) >= start and min(seen) <= start + STRAY_WITHIN:  # times are to the second
            return key
    return None

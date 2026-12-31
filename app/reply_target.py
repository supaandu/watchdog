"""Who a reply goes to: the one decision that must never pick the wrong number. Pure logic.

Order of evidence: a thread of only PC-sent texts keeps its number; otherwise the number
the newest text came from (paired via the inbox list), but only if it does not contradict
the contacts; otherwise the contacts. Calls and other apps never supply a number.
Someone who texts from an email address (an Apple ID) is replied to at exactly that address.
"""
from ios_text import TEXTS_APP
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

from address import address_of, email_of, is_email, same_address
from contacts import ContactBook
from group_chat import SENT_PREFIX
from grouping import SenderGroup
from senders import SenderDirectory



@dataclass(frozen=True)
class Target:
    name: str | None  # None: replying is not possible right now
    number: str | None
    note: str


@dataclass(frozen=True)
class GroupContext:
    own_number: str | None  # where group replies are texted for your iPhone Shortcut to forward
    strays: Mapping[str, str]  # chat -> label of the separate thread a reply reached instead (until fixed)
    stray_sends: Mapping[int, str] = MappingProxyType({})  # sent id -> chat key of the thread it seems to have reached
    members: Mapping[str, tuple[str, ...]] = MappingProxyType({})  # chat -> the members you confirmed


NO_GROUPS = GroupContext(None, MappingProxyType({}), MappingProxyType({}), MappingProxyType({}))
GROUP_SETUP = "Group replies need a one-time setup: tray menu → Group replies…"


def blocked(note: str) -> Target:
    return Target(None, None, note)


def choose_target(group: SenderGroup, directory: SenderDirectory, book: ContactBook | None,
                  contacts_note: str, saved: Mapping[int, str] = MappingProxyType({}),
                  groups: GroupContext = NO_GROUPS) -> Target:
    """saved: notification id -> the number that very text came from (never borrowed by time)."""
    if group.chat:
        return _group(group, groups)
    return _one_to_one(group, directory, book, contacts_note, saved)


def _one_to_one(group: SenderGroup, directory: SenderDirectory, book: ContactBook | None,
                contacts_note: str, saved: Mapping[int, str]) -> Target:
    sender = group.sender
    if not group.replyable:
        return blocked(f"{sender} wrote through another app; reply on the phone.")
    if not group.items:
        return _without_notifications(group)
    texts = [item for item in group.items if item.notification.app == TEXTS_APP]
    newest = texts[-1] if texts else None
    if group.inbox and (newest is None or group.inbox[-1].received > newest.notification.posted_at):
        number = address_of(group.inbox[-1].number)  # a newer text seen only in the phone's list
        if number is None:
            return blocked(f"Can't tell where {sender}'s last text came from; reply on the phone.")
        return _seen_on_phone(_from_message(sender, number, book))
    from_message = None
    if newest is not None:
        from_message = saved.get(newest.id) or directory.address_for(newest.notification.posted_at)
    if from_message:
        return _from_message(sender, from_message, book)
    if email_of(sender):  # iOS shows the address itself when it isn't in your contacts
        return Target(sender, email_of(sender), f"Reply to {sender} (their email address)")
    if book is None:
        return blocked(contacts_note)
    number = book.number_for(sender)
    if number is None:
        return blocked(book.why_no_number(sender))
    return Target(sender, number, f"Reply to {sender} ({number}, from contacts)")


def _group(group: SenderGroup, groups: GroupContext) -> Target:
    """Texted to your own number; your Shortcut sends it on to the members (checked at send time)."""
    if groups.own_number is None:
        return blocked(GROUP_SETUP)
    members = groups.members.get(group.chat)
    to = f"to {_names(members)}" if members else "you'll confirm who's in it first"
    note = f"Reply to {group.label} through your iPhone Shortcut, {to}."
    stray = groups.strays.get(group.chat)
    if stray:
        note = (f"A reply may have gone to a separate thread ({stray}) instead of this group; it's shown "
                f"there now. Someone may be missing from the members: click Members… to check. " + note)
    return Target(SENT_PREFIX + group.chat, groups.own_number, note)


def _names(names: tuple[str, ...]) -> str:
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} & {names[-1]}"


def _without_notifications(group: SenderGroup) -> Target:
    """A thread known only from texts sent here and/or the phone's inbox list."""
    sender = group.sender
    if group.inbox:
        number = address_of(group.inbox[-1].number)
        if number is None:
            return blocked(f"Can't tell where {sender}'s text came from; reply on the phone.")
        return _seen_on_phone(Target(sender, number, f"Reply to {sender} ({number}, from their last message)"))
    last = group.sent[-1]
    return Target(sender, last.number, f"Reply to {sender} ({last.number}, as before)")


def _seen_on_phone(target: Target) -> Target:
    """The phone's list does not say whether a text was in a group chat: warn, it goes privately."""
    if target.number is None:
        return target
    return Target(target.name, target.number, target.note + " If that was in a group chat, this goes privately.")


def _from_message(sender: str, number: str, book: ContactBook | None) -> Target:
    saved = book.numbers_for(sender) if book is not None else ()
    title_number = address_of(sender)
    if saved and is_email(number) and not title_number:  # contacts reach the PC without their emails
        return Target(sender, number, f"Reply to {sender} ({number}, from their last message; your "
                                      f"contacts on this PC have no emails, so check it's theirs)")
    if saved and not any(same_address(number, s) for s in saved):
        return blocked(f"{sender}'s last text came from {number}, which isn't saved for {sender} "
                       f"in your contacts. Use New message to choose.")
    if title_number and not same_address(number, title_number):
        return blocked(f"Numbers disagree for {sender}; reply on the phone.")
    if saved:
        return Target(sender, number, f"Reply to {sender} ({number}, from their last message; matches contacts)")
    where = ("several contacts share this name" if book is not None and book.count(sender) > 1
             else "not in your contacts")
    return Target(sender, number, f"Reply to {sender} ({number}, from their last message; {where})")

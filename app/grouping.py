"""Sort held notifications into people (by sender) and everything else. Pure logic."""
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime

from address import email_of, is_email
from contacts import ContactBook
from inbox_store import InboxMessage
from ios_text import TEXTS_APP, without_reply_wording
from group_chat import SENT_PREFIX, chat_key, chat_label, is_trigger
from sent import Sent
from store import Stored

# Apps whose notifications come from a person. Edit freely; unknown apps count as "other".
PEOPLE_APPS = frozenset({
    TEXTS_APP, "com.apple.mobilephone", "com.apple.facetime",
    "net.whatsapp.WhatsApp", "com.facebook.Messenger", "com.toyopagroup.picaboo",
    "ph.telegra.Telegraph", "org.whispersystems.signal", "com.hammerandchisel.discord",
    "",  # iOS sends some call notifications with no app id
})

# Apps whose sender can be answered with a text from this PC.
TEXTABLE_APPS = frozenset({TEXTS_APP, "com.apple.mobilephone", "com.apple.facetime", ""})


@dataclass(frozen=True)
class SenderGroup:
    sender: str  # the person; for a group chat, the group's name
    items: tuple[Stored, ...]  # oldest first
    sent: tuple[Sent, ...] = ()  # texts sent to this sender from the PC, oldest first
    chat: str = ""  # group chat name: iOS puts it in the subtitle of Messages notifications
    inbox: tuple[InboxMessage, ...] = ()  # texts seen only in the phone's inbox list, oldest first

    @property
    def label(self) -> str:
        return f"{chat_label(self.chat)} (group)" if self.chat else self.sender

    @property
    def replyable(self) -> bool:
        """A group chat (replies go through your iPhone Shortcut), or a one-to-one thread whose
        latest message came through texting or a call."""
        if self.chat:
            return True
        if not self.items:
            return bool(self.sent or self.inbox)
        return self.items[-1].notification.app in TEXTABLE_APPS

    @property
    def last_activity(self) -> str:
        return max(entry_time(entry) for entry in (*self.items[-1:], *self.sent[-1:], *self.inbox[-1:]))

    def entries(self) -> list["Entry"]:
        """Received, sent and inbox-only messages together, oldest first."""
        return sorted([*self.items, *self.sent, *self.inbox], key=entry_time)


Entry = Stored | Sent | InboxMessage


def entry_time(entry: Entry) -> str:
    if isinstance(entry, Sent):
        return entry.sent_at
    if isinstance(entry, InboxMessage):
        return entry.received
    return note_time(entry)


def note_time(item: Stored) -> str:
    """When the PC got it, or the phone's earlier time for one the PC caught up on after an outage,
    so those keep their real order. Never later than the PC's time, so replies sent from the PC
    (PC clock) stay after what they answer even if the phone's clock is ahead of the PC's."""
    received = item.notification.received_at
    try:
        posted = datetime.fromisoformat(item.notification.posted_at[:19]).isoformat(timespec="seconds")
    except ValueError:
        return received
    return min(posted, received)


@dataclass(frozen=True)
class Summary:
    people_items: int
    people: int
    other_items: int
    unread_people_items: int




def sender_of(item: Stored) -> str:
    note = item.notification
    title = note.title or "Unknown"
    return without_reply_wording(title) if note.app == TEXTS_APP else title


def chat_of(item: Stored) -> str:
    """'' for one-to-one; a named group's name; 'people:…' for an unnamed group (see group_chat)."""
    return chat_key(item)


def message_text(item: Stored) -> str:
    """One line: subtitle (if any) and message, whitespace collapsed."""
    note = item.notification
    text = " | ".join(part for part in (note.subtitle, note.message) if part)
    return " ".join(text.split())


def line_text(item: Stored, group: "SenderGroup") -> str:
    """How a received message reads inside its thread: group lines say who spoke."""
    if not group.chat:
        return message_text(item)
    return f"{sender_of(item)}: {' '.join(item.notification.message.split())}"


def address_names(addresses: Iterable[str], items: Iterable[Stored], saved: Mapping[int, str],
                  book: ContactBook | None) -> dict[str, str]:
    """The thread each number or email (of a sent or phone-list text) belongs to. Exact evidence only:
    a number joins its contact; an email joins the person iOS named on a text linked to exactly that
    email (and no one else), else the thread iOS named after the email itself (any case)."""
    items = list(items)
    linked: dict[str, set[str]] = {}
    titled: dict[str, str] = {}
    for item in items:
        if not is_person(item):
            continue
        source = saved.get(item.id)
        if source and is_email(source):
            linked.setdefault(email_of(source), set()).add(sender_of(item))
        if email_of(sender_of(item)):
            titled.setdefault(email_of(sender_of(item)), sender_of(item))
    names = {}
    for address in addresses:
        email = email_of(address)
        if email is None:
            name = book.name_for_number(address) if book is not None else None
        elif len(linked.get(email, ())) == 1:
            name = next(iter(linked[email]))
        else:
            name = None if linked.get(email) else titled.get(email)
        if name:
            names[address] = name
    return names


def is_person(item: Stored) -> bool:
    return item.notification.app in PEOPLE_APPS


def group_held(items: list[Stored], sent: list[Sent] = (), names: dict[str, str] | None = None,
               inbox: list[InboxMessage] = (), strays: dict[int, str] | None = None
               ) -> tuple[list[SenderGroup], list[Stored]]:
    """People grouped by sender (each group chat as one thread), most recently active first;
    other apps oldest first. Texts sent from the PC join the person they went to.
    """
    by_thread: dict[tuple[str, str], list[Stored]] = {}
    for item in sorted(items, key=lambda s: (note_time(s), s.id)):
        if is_person(item) and not is_trigger(item.notification.message):  # your own Shortcut triggers
            chat = chat_of(item)  # a group chat is one thread, whoever spoke
            by_thread.setdefault((chat, chat) if chat else (sender_of(item), ""), []).append(item)
    sent_to: dict[tuple[str, str], list[Sent]] = {}
    for message in sorted(sent, key=lambda s: (s.sent_at, s.id)):
        name = (names or {}).get(message.number, message.name) if message.name == message.number else message.name
        if message.name.startswith(SENT_PREFIX):  # a reply to a group joins that group's thread
            chat = (strays or {}).get(message.id) or message.name[len(SENT_PREFIX):]  # where it really went
            sent_to.setdefault((chat, chat), []).append(message)
            continue
        sent_to.setdefault((name, ""), []).append(message)
    seen_in_inbox: dict[tuple[str, str], list[InboxMessage]] = {}
    for message in sorted(inbox, key=lambda m: (m.received, m.handle)):
        seen_in_inbox.setdefault(((names or {}).get(message.number) or message.number, ""), []).append(message)
    keys = list(dict.fromkeys([*by_thread, *sent_to, *seen_in_inbox]))
    groups = [SenderGroup(name, tuple(by_thread.get((name, chat), ())), tuple(sent_to.get((name, chat), ())), chat,
                          tuple(seen_in_inbox.get((name, chat), ()))) for name, chat in keys]
    groups.sort(key=lambda g: g.last_activity, reverse=True)
    others = sorted((i for i in items if not is_person(i)), key=lambda s: (note_time(s), s.id))
    return groups, others


def summarize(items: list[Stored]) -> Summary:
    people = [item for item in items if is_person(item)]
    return Summary(people_items=len(people), people=len({sender_of(i) for i in people}),
                   other_items=len(items) - len(people),
                   unread_people_items=sum(1 for i in people if i.removed_at is None))

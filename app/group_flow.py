"""Group replies end to end, without Qt: check the members, ask when needed, build the Shortcut text,
and spot replies that seem to have reached a separate thread."""
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from types import MappingProxyType

from contacts import ContactBook
from group_chat import STRAY_WITHIN, chat_label, stray_reply, trigger_text
from group_send import Plan, plan, person
from group_store import GroupStore
from prefs import PrefStore
from reply_target import GROUP_SETUP, GroupContext
from sent import SentStore
from store import Store

LOOKBACK = timedelta(days=90)  # how far back posts count for members and for older side threads
KEEP = timedelta(days=30)  # as long as sent texts are kept

AskMembers = Callable[[str, Plan], list[str] | None]  # chat, plan -> confirmed names, or None to cancel


@dataclass(frozen=True)
class Ready:
    own_number: str
    trigger: str  # what is texted to your own number
    members: tuple[str, ...]


def _iso(moment: datetime) -> str:
    return moment.isoformat(timespec="seconds")


class GroupReplies:
    def __init__(self, groups: GroupStore, prefs: PrefStore, store: Store, sent: SentStore, ask_members: AskMembers):
        self.groups, self.prefs, self.store, self.sent = groups, prefs, store, sent
        self.ask_members = ask_members

    def current(self, chat: str, book: ContactBook | None, now: datetime) -> Plan:
        items = self.store.between(_iso(now - LOOKBACK), _iso(now))
        saved, confirmed_at = self.groups.members(chat)
        return plan(chat, items, saved, confirmed_at, book, self.prefs.own_number())

    def edit(self, chat: str, book: ContactBook | None, now: datetime) -> Plan | None:
        """Shows the members box; saves your answer. None if you cancelled."""
        names = self.ask_members(chat, self.current(chat, book, now))
        if names is None:
            return None
        self.groups.confirm(chat, names, _iso(now))
        return self.current(chat, book, now)

    def prepare(self, chat: str, text: str, book: ContactBook | None, now: datetime) -> Ready | str:
        """Ready to send, or why not ('' when you cancelled: nothing to say)."""
        own = self.prefs.own_number()
        if own is None:
            return GROUP_SETUP
        current = self.current(chat, book, now)
        if current.partial:
            return "Not sent: iOS didn't list everyone in this group. Reply on the phone."
        if not current.confirmed:
            current = self.edit(chat, book, now)
            if current is None:
                return ""
        if current.problems:
            return "Not sent: " + "; ".join(current.problems) + "."
        if not current.ready:
            return "Not sent: a group reply needs at least two other people."
        try:
            names = tuple(person(m) for m in current.members)  # shown, and compared with iOS's names
            return Ready(own, trigger_text(current.addresses, text, self.prefs.group_token()), names)
        except ValueError as error:
            return f"Not sent: {error}."

    def _spot_strays(self, now: datetime) -> None:
        """Checks recent replies not yet placed; a found thread is saved so it never moves back."""
        open_sends = [s for s in self.groups.sends_since(_iso(now - STRAY_WITHIN)) if s.stray is None]
        if not open_sends:
            return
        items = self.store.between(_iso(datetime.fromisoformat(open_sends[0].sent_at) - LOOKBACK), _iso(now))
        for send in open_sends:
            row = self.sent.get(send.sent_id)
            if row is None or row.status == "failed":
                continue
            key = stray_reply(send, items)
            if key:
                self.groups.set_stray(send.sent_id, key)

    def context(self, now: datetime) -> GroupContext:
        self._spot_strays(now)
        sends = [s for s in self.groups.sends_since(_iso(now - KEEP)) if s.stray]
        strays = {}
        for send in sends:
            confirmed_at = self.groups.members(send.chat)[1]
            if not (confirmed_at and confirmed_at > send.sent_at):  # the warning ends once you fix the members
                strays[send.chat] = chat_label(send.stray)
        return GroupContext(self.prefs.own_number(), MappingProxyType(strays),
                            MappingProxyType({s.sent_id: s.stray for s in sends}),
                            MappingProxyType({chat: tuple(person(m) for m in members)
                                              for chat, members in self.groups.all_members().items()}))

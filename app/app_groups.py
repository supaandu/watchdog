"""The window's side of group replies (mixed into FocusApp): send, edit members, one-time setup.

Watchdog texts your own number a trigger with the members' numbers/emails, and your iPhone
automation sends the message on to exactly them.
"""
import logging
import sqlite3
from datetime import datetime

from PySide6.QtWidgets import QSystemTrayIcon

from group_chat import GROUP_KEYWORD, SENT_PREFIX, UNNAMED_PREFIX, chat_label
from group_flow import GroupReplies, Ready
from group_send import Plan
from group_store import GroupStore
from sessions import iso
from ui_group import GroupMembersDialog, GroupSetupDialog

log = logging.getLogger("watchdog.window")


class GroupRepliesMixin:
    """Needs from FocusApp: store, prefs, sent, jobs, tray, book, held, history, refresh()."""

    def _build_groups(self) -> None:
        self.group_store = GroupStore(self.store.db)
        self.group_replies = GroupReplies(self.group_store, self.prefs, self.store, self.sent, self.ask_members)
        for window in (self.held, self.history):
            window.reply.members_requested.connect(self.edit_members)

    def ask_members(self, chat: str, plan: Plan) -> list[str] | None:
        unnamed = chat.startswith(UNNAMED_PREFIX)
        dialog = GroupMembersDialog(chat_label(chat), plan.members, self.book, editable=not unnamed, new=plan.new)
        return dialog.names() if dialog.exec() else None

    def send_group(self, chat: str, text: str, bar=None) -> None:
        now = datetime.now()
        try:
            result = self.group_replies.prepare(chat, text, self.book, now)
            if isinstance(result, Ready):
                sent_id = self.sent.add(SENT_PREFIX + chat, result.own_number, text, iso(now))
                self.group_store.record_send(sent_id, chat, result.members, iso(now))
        except sqlite3.Error:
            log.exception("could not prepare a group reply")
            result = "Watchdog's database is busy. Try again."
        except Exception:  # never lose the typed reply to an unexpected error
            log.exception("group reply failed")
            result = "Something went wrong; nothing was sent."
        if not isinstance(result, Ready):
            if bar is not None:
                bar.restore(SENT_PREFIX + chat, text)
            if result:
                self.tray.showMessage("Group reply not sent", result, QSystemTrayIcon.Warning, 8000)
            return
        self.jobs.send(sent_id, result.own_number, result.trigger)
        self.refresh()

    def edit_members(self, chat: str) -> None:
        try:
            self.group_replies.edit(chat, self.book, datetime.now())
        except sqlite3.Error:
            log.exception("could not save group members")
            self.tray.showMessage("Not saved", "Watchdog's database is busy. Try again.",
                                  QSystemTrayIcon.Warning, 6000)
        self.refresh()

    def setup_groups(self) -> None:
        dialog = GroupSetupDialog(self.prefs.own_number(), GROUP_KEYWORD + self.prefs.group_token())
        if not dialog.exec():
            return
        try:
            self.prefs.set_own_number(dialog.number.text())
        except ValueError:
            self.tray.showMessage("Not saved", "That isn't a phone number.", QSystemTrayIcon.Warning, 6000)
        except sqlite3.Error:
            log.exception("could not save your number")
        self.refresh()

    def _show_group_context(self) -> None:
        try:
            context = self.group_replies.context(datetime.now())
        except sqlite3.Error:
            return  # keep the last one; the next refresh retries
        for window in (self.held, self.history):
            window.set_group_context(context)

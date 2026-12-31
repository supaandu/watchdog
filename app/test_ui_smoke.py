"""Builds every window off-screen with sample data. Set WATCHDOG_SHOTS=<dir> to save screenshots."""
import os
from dataclasses import replace
from datetime import datetime, timedelta

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from records import Notification  # noqa: E402
from sessions import SessionStore  # noqa: E402
from status import StatusStore  # noqa: E402
from store import Store  # noqa: E402
from ui_held import HeldWindow  # noqa: E402
from ui_model import held_in, take_snapshot  # noqa: E402
from ui_start import StartDialog  # noqa: E402
from ui_summary import SummaryDialog  # noqa: E402

START = datetime(2026, 12, 23, 14, 0, 0)
BASE = Notification(connection=1, uid=0, app="com.apple.MobileSMS", title="Sam", subtitle="", message="",
                    posted_at="", received_at="", silent=False, pre_existing=False)
SAMPLE = [  # (minutes after start, app, sender, text, read on phone)
    (3, "com.apple.MobileSMS", "Sam", "are we still on for dinner?", False),
    (9, "com.apple.MobileSMS", "Alex", "<b>not bold</b> lol", False),
    (12, "com.apple.MobileSMS", "Sam", "running 10 min late", True),
    (15, "net.kortina.labs.Venmo", "Venmo", "Jo paid you $12.00", False),
    (20, "com.apple.mobilephone", "Mum", "Missed Call", False),
    (22, "com.google.photos", "Framed:", "A day to remember", False),
]


@pytest.fixture(scope="module")
def qt_app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def filled():
    with Store(":memory:") as store:
        sessions, status = SessionStore(store.db), StatusStore(store.db)
        session = sessions.start("studying, unless dinner plans change", START + timedelta(minutes=50), START)
        for uid, (minutes, app, sender, text, read) in enumerate(SAMPLE):
            at = (START + timedelta(minutes=minutes)).isoformat()
            store.save(replace(BASE, uid=uid, app=app, title=sender, message=text, posted_at=at, received_at=at))
            if read:
                store.mark_removed(1, uid, at)
        yield store, sessions, status, session


def shoot(widget, name):
    folder = os.environ.get("WATCHDOG_SHOTS")
    widget.show()
    if folder:
        widget.grab().save(os.path.join(folder, f"{name}.png"))
    widget.close()


def test_held_window_lists_people_and_folds_other_apps(qt_app, filled):
    store, sessions, status, _ = filled
    now = START + timedelta(minutes=25)
    status.write(flowing=False, now=now)
    window = HeldWindow()
    window.update_from(take_snapshot(store, sessions, status, now), now)
    labels = [window.tree.topLevelItem(i).text(0) for i in range(window.tree.topLevelItemCount())]
    assert labels == ["Mum", "Sam", "Alex", "Other apps (2)"]
    assert not window.banner.isHidden()
    shoot(window, "held")


def test_summary_saves_answers(qt_app, filled):
    store, sessions, _, session = filled
    sessions.end(session.id, START + timedelta(minutes=30))
    ended = sessions.get(session.id)
    dialog = SummaryDialog(ended, held_in(store, ended), sessions)
    from PySide6.QtWidgets import QPushButton
    yes_buttons = [b for b in dialog.findChildren(QPushButton) if b.text() == "Yes"]
    assert len(yes_buttons) == 4  # one per message from a person
    yes_buttons[0].click()
    assert list(sessions.feedback(session.id).values()) == [True]
    shoot(dialog, "summary")


def test_empty_held_window_says_nothing_yet(qt_app):
    with Store(":memory:") as store:
        sessions, status = SessionStore(store.db), StatusStore(store.db)
        sessions.start("x", START + timedelta(minutes=50), START)
        window = HeldWindow()
        window.update_from(take_snapshot(store, sessions, status, START), START)
    assert window.tree.topLevelItem(0).text(0) == "Nothing yet"


def test_start_dialog_rejects_a_bad_time(qt_app):
    dialog = StartDialog()
    dialog.until.setText("later")
    dialog._accept()
    assert dialog.planned_end is None and "5pm" in dialog.error.text()
    dialog.until.setText("")
    dialog._accept()
    assert dialog.planned_end is not None
    shoot(dialog, "start")


def sample_book():
    from contacts import ContactBook
    from pbap import Contact
    return ContactBook([Contact("Sam", ("+1 555 123 4567",)), Contact("Alex", ("555 222 3333",)),
                        Contact("Samira Khan", ("555 444 5555",))])


def select_sender(window, name):
    for i in range(window.tree.topLevelItemCount()):
        if window.tree.topLevelItem(i).text(0) == name:
            window.tree.setCurrentItem(window.tree.topLevelItem(i))
            return
    raise AssertionError(name)


def test_reply_bar_targets_the_selected_sender(qt_app, filled):
    from sent import SentStore
    store, sessions, status, _ = filled
    now = START + timedelta(minutes=25)
    sent = SentStore(store.db)
    sent.add("Sam", "+15551234567", "see you at 7", (START + timedelta(minutes=13)).isoformat())
    window = HeldWindow()
    window.set_contacts(sample_book())
    window.update_from(take_snapshot(store, sessions, status, now, sent), now)
    assert not window.reply.send_button.isEnabled()  # nothing selected yet
    requests = []
    window.reply.send_requested.connect(lambda *args: requests.append(args))
    select_sender(window, "Sam")
    sam = window.tree.currentItem()
    assert any("You: see you at 7" in sam.child(i).text(1) for i in range(sam.childCount()))
    window.reply.text.setText("on my way")
    window.reply.send_button.click()
    assert requests == [("Sam", "+15551234567", "on my way")]
    assert window.reply.text.text() == ""
    shoot(window, "held_reply")


def test_reply_bar_explains_when_it_cannot_reply(qt_app, filled):
    store, sessions, status, _ = filled
    now = START + timedelta(minutes=25)
    window = HeldWindow()
    window.update_from(take_snapshot(store, sessions, status, now), now)
    select_sender(window, "Sam")
    assert "Loading contacts" in window.reply.status.text()
    window.set_contacts(sample_book())
    select_sender(window, "Mum")
    assert not window.reply.send_button.isEnabled()
    assert "not in your contacts" in window.reply.status.text()


def test_compose_dialog_finds_contacts_and_numbers(qt_app):
    from ui_compose import ComposeDialog
    dialog = ComposeDialog(sample_book())
    dialog.to.setText("sam")
    assert dialog.matches.count() == 2
    dialog.matches.setCurrentRow(1)
    assert dialog.recipient() == ("Samira Khan", "5554445555")
    dialog.message.setPlainText("hi")
    assert dialog.send_button.isEnabled()
    dialog.to.setText("+1 (555) 000-1111")
    assert dialog.recipient() == ("+15550001111", "+15550001111")
    dialog.to.setText("nobody")
    assert dialog.recipient() is None and not dialog.send_button.isEnabled()
    shoot(dialog, "compose")


def test_draft_stays_with_its_person(qt_app):
    from ui_reply import ReplyBar
    bar = ReplyBar()
    bar.set_target("Alice", "111", "")
    bar.text.setText("secret for alice")
    bar.set_target("Bob", "222", "")
    assert bar.text.text() == ""
    bar.set_target("Alice", "111", "")
    assert bar.text.text() == "secret for alice"


def test_new_messages_do_not_steal_the_reply_box(qt_app, filled):
    store, sessions, status, _ = filled
    now = START + timedelta(minutes=25)
    window = HeldWindow()
    window.set_contacts(sample_book())
    window.update_from(take_snapshot(store, sessions, status, now), now)
    select_sender(window, "Sam")
    window.reply.text.setText("half typed")
    store.save(replace(BASE, uid=99, title="Alex", message="new", posted_at=now.isoformat(),
                       received_at=now.isoformat()))
    changes = []
    window.reply.text.textChanged.connect(changes.append)
    window.update_from(take_snapshot(store, sessions, status, now), now)
    assert window.reply.name == "Sam" and window.reply.text.isEnabled()
    assert window.reply.text.text() == "half typed" and changes == []


def test_group_chat_needs_the_group_replies_setup_first(qt_app, filled):
    store, sessions, status, _ = filled
    now = START + timedelta(minutes=25)
    store.save(replace(BASE, uid=77, title="Sam", subtitle="Dinner crew", message="who's in",
                       posted_at=now.isoformat(), received_at=now.isoformat()))
    window = HeldWindow()
    window.set_contacts(sample_book())
    window.update_from(take_snapshot(store, sessions, status, now), now)
    select_sender(window, "Dinner crew (group)")
    assert not window.reply.send_button.isEnabled() and "Group replies" in window.reply.status.text()


def test_compose_needs_an_explicit_choice_and_enter_does_not_send(qt_app):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from ui_compose import ComposeDialog
    dialog = ComposeDialog(sample_book())
    dialog.message.setPlainText("hi")
    dialog.to.setText("al")
    assert dialog.recipient() is None and not dialog.send_button.isEnabled()
    QTest.keyClick(dialog.to, Qt.Key_Return)
    assert dialog.result() == 0 and not dialog.isVisible()
    dialog.matches.setCurrentRow(0)
    assert dialog.recipient() == ("Alex", "5552223333")
    assert "Alex" in dialog.send_button.text()


def test_compose_rejects_short_numbers_and_long_text(qt_app):
    from ui_compose import ComposeDialog
    from ui_reply import MAX_TEXT
    dialog = ComposeDialog(sample_book())
    dialog.to.setText("555")
    assert dialog.recipient() is None
    dialog.to.setText("+1 555 000 1111")
    dialog.message.setPlainText("x" * (MAX_TEXT + 1))
    assert not dialog.send_button.isEnabled() and str(MAX_TEXT) in dialog.counter.text()


def test_compose_lists_each_number_of_a_contact(qt_app):
    from contacts import ContactBook
    from pbap import Contact
    from ui_compose import ComposeDialog
    dialog = ComposeDialog(ContactBook([Contact("Kim", ("555 111 2222", "555 333 4444"))]))
    dialog.to.setText("kim")
    assert dialog.matches.count() == 2


def test_end_button_shows_only_during_a_session(qt_app, filled):
    store, sessions, status, session = filled
    now = START + timedelta(minutes=25)
    window = HeldWindow()
    window.update_from(take_snapshot(store, sessions, status, now), now)
    assert not window.end_button.isHidden() and window.start_button.isHidden()
    sessions.end(session.id, now)
    window.update_from(take_snapshot(store, sessions, status, now), now)
    assert window.end_button.isHidden() and not window.start_button.isHidden()


def test_reply_uses_the_number_the_message_came_from(qt_app, filled):
    from senders import SenderDirectory
    store, sessions, status, _ = filled
    now = START + timedelta(minutes=25)
    window = HeldWindow()
    window.set_contacts(sample_book())
    window.update_from(take_snapshot(store, sessions, status, now), now)
    sam_last = (START + timedelta(minutes=12)).strftime("%Y%m%dT%H%M%S")
    window.set_directory(SenderDirectory().merged([("x", "+1 555 777 8888", sam_last)]))
    select_sender(window, "Sam")
    assert window.reply.number is None  # the message number is not one saved for Sam: blocked
    assert "isn't saved for Sam" in window.reply.status.text()
    select_sender(window, "Alex")
    assert window.reply.number == "5552223333" and "contacts" in window.reply.status.text()


def test_reply_double_checks_the_message_number_against_contacts(qt_app, filled):
    from senders import SenderDirectory
    store, sessions, status, _ = filled
    now = START + timedelta(minutes=25)
    window = HeldWindow()
    window.set_contacts(sample_book())
    window.update_from(take_snapshot(store, sessions, status, now), now)
    sam_last = (START + timedelta(minutes=12)).strftime("%Y%m%dT%H%M%S")
    window.set_directory(SenderDirectory().merged([("x", "15551234567", sam_last)]))
    select_sender(window, "Sam")
    assert window.reply.number == "+15551234567" or window.reply.number == "15551234567"
    assert "matches contacts" in window.reply.status.text()


def test_unknown_sender_uses_the_message_number(qt_app):
    from senders import SenderDirectory
    with Store(":memory:") as store:
        sessions, status = SessionStore(store.db), StatusStore(store.db)
        sessions.start("x", START + timedelta(minutes=50), START)
        at = (START + timedelta(minutes=5)).isoformat()
        store.save(replace(BASE, uid=5, title="Taylor", message="hey", posted_at=at, received_at=at))
        now = START + timedelta(minutes=6)
        window = HeldWindow()
        window.set_contacts(sample_book())
        window.set_directory(SenderDirectory().merged([("x", "+15556660000", (START + timedelta(minutes=5)).strftime("%Y%m%dT%H%M%S"))]))
        window.update_from(take_snapshot(store, sessions, status, now), now)
    select_sender(window, "Taylor")
    assert window.reply.number == "+15556660000" and "not in your contacts" in window.reply.status.text()


def test_calls_are_never_matched_to_a_text_number(qt_app):
    from senders import SenderDirectory
    with Store(":memory:") as store:
        sessions, status = SessionStore(store.db), StatusStore(store.db)
        sessions.start("x", START + timedelta(minutes=50), START)
        at = (START + timedelta(minutes=5)).isoformat()
        store.save(replace(BASE, uid=5, app="com.apple.mobilephone", title="Sam", message="Missed Call",
                           posted_at=at, received_at=at))
        now = START + timedelta(minutes=6)
        window = HeldWindow()
        window.set_contacts(sample_book())
        window.set_directory(SenderDirectory().merged([("bob", "+15558887777", (START + timedelta(minutes=5)).strftime("%Y%m%dT%H%M%S"))]))
        window.update_from(take_snapshot(store, sessions, status, now), now)
    select_sender(window, "Sam")
    assert window.reply.number == "+15551234567" and "from contacts" in window.reply.status.text()


def test_sent_only_thread_keeps_the_number_used(qt_app):
    from sent import SentStore
    with Store(":memory:") as store:
        sessions, status, sent = SessionStore(store.db), StatusStore(store.db), SentStore(store.db)
        sessions.start("x", START + timedelta(minutes=50), START)
        sent.add("Sam", "+15550009999", "hi", (START + timedelta(minutes=2)).isoformat())
        now = START + timedelta(minutes=6)
        window = HeldWindow()
        window.set_contacts(sample_book())
        window.update_from(take_snapshot(store, sessions, status, now, sent), now)
    select_sender(window, "Sam")
    assert window.reply.number == "+15550009999"


def test_number_change_under_a_draft_needs_a_second_press(qt_app):
    from ui_reply import ReplyBar
    bar = ReplyBar()
    sent = []
    bar.send_requested.connect(lambda *args: sent.append(args))
    bar.set_target("Sam", "111", "Reply to Sam")
    bar.text.setText("hello")
    bar.set_target("Sam", "222", "Reply to Sam")
    bar.send_button.click()
    assert sent == [] and "changed" in bar.status.text()
    bar.send_button.click()
    assert sent == [("Sam", "222", "hello")]


def test_history_lists_conversations_and_shows_messages(qt_app, filled):
    from sent import SentStore
    from ui_history import HistoryWindow
    store, sessions, status, _ = filled
    now = START + timedelta(minutes=25)
    sent = SentStore(store.db)
    sent.add("Sam", "+15551234567", "see you at 7", (START + timedelta(minutes=13)).isoformat())
    window = HistoryWindow()
    window.set_contacts(sample_book())
    window.update_from(store.between(START.isoformat(), now.isoformat()), sent.between(START.isoformat(), now.isoformat()), now)
    names = [window.conversations.item(i).data(Qt.UserRole) for i in range(window.conversations.count())]
    assert names == ["Mum", "Sam", "Alex"]  # people only, newest first; other apps left out
    window.conversations.setCurrentRow(1)
    lines = [window.messages.item(i).text() for i in range(window.messages.count())]
    assert lines[0] == "Today" and any("You: see you at 7" in line for line in lines)
    assert window.reply.number == "+15551234567"
    window.search.setText("al")
    visible = [window.conversations.item(i).data(Qt.UserRole) for i in range(window.conversations.count())
               if not window.conversations.item(i).isHidden()]
    assert visible == ["Alex"]
    shoot(window, "history")


def test_history_shows_texts_that_made_no_notification(qt_app, filled):
    from inbox_store import InboxMessage
    from ui_history import HistoryWindow
    store, *_ = filled
    now = START + timedelta(minutes=25)
    window = HistoryWindow()
    window.set_contacts(sample_book())
    extra = [InboxMessage("H1", "+15551234567", "chat was open", (START + timedelta(minutes=20)).isoformat(), True),
             InboxMessage("H2", "+15550009999", "new number", (START + timedelta(minutes=21)).isoformat(), False)]
    window.update_from(store.between(START.isoformat(), now.isoformat()), [], now, extra)
    names = [window.conversations.item(i).data(Qt.UserRole) for i in range(window.conversations.count())]
    assert names[0] == "+15550009999" and "Sam" in names
    window.conversations.setCurrentRow(names.index("Sam"))
    lines = [window.messages.item(i).text() for i in range(window.messages.count())]
    assert any("chat was open" in line and "no notification" in line for line in lines)
    window.conversations.setCurrentRow(0)
    assert window.reply.number == "+15550009999"


def test_history_marks_gaps_inside_a_conversation(qt_app, filled):
    from coverage_store import Gap
    from ui_history import HistoryWindow
    store, *_ = filled
    now = START + timedelta(minutes=25)
    window = HistoryWindow()
    gap = Gap(START + timedelta(minutes=5), START + timedelta(minutes=11))
    early = Gap(START - timedelta(hours=3), START - timedelta(hours=2))
    window.update_from(store.between(START.isoformat(), now.isoformat()), [], now, [], [early, gap])
    names = [window.conversations.item(i).data(Qt.UserRole) for i in range(window.conversations.count())]
    window.conversations.setCurrentRow(names.index("Sam"))
    lines = [window.messages.item(i).text() for i in range(window.messages.count())]
    gap_lines = [i for i, line in enumerate(lines) if "PC not receiving" in line]
    assert len(gap_lines) == 1  # the early gap predates the conversation
    before, after = lines[gap_lines[0] - 1], lines[gap_lines[0] + 1]
    assert "2:03 PM" in before and "2:12 PM" in after
    assert not window.messages.item(gap_lines[0]).flags() & Qt.ItemIsSelectable
    window.update_from(store.between(START.isoformat(), now.isoformat()), [], now, [], [])
    window.conversations.setCurrentRow(names.index("Sam"))
    assert not any("PC not receiving" in window.messages.item(i).text() for i in range(window.messages.count()))


def test_history_gap_screenshot(qt_app, filled):
    from coverage_store import Gap
    from ui_history import HistoryWindow
    store, *_ = filled
    now = START + timedelta(minutes=25)
    window = HistoryWindow()
    window.update_from(store.between(START.isoformat(), now.isoformat()), [], now, [],
                       [Gap(START + timedelta(minutes=5), START + timedelta(minutes=11))])
    names = [window.conversations.item(i).data(Qt.UserRole) for i in range(window.conversations.count())]
    window.conversations.setCurrentRow(names.index("Sam"))
    shoot(window, "history_gap")


def test_group_thread_shows_who_said_each_line_in_both_windows(qt_app, filled):
    from ui_history import HistoryWindow
    store, sessions, status, _ = filled
    now = START + timedelta(minutes=25)
    for uid, who, minute in ((80, "Sam", 21), (81, "Alex", 22), (82, "Sam replied to you", 23)):
        moment = (START + timedelta(minutes=minute)).isoformat()
        store.save(replace(BASE, uid=uid, title=who, subtitle="Dinner crew", message=f"msg{uid}",
                           posted_at=moment, received_at=moment))
    held = HeldWindow()
    held.update_from(take_snapshot(store, sessions, status, now), now)
    parent = next(held.tree.topLevelItem(i) for i in range(held.tree.topLevelItemCount())
                  if held.tree.topLevelItem(i).text(0) == "Dinner crew (group)")
    assert [parent.child(i).text(1) for i in range(parent.childCount())] == ["Sam: msg80", "Alex: msg81", "Sam: msg82"]
    history = HistoryWindow()
    history.update_from(store.between(START.isoformat(), now.isoformat()), [], now)
    names = [history.conversations.item(i).data(Qt.UserRole) for i in range(history.conversations.count())]
    history.conversations.setCurrentRow(names.index("Dinner crew (group)"))
    lines = [history.messages.item(i).text() for i in range(history.messages.count())]
    assert [line.split("   ", 1)[1] for line in lines if "msg8" in line] == ["Sam: msg80", "Alex: msg81", "Sam: msg82"]
    assert "Sam: msg82" in history.conversations.item(names.index("Dinner crew (group)")).text()
    assert not history.reply.send_button.isEnabled() and "Group replies" in history.reply.status.text()


def test_summary_lists_a_group_chat_once_with_speakers(qt_app, filled):
    from PySide6.QtWidgets import QLabel
    store, sessions, _, session = filled
    for uid, who, minute in ((90, "Sam", 21), (91, "Alex", 22)):
        moment = (START + timedelta(minutes=minute)).isoformat()
        store.save(replace(BASE, uid=uid, title=who, subtitle="Dinner crew", message=f"g{uid}",
                           posted_at=moment, received_at=moment))
    sessions.end(session.id, START + timedelta(minutes=30))
    ended = sessions.get(session.id)
    dialog = SummaryDialog(ended, held_in(store, ended), sessions)
    texts = [label.text() for label in dialog.findChildren(QLabel)]
    assert texts.count("<b>Dinner crew (group)</b>") == 1
    assert "Sam: g90" in texts and "Alex: g91" in texts


def test_a_typed_number_that_belongs_to_a_contact_uses_their_name(qt_app):
    from ui_compose import ComposeDialog
    dialog = ComposeDialog(sample_book())
    dialog.to.setText("+1 (555) 222-3333")
    assert dialog.recipient() == ("Alex", "+15552223333")  # joins Alex's thread, not a new one


def test_a_typed_email_address_is_a_recipient_in_one_form(qt_app):
    from ui_compose import ComposeDialog
    dialog = ComposeDialog(sample_book())
    dialog.to.setText(" Al@iCloud.com ")
    assert dialog.recipient() == ("al@icloud.com", "al@icloud.com")
    dialog.to.setText("al@icloud")  # not finished: a search, not a recipient
    assert dialog.recipient() is None


def test_an_unconfirmed_email_send_says_why_in_the_toast(qt_app):
    from phone_ops import send_status
    assert send_status({"ok": False, "unknown": True, "error": "the iPhone recorded a different recipient"}) == "unknown"
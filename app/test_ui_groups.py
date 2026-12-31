"""Group replies in the window: confirm members once, text the Shortcut trigger to your own number."""
import os
from datetime import datetime, timedelta

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

import focus_app  # noqa: E402
from contacts import ContactBook  # noqa: E402
from pbap import Contact  # noqa: E402
from records import Notification  # noqa: E402
from store import Store  # noqa: E402

BOOK = ContactBook([Contact("Riley", ("5551110000",)), Contact("Jo", ("5552220000",)),
                    Contact("Kim", ("5553330000",))])


@pytest.fixture(scope="module")
def qt_app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def running(qt_app, monkeypatch):
    for name in ("load_contacts", "load_inbox"):
        monkeypatch.setattr(focus_app.PhoneJobs, name, lambda self: None)
    sends, toasts = [], []
    monkeypatch.setattr(focus_app.PhoneJobs, "send", lambda self, sent_id, number, text: sends.append((number, text)))
    with Store(":memory:") as store:
        window = focus_app.FocusApp(qt_app, store)
        monkeypatch.setattr(window.tray, "showMessage", lambda *a: toasts.append(a))
        window.book = BOOK
        window.group_replies.ask_members = lambda chat, plan: list(plan.members)  # never a real modal box
        for w in (window.held, window.history):
            w.set_contacts(BOOK)
        try:
            yield store, window, sends, toasts
        finally:
            for w in (window.held, window.history, window.breakthrough):
                w.close()
            window.timer.stop()
            window.contacts_timer.stop()
            window.tray.hide()


_uid = iter(range(1, 10_000))


def group_text(store, title, subtitle, minutes_ago=1):
    at = datetime.now() - timedelta(minutes=minutes_ago)
    store.save(Notification(connection=1, uid=next(_uid), app="com.apple.MobileSMS", title=title, subtitle=subtitle,
                            message="who's in", posted_at=at.isoformat(), received_at=at.isoformat(timespec="seconds"),
                            silent=False, pre_existing=False))


def select_group(window, label):
    window.refresh()  # picks up your number, as the setup dialog does
    window.show_history()
    lst = window.history.conversations
    row = next(r for r in range(lst.count()) if lst.item(r).data(Qt.UserRole) == label)
    lst.setCurrentRow(row)
    return window.history.reply


def test_without_setup_the_group_reply_box_says_how(running):
    store, window, _, _ = running
    group_text(store, "Riley", "Roommates")
    reply = select_group(window, "Roommates (group)")
    assert not reply.text.isEnabled() and "Group replies" in reply.status.text()


def test_first_reply_asks_for_members_then_texts_the_trigger_to_you(running, monkeypatch):
    store, window, sends, _ = running
    window.prefs.set_own_number("5550001111")
    group_text(store, "Riley", "Roommates", 3)
    group_text(store, "Jo", "Roommates", 2)
    window.refresh()
    asked = []
    monkeypatch.setattr(window, "ask_members", lambda chat, plan: asked.append(plan.members) or [*plan.members, "Kim"])
    window.group_replies.ask_members = window.ask_members
    reply = select_group(window, "Roommates (group)")
    assert reply.members_button.isVisible() or not window.history.isVisible()
    reply.text.setText("on my way")
    reply.send_button.click()
    assert asked == [("Jo", "Riley")]
    token = window.prefs.group_token()
    assert sends == [("5550001111", f"#grp{token} 5552220000,5553330000,5551110000 on my way")]
    group = window.history._groups["Roommates (group)"]
    assert [s.text for s in group.sent] == ["on my way"]  # shown as you typed it, in the group
    reply.text.setText("second")
    reply.send_button.click()
    assert len(asked) == 1 and len(sends) == 2


def test_cancelling_members_keeps_your_text_and_sends_nothing(running, monkeypatch):
    store, window, sends, _ = running
    window.prefs.set_own_number("5550001111")
    group_text(store, "Riley", "Roommates")
    window.refresh()
    window.group_replies.ask_members = lambda chat, plan: None
    reply = select_group(window, "Roommates (group)")
    reply.text.setText("draft")
    reply.send_button.click()
    assert sends == [] and reply.text.text() == "draft"


def test_an_unknown_member_number_stops_the_send_and_says_who(running):
    store, window, sends, toasts = running
    window.prefs.set_own_number("5550001111")
    group_text(store, "Stranger", "To you & Riley")
    reply = select_group(window, "Riley & Stranger (group)")
    reply.text.setText("hi")
    reply.send_button.click()
    assert sends == [] and any("Stranger" in str(t) for t in toasts) and reply.text.text() == "hi"


def test_members_dialog_lets_you_remove_anyone_marks_new_people_and_shows_numbers(qt_app):
    from ui_group import GroupMembersDialog
    dialog = GroupMembersDialog("Roommates", ("Jo", "Riley"), BOOK, new=("Riley",))
    assert dialog.list.item(0).flags() & Qt.ItemIsUserCheckable  # anyone can be removed
    assert "(new)" in dialog.list.item(1).text() and "5551110000" in dialog.list.item(1).text()
    assert "Someone new" in dialog.explanation.text()
    assert dialog.windowFlags() & Qt.WindowStaysOnTopHint
    dialog.entry.setText("Nobody")
    assert not dialog.add_typed() and dialog.problem.text()
    dialog.entry.setText("Kim")
    assert dialog.add_typed()
    dialog.list.item(0).setCheckState(Qt.Unchecked)  # Jo left the group
    assert dialog.names() == ["Riley", "Kim"]


def test_setup_shows_your_secret_code_and_limits_the_sender_to_you(qt_app):
    from ui_group import GroupSetupDialog
    dialog = GroupSetupDialog(None, "#grpa1b2c3")
    assert "^#grpa1b2c3 (" in dialog.steps.text() and "Sender: choose yourself" in dialog.steps.text()


def test_an_unnamed_group_box_only_confirms_the_people_ios_listed(qt_app):
    from ui_group import GroupMembersDialog
    dialog = GroupMembersDialog("Jo & Riley", ("Jo", "Riley"), BOOK, editable=False)
    assert "several numbers" in dialog.entry.placeholderText()
    assert all(not (dialog.list.item(i).flags() & Qt.ItemIsUserCheckable) for i in range(dialog.list.count()))
    assert "listed" in dialog.explanation.text()


def test_a_stray_reply_moves_to_the_thread_it_reached_and_the_group_says_so(running):
    store, window, sends, _ = running
    window.prefs.set_own_number("5550001111")
    group_text(store, "Riley", "Roommates", 10)
    group_text(store, "Jo", "Roommates", 9)
    reply = select_group(window, "Roommates (group)")
    reply.text.setText("on my way")
    reply.send_button.click()
    assert len(sends) == 1
    group_text(store, "Jo", "To you & Riley", 0)  # someone answers in a separate thread with exactly those people
    reply = select_group(window, "Roommates (group)")
    assert "separate thread (Jo & Riley)" in reply.status.text() and reply.members_button.isVisibleTo(window.history)
    assert "to Jo & Riley" in reply.status.text()  # who your replies go to, always shown
    groups = window.history._groups
    assert [s.text for s in groups["Jo & Riley (group)"].sent] == ["on my way"]
    assert groups["Roommates (group)"].sent == ()


def test_a_trigger_texted_to_yourself_is_never_stored_as_a_message(tmp_path):
    from datetime import datetime as dt
    import ancs_protocol as ancs
    from sink import StoreSink
    with Store(str(tmp_path / "s.db")) as store:
        sink = StoreSink(store, connection=1)
        event = ancs.Event("added", False, False, False, 4, 5)
        attrs = {0: "com.apple.MobileSMS", 1: "Me", 2: "", 3: "#grpa1b2c3 +15551110000,+15552220000 on my way",
                 5: "20261227T140000"}
        sink.on_added(event, attrs, dt(2026, 12, 27, 14, 0))
        assert store.recent(10) == []


def test_a_trigger_in_the_phones_inbox_list_is_not_shown():
    from inbox_store import InboxMessage, inbox_only
    rows = [InboxMessage("1", "+15550001111", "#grpa1b2c3 +15551110000,+15552220000 hi", "2026-12-27T14:00:00", True),
            InboxMessage("2", "+15551110000", "real text", "2026-12-27T14:01:00", True)]
    assert [r.handle for r in inbox_only(rows, [])] == ["2"]


def test_an_unnamed_group_box_takes_a_number_choice_but_no_new_people(qt_app):
    from ui_group import GroupMembersDialog
    book = ContactBook([Contact("Max", ("5556660000", "5557770000")), Contact("Jo", ("5552220000",)),
                        Contact("Kim", ("5553330000",))])
    dialog = GroupMembersDialog("Jo & Max", ("Jo", "Max"), book, editable=False)
    assert "has 2 numbers" in dialog.list.item(1).text()
    dialog.entry.setText("Kim")
    assert not dialog.add_typed()  # a new person would change the thread
    dialog.entry.setText("555 777 0000")
    assert dialog.add_typed() and "Max <5557770000>" in dialog.names() and len(dialog.names()) == 2


def test_members_box_says_why_a_number_is_missing(qt_app):
    from ui_group import GroupMembersDialog
    without = GroupMembersDialog("Weekend Crew", ("Jo",), None)
    assert "contacts not loaded" in without.list.item(0).text()
    book = ContactBook([Contact("Max", ("5556660000", "5557770000"))])
    dialog = GroupMembersDialog("Weekend Crew", ("Max", "Nobody"), book)
    assert "has 2 numbers" in dialog.list.item(0).text() and "not found in contacts" in dialog.list.item(1).text()



def one_to_one_text(store, title, minutes_ago=1):
    group_text(store, title, "", minutes_ago)


def test_a_group_with_an_email_member_texts_their_email_to_your_shortcut(running):
    store, window, sends, _ = running
    window.prefs.set_own_number("5550001111")
    group_text(store, "Riley", "Roommates", 3)
    group_text(store, "Dev.Lark@Mail.com", "Roommates", 2)
    reply = select_group(window, "Roommates (group)")
    reply.text.setText("on my way")
    reply.send_button.click()
    token = window.prefs.group_token()
    assert sends == [("5550001111", f"#grp{token} dev.lark@mail.com,5551110000 on my way")]


def test_replying_to_an_email_sender_sends_directly_and_shows_in_their_thread(running):
    store, window, sends, toasts = running
    one_to_one_text(store, "al@icloud.com")
    reply = select_group(window, "al@icloud.com")
    reply.text.setText("hey")
    reply.send_button.click()
    assert sends == [("al@icloud.com", "hey")]  # no Shortcut, no setup
    assert [s.text for s in window.history._groups["al@icloud.com"].sent] == ["hey"]
    window._send_finished(window.sent.between("2000", "2100")[-1].id, "sent", "")
    assert any("Text sent" in str(t) for t in toasts)


def test_a_group_reply_still_needs_the_shortcut_setup(running):
    store, window, sends, _ = running
    group_text(store, "al@icloud.com", "Roommates")
    reply = select_group(window, "Roommates (group)")
    assert not reply.text.isEnabled() and "Group replies" in reply.status.text() and sends == []


def test_phone_number_replies_still_go_directly(running):
    store, window, sends, _ = running
    window.prefs.set_own_number("5550001111")
    one_to_one_text(store, "Riley")
    reply = select_group(window, "Riley")
    reply.text.setText("hi")
    reply.send_button.click()
    assert sends == [("5551110000", "hi")]


def test_select_a_member_then_type_their_email_to_reach_them_there(qt_app):
    from ui_group import GroupMembersDialog
    dialog = GroupMembersDialog("Roommates", ("Jo", "Riley"), BOOK)
    dialog.list.setCurrentRow(1)
    dialog.entry.setText("Riley@Mail.com")
    assert dialog.add_typed() and dialog.names() == ["Jo", "Riley <riley@mail.com>"]
    assert "riley@mail.com" in dialog.list.item(1).text() and dialog.list.item(1).text().startswith("Riley")


def test_an_unnamed_group_member_can_be_given_an_email_only_by_selecting_them(qt_app):
    from ui_group import GroupMembersDialog
    dialog = GroupMembersDialog("Jo & Riley", ("Jo", "Riley"), BOOK, editable=False)
    dialog.list.clearSelection()
    dialog.entry.setText("riley@mail.com")
    assert not dialog.add_typed() and "Select" in dialog.problem.text()
    dialog.list.setCurrentRow(1)
    dialog.entry.setText("riley@mail.com")
    assert dialog.add_typed() and dialog.names() == ["Jo", "Riley <riley@mail.com>"]


def test_a_typed_number_of_a_contact_shows_and_saves_as_that_contact(qt_app):
    from ui_group import GroupMembersDialog
    dialog = GroupMembersDialog("Roommates", ("Jo",), BOOK)
    dialog.entry.setText("(555) 333-0000")
    assert dialog.add_typed() and dialog.names() == ["Jo", "Kim <5553330000>"]
    assert dialog.list.item(1).text().startswith("Kim") and "5553330000" in dialog.list.item(1).text()


def test_numbers_saved_earlier_show_their_contact_too(qt_app):
    from ui_group import GroupMembersDialog
    dialog = GroupMembersDialog("Roommates", ("5553330000", "5559998888"), BOOK)
    assert dialog.names() == ["Kim <5553330000>", "5559998888"]  # nobody saved with that number: as typed
    assert dialog.list.item(0).text().startswith("Kim")


def test_a_contact_already_listed_is_not_added_twice_by_their_number(qt_app):
    from ui_group import GroupMembersDialog
    dialog = GroupMembersDialog("Roommates", ("Kim", "Jo"), BOOK)
    dialog.list.clearSelection()
    dialog.entry.setText("5553330000")
    assert dialog.add_typed() and dialog.names() == ["Kim <5553330000>", "Jo"]


def test_a_send_the_phone_recorded_differently_warns_with_the_reason(running):
    store, window, sends, toasts = running
    one_to_one_text(store, "al@icloud.com")
    reply = select_group(window, "al@icloud.com")
    reply.text.setText("hey")
    reply.send_button.click()
    sent_id = window.sent.between("2000", "2100")[-1].id
    window._send_finished(sent_id, "unknown", "the iPhone recorded a different recipient than the one chosen")
    assert any("Not sure" in str(t) and "different recipient" in str(t) for t in toasts)
    assert window.sent.get(sent_id).status == "unknown"

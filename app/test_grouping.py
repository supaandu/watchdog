from dataclasses import replace

from group_chat import chat_key
from grouping import entry_time, group_held, line_text, summarize
from records import Notification
from sent import Sent
from store import Stored

BASE = Notification(connection=1, uid=1, app="com.apple.MobileSMS", title="Sam", subtitle="",
                    message="hi", posted_at="2026-12-23T14:01:00", received_at="2026-12-23T14:01:03",
                    silent=False, pre_existing=False)


def stored(id_, removed=None, **changes):
    if "received_at" in changes and "posted_at" not in changes:  # live texts: the phone got it as the PC did
        changes["posted_at"] = changes["received_at"]
    return Stored(id=id_, notification=replace(BASE, **changes), removed_at=removed)


ITEMS = [
    stored(1, title="Sam", message="first"),
    stored(2, title="Alex", received_at="2026-12-23T14:05:00"),
    stored(3, title="Sam", message="second", received_at="2026-12-23T14:09:00", removed="2026-12-23T14:10:00"),
    stored(4, app="com.apple.mobilephone", title="Mum", message="Missed Call"),
    stored(5, app="net.kortina.labs.Venmo", title="Venmo"),
    stored(6, app="com.google.photos", title="Photos"),
]


def test_people_are_grouped_by_sender_with_latest_sender_first():
    people, others = group_held(ITEMS)
    assert [group.sender for group in people] == ["Sam", "Alex", "Mum"]
    assert [item.id for item in people[0].items] == [1, 3]  # oldest first inside a group
    assert [item.id for item in others] == [5, 6]


def test_summary_counts_people_and_other_apps():
    summary = summarize(ITEMS)
    assert (summary.people_items, summary.people, summary.other_items, summary.unread_people_items) == (4, 3, 2, 3)


def sent_item(id_, name, at, text="ok", status="sent"):
    return Sent(id=id_, name=name, number="1", text=text, sent_at=at, status=status)


def test_sent_messages_join_their_sender_group():
    people, _ = group_held(ITEMS, [sent_item(1, "Sam", "2026-12-23T14:20:00")])
    assert people[0].sender == "Sam"  # replying makes Sam the most recent
    assert [s.id for s in people[0].sent] == [1]


def test_sent_to_someone_new_makes_their_own_group():
    people, _ = group_held(ITEMS, [sent_item(1, "Jo", "2026-12-23T14:00:00")])
    assert people[-1].sender == "Jo" and people[-1].items == () and len(people[-1].sent) == 1


def test_entries_merge_received_and_sent_by_time():
    people, _ = group_held(ITEMS, [sent_item(7, "Sam", "2026-12-23T14:05:00")])
    kinds = [("sent" if isinstance(e, Sent) else "got", e.id) for e in people[0].entries()]
    assert kinds == [("got", 1), ("sent", 7), ("got", 3)]


def test_replyable_only_for_texting_apps():
    people, _ = group_held(ITEMS + [stored(8, app="net.whatsapp.WhatsApp", title="Wa")])
    by_name = {g.sender: g for g in people}
    assert by_name["Sam"].replyable and by_name["Mum"].replyable
    assert not by_name["Wa"].replyable


def test_group_chat_messages_get_their_own_group_replied_to_through_the_shortcut():
    items = ITEMS + [stored(9, title="Sam", subtitle="Dinner crew", message="who's in",
                            received_at="2026-12-23T14:30:00")]
    people, _ = group_held(items)
    assert people[0].label == "Dinner crew (group)" and people[0].replyable
    sam = next(g for g in people if g.label == "Sam")
    assert sam.replyable and [i.id for i in sam.items] == [1, 3]


def test_replyable_follows_latest_received_app():
    items = [stored(1, title="Jo", received_at="2026-12-23T14:00:00"),
             stored(2, app="net.whatsapp.WhatsApp", title="Jo", received_at="2026-12-23T14:05:00")]
    people, _ = group_held(items)
    assert not people[0].replyable


def test_inline_replies_join_the_senders_thread():
    items = ITEMS + [stored(10, title="Sam replied to you", message="yes",
                            received_at="2026-12-23T14:40:00")]
    people, _ = group_held(items, [sent_item(1, "Sam", "2026-12-23T14:20:00")])
    assert people[0].sender == "Sam" and [i.id for i in people[0].items] == [1, 3, 10]
    assert summarize(items).people == 3


def test_reply_wording_is_only_stripped_for_messages():
    items = [stored(1, app="net.whatsapp.WhatsApp", title="Jo replied to you")]
    assert group_held(items)[0][0].sender == "Jo replied to you"


def test_phone_inbox_messages_join_their_person_by_name():
    from inbox_store import InboxMessage
    extra = [InboxMessage("H1", "+15551234567", "chat open", "2026-12-23T14:30:00", True)]
    people, _ = group_held(ITEMS, [], {"+15551234567": "Sam"}, extra)
    sam = people[0]
    assert sam.sender == "Sam" and [e.handle for e in sam.inbox] == ["H1"]
    assert isinstance(sam.entries()[-1], InboxMessage)


def test_phone_inbox_message_from_unknown_number_gets_its_own_thread():
    from inbox_store import InboxMessage
    extra = [InboxMessage("H1", "+15550009999", "who dis", "2026-12-23T14:30:00", False)]
    people, _ = group_held([], [], {}, extra)
    assert people[0].sender == "+15550009999" and people[0].replyable


def crew(id_, who, minute, text="m", chat="Dinner crew"):
    return stored(id_, title=who, subtitle=chat, message=text, received_at=f"2026-12-23T15:{minute:02d}:00")


def test_everyone_in_a_group_shares_one_thread_in_order():
    people, _ = group_held([crew(10, "Sam", 1), crew(11, "Alex", 2), crew(12, "Sam replied to you", 3)])
    (thread,) = people
    assert thread.label == "Dinner crew (group)" and thread.chat == "Dinner crew"
    assert [i.id for i in thread.items] == [10, 11, 12]
    assert [line_text(i, thread) for i in thread.items] == ["Sam: m", "Alex: m", "Sam: m"]


def test_same_person_in_a_group_and_one_to_one_stays_apart():
    people, _ = group_held([stored(1, title="Sam", message="solo"), crew(10, "Sam", 1)])
    labels = {g.label: g for g in people}
    assert set(labels) == {"Sam", "Dinner crew (group)"}
    assert line_text(labels["Sam"].items[0], labels["Sam"]) == "solo"  # no name prefix one-to-one
    assert labels["Sam"].replyable and labels["Dinner crew (group)"].replyable


def test_two_groups_stay_apart_and_newest_first():
    people, _ = group_held([crew(10, "Sam", 1, chat="A"), crew(11, "Sam", 5, chat="B")])
    assert [g.label for g in people] == ["B (group)", "A (group)"]


def test_a_person_named_like_a_group_does_not_merge_with_it():
    people, _ = group_held([stored(1, title="Dinner crew"), crew(10, "Sam", 1)])
    assert sorted(g.label for g in people) == ["Dinner crew", "Dinner crew (group)"]


def test_group_counts_people_by_who_spoke():
    summary = summarize([crew(10, "Sam", 1), crew(11, "Alex", 2), stored(1, title="Sam")])
    assert summary.people == 2


from hypothesis import given, settings  # noqa: E402
from hypothesis import strategies as st  # noqa: E402
from prop_budget import examples

messages = st.lists(st.tuples(st.sampled_from(["Sam", "Alex", "Jo replied to you", "Dinner crew"]),
                              st.sampled_from(["", "", "Dinner crew", "Gym", "To you, Jo & Kim", "To you & Sam"]),
                              st.sampled_from(["com.apple.MobileSMS", "com.apple.MobileSMS", "com.apple.mobilephone",
                                               "net.whatsapp.WhatsApp", "com.google.photos"]),
                              st.integers(0, 59)), max_size=25)


@given(messages)
@settings(max_examples=examples(1500), deadline=None)  # timing varies under load; correctness is what is checked
def test_every_person_message_lands_in_exactly_one_right_thread(raw):
    items = [stored(i, title=t, subtitle=c, app=a, received_at=f"2026-12-23T16:{m:02d}:00")
             for i, (t, c, a, m) in enumerate(raw)]
    people, others = group_held(items)
    placed = [i.id for g in people for i in g.items] + [i.id for i in others]
    assert sorted(placed) == sorted(i.id for i in items)  # each exactly once
    labels = [g.label for g in people]
    assert len(labels) == len(set(labels))  # labels pick a thread unambiguously
    for g in people:
        texts_chat = {chat_key(i) for i in g.items if i.notification.app == "com.apple.MobileSMS"}
        if g.chat:
            assert texts_chat == {g.chat} and g.replyable
            assert all(i.notification.app == "com.apple.MobileSMS" for i in g.items)
        else:
            assert texts_chat <= {""}
            assert all(isinstance(line_text(i, g), str) for i in g.items)  # every line renders
            assert len({i.notification.title.replace(" replied to you", "") if i.notification.app == "com.apple.MobileSMS"
                        else i.notification.title for i in g.items}) == 1
    times = [g.last_activity for g in people]
    assert times == sorted(times, reverse=True)


def test_a_text_sent_to_a_typed_number_joins_that_contacts_thread():
    """Older sends stored the number as the name; the contact book maps them back."""
    typed = Sent(id=9, name="+15550001111", number="+15550001111", text="ok", sent_at="2026-12-23T14:20:00",
                 status="sent")
    people, _ = group_held(ITEMS, [typed], {"+15550001111": "Sam"})
    assert people[0].sender == "Sam" and [s.id for s in people[0].sent] == [9]
    assert "+15550001111" not in [g.sender for g in people]


def test_a_typed_number_nobody_has_keeps_its_own_thread():
    typed = Sent(id=9, name="+15550001111", number="+15550001111", text="ok", sent_at="2026-12-23T14:20:00",
                 status="sent")
    people, _ = group_held(ITEMS, [typed], {})
    assert people[0].sender == "+15550001111"


def test_an_unnamed_group_is_one_thread_whoever_speaks():
    items = [stored(1, title="Riley", subtitle="To you, Jo & Kim", received_at="2026-12-23T14:30:00"),
             stored(2, title="Jo", subtitle="To you, Kim & Riley", received_at="2026-12-23T14:31:00")]
    people, _ = group_held(items)
    assert [g.label for g in people] == ["Jo, Kim & Riley (group)"] and len(people[0].items) == 2


def test_a_reply_to_a_group_joins_that_groups_thread():
    items = ITEMS + [stored(9, title="Sam", subtitle="Dinner crew", received_at="2026-12-23T14:30:00")]
    reply = Sent(id=4, name="group:Dinner crew", number="+15550001111", text="in", sent_at="2026-12-23T14:35:00",
                 status="sent")
    people, _ = group_held(items, [reply])
    assert people[0].label == "Dinner crew (group)" and [s.id for s in people[0].sent] == [4]
    assert "group:Dinner crew" not in [g.sender for g in people]


def test_a_reply_that_reached_a_separate_thread_is_shown_there():
    items = [stored(9, title="Sam", subtitle="Dinner crew", received_at="2026-12-23T14:30:00"),
             stored(10, title="Jo", subtitle="To you & Sam", received_at="2026-12-23T14:40:00")]
    reply = Sent(id=4, name="group:Dinner crew", number="+15550001111", text="in", sent_at="2026-12-23T14:35:00",
                 status="sent")
    people, _ = group_held(items, [reply], strays={4: chat_key(items[1])})
    by_label = {g.label: g for g in people}
    assert [s.id for s in by_label["Jo & Sam (group)"].sent] == [4]
    assert by_label["Dinner crew (group)"].sent == ()


def test_old_trigger_texts_to_yourself_are_never_shown():
    items = ITEMS + [stored(9, title="Taylor", message="#grp +15551110000,+15552220000 on my way",
                            received_at="2026-12-23T14:30:00")]
    people, _ = group_held(items)
    assert all(i.id != 9 for g in people for i in g.items)



def test_texts_to_an_email_join_the_thread_iOS_named_after_it_in_any_case():
    from grouping import address_names
    items = [stored(1, title="Adrian.Sorel@Mail.com")]
    names = address_names({"adrian.sorel@mail.com"}, items, {}, None)
    assert names == {"adrian.sorel@mail.com": "Adrian.Sorel@Mail.com"}
    people, _ = group_held(items, [Sent(1, "adrian.sorel@mail.com", "adrian.sorel@mail.com", "ok", "2026-12-23T15:00:00", "sent")], names)
    assert [(g.sender, len(g.items), len(g.sent)) for g in people] == [("Adrian.Sorel@Mail.com", 1, 1)]


def test_an_email_joins_a_contacts_thread_only_when_one_of_their_texts_came_from_it():
    from grouping import address_names
    items = [stored(1, title="Adrian")]
    assert address_names({"ari@mail.com"}, items, {1: "ari@mail.com"}, None) == {"ari@mail.com": "Adrian"}
    assert address_names({"ari@mail.com"}, items, {}, None) == {}  # no exact link: its own thread
    two = [stored(1, title="Adrian"), stored(2, title="Sam")]
    assert address_names({"ari@mail.com"}, two, {1: "ari@mail.com", 2: "ari@mail.com"}, None) == {}  # conflicting


def test_numbers_still_take_their_contact_name():
    from contacts import ContactBook
    from grouping import address_names
    from pbap import Contact
    book = ContactBook([Contact("Alex", ("5552223333",))])
    assert address_names({"+15552223333", "+15559999999"}, [], {}, book) == {"+15552223333": "Alex"}


def test_texts_caught_up_after_an_outage_keep_the_phones_order_and_times():
    # The PC got all three at once after reconnecting; iOS replayed them newest first.
    items = [stored(1, message="third", posted_at="2026-12-30T17:21:07", received_at="2026-12-30T17:22:55"),
             stored(2, message="second", posted_at="2026-12-30T17:21:04", received_at="2026-12-30T17:22:55"),
             stored(3, message="first", posted_at="2026-12-30T17:21:00", received_at="2026-12-30T17:22:55")]
    people, _ = group_held(items)
    entries = people[0].entries()
    assert [e.notification.message for e in entries] == ["first", "second", "third"]
    assert [entry_time(e) for e in entries] == ["2026-12-30T17:21:00", "2026-12-30T17:21:04", "2026-12-30T17:21:07"]


def test_an_unreadable_phone_time_falls_back_to_when_the_pc_got_it():
    assert entry_time(stored(1, posted_at="", received_at="2026-12-30T17:22:55")) == "2026-12-30T17:22:55"
    assert entry_time(stored(1, posted_at="garbage", received_at="2026-12-30T17:22:55")) == "2026-12-30T17:22:55"


def test_other_apps_follow_the_phones_order_too():
    items = [stored(1, app="com.example.news", posted_at="2026-12-30T17:21:07", received_at="2026-12-30T17:22:55"),
             stored(2, app="com.example.news", posted_at="2026-12-30T17:21:00", received_at="2026-12-30T17:22:55")]
    _, others = group_held(items)
    assert [o.id for o in others] == [2, 1]


def test_a_reply_from_the_pc_stays_after_the_text_when_the_phones_clock_is_ahead():
    question = stored(1, message="question?", posted_at="2026-12-30T14:00:10", received_at="2026-12-30T14:00:00")
    reply = Sent(1, "Sam", "+15551234567", "answer", "2026-12-30T14:00:05", "sent")
    people, _ = group_held([question], [reply])
    assert [getattr(e, "text", None) or e.notification.message for e in people[0].entries()] == ["question?", "answer"]
    assert entry_time(question) == "2026-12-30T14:00:00"

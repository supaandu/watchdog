"""Randomized checks of inbox_only: every hidden text has exact evidence; compared with the old 1-second rule, frozen here."""
import random
from dataclasses import replace
from datetime import datetime, timedelta

from hypothesis import given, settings, strategies as st
from prop_budget import examples

from address import same_address
from group_chat import is_trigger
from inbox_store import InboxMessage, inbox_only
from ios_text import TEXTS_APP, same_words
from records import Notification
from store import Stored

SUITE_EXAMPLES = 300  # raise to 10,000 by hand after changing inbox_only (done for v0.12)
BASE = datetime(2026, 12, 28, 20, 0, 0)
NUMBERS = ["+14155550100", "+14155550101", "morgan@icloud.com"]
CONTACT = {"+14155550100": "Morgan Hale", "+14155550101": "Sam Lee"}
TITLES = ["Morgan Hale", "Sam Lee", "+1 (415) 555-0100", "morgan hale replied to you", "Other"]
WORDS = ["ok", "ok ", "I’m so tired", "Attachment: 1 Image", "", " ", "lol", "#grpab12cd +14155550100 hi"]  # last: a trigger
NOTE = Notification(connection=1, uid=1, app=TEXTS_APP, title="", subtitle="Weekend Crew", message="",
                    posted_at="", received_at="", silent=False, pre_existing=False)


def old_inbox_only(rows, notifications, saved=None):
    texts = [n for n in notifications if n.notification.app == TEXTS_APP]
    saved = saved or {}

    def near(a, b):
        try:
            return abs(datetime.fromisoformat(a[:19]) - datetime.fromisoformat(b[:19])) <= timedelta(seconds=1)
        except ValueError:
            return False

    def made(row):
        return any(near(row.received, n.notification.posted_at)
                   and (n.id not in saved or same_address(saved[n.id], row.number)) for n in texts)
    return [row for row in rows if not made(row) and not is_trigger(row.text)]


ODD_TIMES = ["garbage", "", "2026-12-28T20:00:03-05:00", "2026-12-28T20:00:04.900000"]


def at(seconds):
    if seconds < 0:  # unreadable, empty, zone-suffixed and fractional times, as the stores may hold
        return ODD_TIMES[-seconds - 1]
    return (BASE + timedelta(seconds=seconds)).isoformat()


def sender_ok(title, number):
    from contacts import name_key
    name = CONTACT.get(number)
    return same_address(title, number) or (name is not None and name_key(name) == name_key(title))


rows_st = st.lists(st.tuples(st.integers(-4, 12), st.sampled_from(NUMBERS), st.sampled_from(WORDS)), max_size=8)
notes_st = st.lists(st.tuples(st.integers(-4, 12), st.sampled_from(TITLES), st.sampled_from(WORDS),
                              st.sampled_from([TEXTS_APP, "com.apple.mobilephone"])), max_size=8)


def build(raw_rows, raw_notes):
    rows = [InboxMessage(f"h{i}", number, text, at(t), False) for i, (t, number, text) in enumerate(raw_rows)]
    notes = [Stored(i + 1, replace(NOTE, title=title, message=text, posted_at=at(t), app=app), None)
             for i, (t, title, text, app) in enumerate(raw_notes)]
    return rows, notes


def gap(a, b):
    """Seconds between two stored times, or None if either is unreadable."""
    try:
        return abs((datetime.fromisoformat(a[:19]) - datetime.fromisoformat(b[:19])).total_seconds())
    except ValueError:
        return None


def within(a, b, seconds):
    g = gap(a, b)
    return g is not None and g <= seconds


def usable(n, row, saved):
    return n.notification.app == TEXTS_APP and (n.id not in saved or same_address(saved[n.id], row.number))


def own_copy_elsewhere(n, row, rows):
    """The notification's own copy is within 15 s and came from a different number than this row."""
    return any(o.handle != row.handle and same_words(n.notification.message, o.text)
               and not same_address(o.number, row.number)
               and within(o.received, n.notification.posted_at, 15) for o in rows)


def alone(n, row, rows):
    return not any(o.handle != row.handle and same_address(o.number, row.number)
                   and same_words(n.notification.message, o.text)
                   and within(o.received, n.notification.posted_at, 15) for o in rows)


@settings(max_examples=examples(SUITE_EXAMPLES), deadline=None)
@given(rows_st, notes_st, st.dictionaries(st.integers(1, 8), st.sampled_from(NUMBERS), max_size=3))
def test_every_hidden_text_has_exact_evidence(raw_rows, raw_notes, saved):
    rows, notes = build(raw_rows, raw_notes)
    new = inbox_only(rows, notes, saved, CONTACT.get)
    for row in rows:
        if row in new or is_trigger(row.text):
            continue
        one_second = any(usable(n, row, saved) and within(n.notification.posted_at, row.received, 1)
                         and (n.id in saved or not own_copy_elsewhere(n, row, rows))
                         for n in notes)
        by_words = any(usable(n, row, saved) and same_words(n.notification.message, row.text)
                       and sender_ok(n.notification.title, row.number)
                       and within(n.notification.posted_at, row.received, 5) and alone(n, row, rows)
                       for n in notes)
        assert one_second or by_words


@settings(max_examples=examples(SUITE_EXAMPLES), deadline=None)
@given(rows_st, notes_st, st.dictionaries(st.integers(1, 8), st.sampled_from(NUMBERS), max_size=3))
def test_anything_shown_that_the_old_rule_hid_differs_from_every_nearby_notification(raw_rows, raw_notes, saved):
    rows, notes = build(raw_rows, raw_notes)
    old = old_inbox_only(rows, notes, saved)
    for row in inbox_only(rows, notes, saved, CONTACT.get):
        if row in old:
            continue
        for n in notes:
            if usable(n, row, saved) and within(n.notification.posted_at, row.received, 1):
                assert n.id not in saved and own_copy_elsewhere(n, row, rows)


@settings(max_examples=examples(SUITE_EXAMPLES), deadline=None)
@given(rows_st, notes_st, st.randoms(use_true_random=False))
def test_input_order_never_changes_what_shows(raw_rows, raw_notes, rnd: random.Random):
    rows, notes = build(raw_rows, raw_notes)
    expected = {r.handle for r in inbox_only(rows, notes, {}, CONTACT.get)}
    rnd.shuffle(rows)
    rnd.shuffle(notes)
    assert {r.handle for r in inbox_only(rows, notes, {}, CONTACT.get)} == expected


@settings(max_examples=examples(SUITE_EXAMPLES), deadline=None)
@given(rows_st, notes_st)
def test_hides_by_wording_never_outnumber_same_words_notifications(raw_rows, raw_notes):
    rows, notes = build(raw_rows, raw_notes)
    old = old_inbox_only(rows, notes, {})
    removed = [r for r in old if r not in inbox_only(rows, notes, {}, CONTACT.get)]
    by_words: dict[str, int] = {}
    for r in removed:
        by_words[" ".join(r.text.split())] = by_words.get(" ".join(r.text.split()), 0) + 1
    for text, count in by_words.items():
        assert count <= sum(1 for n in notes if n.notification.app == TEXTS_APP and same_words(n.notification.message, text))

from datetime import datetime, timedelta

from hypothesis import given, settings
from hypothesis import strategies as st
from prop_budget import examples

from inbox_schedule import (AFTER_CONNECT, AFTER_TEXT, BACKOFF, MIN_SPACING, RETRIES, SAFETY_EVERY,
                            InboxSchedule)

T0 = datetime(2026, 12, 24, 1, 0, 0)


def s(seconds: float) -> datetime:
    return T0 + timedelta(seconds=seconds)


def test_nothing_happens_until_connected():
    plan = InboxSchedule()
    assert not plan.due(s(0)) and not plan.due(s(10_000))


def test_read_shortly_after_connecting_then_only_every_15_minutes():
    plan = InboxSchedule()
    plan.connected(s(0))
    assert not plan.due(s(AFTER_CONNECT.total_seconds() - 1)) and plan.due(s(AFTER_CONNECT.total_seconds()))
    plan.succeeded(s(10), unpaired=False)
    assert not plan.due(s(10 + SAFETY_EVERY.total_seconds() - 1))
    assert plan.due(s(10 + SAFETY_EVERY.total_seconds()))


def test_a_new_text_triggers_a_read_five_seconds_later():
    plan = InboxSchedule()
    plan.connected(s(0)); plan.succeeded(s(10), unpaired=False)
    plan.new_text(s(100))
    assert not plan.due(s(104)) and plan.due(s(105))


def test_a_burst_of_texts_makes_one_read():
    plan = InboxSchedule()
    plan.connected(s(0)); plan.succeeded(s(10), unpaired=False)
    for t in range(100, 120, 2):
        plan.new_text(s(t))
    assert plan.due(s(105))
    plan.succeeded(s(106), unpaired=False)
    assert not plan.due(s(125))  # texts 108-118 came after that read began: one more read, spaced
    assert plan.due(s(106 + MIN_SPACING.total_seconds()))


def test_texts_after_a_read_started_get_their_own_read_spaced_out():
    plan = InboxSchedule()
    plan.connected(s(0)); plan.succeeded(s(10), unpaired=False)
    plan.new_text(s(100)); plan.succeeded(s(105), unpaired=False)
    plan.new_text(s(110))
    assert not plan.due(s(130)) and plan.due(s(105 + MIN_SPACING.total_seconds()))


def test_unpaired_text_is_retried_a_few_times_then_left_to_the_safety_read():
    plan = InboxSchedule()
    plan.connected(s(0)); plan.succeeded(s(10), unpaired=False)
    plan.new_text(s(100))
    t = 105.0
    for _ in range(RETRIES):
        assert plan.due(s(t))
        plan.succeeded(s(t), unpaired=True)
        t += MIN_SPACING.total_seconds()
    plan.succeeded(s(t), unpaired=True) if plan.due(s(t)) else None
    assert not plan.due(s(t + 60))


def test_failures_back_off_and_recover():
    plan = InboxSchedule()
    plan.connected(s(0))
    t = AFTER_CONNECT.total_seconds()
    for wait in BACKOFF:
        assert plan.due(s(t))
        plan.failed(s(t))
        assert not plan.due(s(t + wait.total_seconds() - 1))
        t += wait.total_seconds()
    assert plan.due(s(t)); plan.failed(s(t))
    assert not plan.due(s(t + BACKOFF[-1].total_seconds() - 1))  # capped at the last step
    plan.new_text(s(t + 10))
    assert not plan.due(s(t + 20))  # a text does not override the backoff
    plan.succeeded(s(t + BACKOFF[-1].total_seconds()), unpaired=False)
    plan.new_text(s(t + BACKOFF[-1].total_seconds() + 100))
    assert plan.due(s(t + BACKOFF[-1].total_seconds() + 105))


def test_disconnect_stops_reads_and_reconnect_resets_backoff():
    plan = InboxSchedule()
    plan.connected(s(0)); plan.failed(s(10)); plan.failed(s(200))
    plan.disconnected()
    assert not plan.due(s(100_000))
    plan.connected(s(100_000))
    assert plan.due(s(100_000 + AFTER_CONNECT.total_seconds()))


events = st.lists(st.tuples(st.integers(0, 7200), st.sampled_from(["text", "connect", "disconnect"])), max_size=60)


@given(events, st.lists(st.sampled_from(["ok", "ok", "ok", "unpaired", "fail"]), min_size=1, max_size=30))
@settings(max_examples=examples(800), deadline=None)
def test_reads_are_spaced_and_rare_whatever_happens(raw_events, outcomes):
    plan, reads, results = InboxSchedule(), [], iter(outcomes * 100)
    by_second = {}
    for t, kind in raw_events:
        by_second.setdefault(t, []).append(kind)
    connected, failures = False, 0
    for second in range(0, 7200):
        for kind in by_second.get(second, []):
            if kind == "connect":
                plan.connected(s(second)); connected = True
            elif kind == "disconnect":
                plan.disconnected(); connected = False
            else:
                plan.new_text(s(second))
        if plan.due(s(second)):
            assert connected
            reads.append(second)
            outcome = next(results)
            if outcome == "fail":
                plan.failed(s(second))
                failures += 1
            else:
                plan.succeeded(s(second), unpaired=outcome == "unpaired")
    gaps = [b - a for a, b in zip(reads, reads[1:])]
    assert all(g >= MIN_SPACING.total_seconds() for g in gaps)
    texts = sum(1 for _t, k in raw_events if k == "text")
    connects = sum(1 for _t, k in raw_events if k == "connect")
    # bounded by triggers (each with a few retries), the 15-minute safety reads, and one retry per failure
    assert len(reads) <= (texts + connects) * (1 + RETRIES) + 7200 // SAFETY_EVERY.total_seconds() + failures + 1
    # and a phone that keeps failing is asked at most ~once per backoff step, never every minute
    assert len(reads) <= 7200 // MIN_SPACING.total_seconds()


@given(st.integers(0, 3000))
@settings(max_examples=examples(300), deadline=None)
def test_a_text_is_read_soon_when_the_phone_answers(text_at):
    plan = InboxSchedule()
    plan.connected(s(0))
    for second in range(0, 4000):
        if second == text_at:
            plan.new_text(s(second))
        if plan.due(s(second)):
            plan.succeeded(s(second), unpaired=False)
            if second >= text_at:
                assert second - text_at <= (AFTER_TEXT + MIN_SPACING).total_seconds()
                return
    raise AssertionError("never read after the text")


def test_a_phone_that_never_answers_is_asked_about_ten_times_in_two_hours_not_120():
    plan, attempts = InboxSchedule(), 0
    plan.connected(s(0))
    for second in range(0, 7200):
        if second % 60 == 0:
            plan.new_text(s(second))  # texts keep arriving the whole time
        if plan.due(s(second)):
            attempts += 1
            plan.failed(s(second))
    assert attempts <= 10


def test_a_flapping_link_does_not_cancel_the_backoff():
    plan, attempts = InboxSchedule(), 0
    for second in range(0, 3600):
        if second % 40 == 0:  # notifications reconnect every 40 s
            plan.disconnected()
            plan.connected(s(second))
        if plan.due(s(second)):
            attempts += 1
            plan.failed(s(second))
    assert attempts <= 6


def test_a_long_outage_resets_the_backoff():
    plan = InboxSchedule()
    plan.connected(s(0))
    for t in (10, 200, 600):
        plan.failed(s(t))
    plan.disconnected(s(700))
    plan.connected(s(700 + 3600))
    assert plan.due(s(700 + 3600 + AFTER_CONNECT.total_seconds()))


def test_clock_moved_back_does_not_stall_reads():
    plan = InboxSchedule()
    plan.connected(s(3600))
    plan.succeeded(s(3610), unpaired=False)
    plan.failed(s(3700))
    plan.new_text(s(0))  # clock went back an hour
    assert plan.due(s(5))

from datetime import datetime, timedelta

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from prop_budget import examples

from coverage_store import HEARTBEAT, CoverageStore, CoverageTracker, Gap, gaps_between
from store import Store

T0 = datetime(2026, 12, 23, 22, 0, 0)


def at(minutes: float) -> datetime:
    return T0 + timedelta(minutes=minutes)


@pytest.fixture
def cover():
    with Store(":memory:") as store:
        yield CoverageStore(store.db)


def run_ticks(cover, ticks):
    """ticks: (minute, subscribed). Like the listener, ticks every 5 s in between, keeping the state."""
    tracker = CoverageTracker(cover)
    for (minute, subscribed), nxt in zip(ticks, [*ticks[1:], None]):
        moment = at(minute)
        end = at(nxt[0]) if nxt else moment + timedelta(seconds=1)
        while moment < end:
            tracker.tick(subscribed, moment)
            moment += timedelta(seconds=5)
    return tracker


def test_one_receiving_stretch_is_one_period(cover):
    run_ticks(cover, [(m / 10, True) for m in range(0, 100)])  # every 6 s for 10 min
    (start, end), = cover.periods(at(-5), at(20))
    assert start == at(0) and timedelta(0) <= at(9.9) - end <= HEARTBEAT  # saved every 30 s


def test_drop_and_return_makes_two_periods_and_one_gap(cover):
    run_ticks(cover, [(0, True), (1, True), (2, False), (5, False), (6, True), (7, True)])
    assert cover.periods(at(-5), at(20)) == [(at(0), at(2)), (at(6), at(7))]
    assert cover.gaps(at(-5), at(7), now=at(7)) == [Gap(at(2), at(6))]


def test_listener_crash_loses_at_most_the_heartbeat(cover):
    run_ticks(cover, [(m / 10, True) for m in range(0, 26)])  # last tick at 2.5 min, then killed
    (start, end), = cover.periods(at(-5), at(20))
    assert at(2.5) - end <= timedelta(seconds=30)


def test_restart_starts_a_new_period(cover):
    run_ticks(cover, [(0, True), (3, True)])
    run_ticks(cover, [(10, True), (12, True)])  # a new listener process
    assert cover.gaps(at(-5), at(12), now=at(12)) == [Gap(at(3), at(10))]


def test_short_blips_are_not_gaps(cover):
    run_ticks(cover, [(0, True), (5, True), (5.5, False), (6, True), (8, True)])
    assert cover.gaps(at(-5), at(8), now=at(8)) == []


def test_not_receiving_right_now_is_an_open_gap(cover):
    run_ticks(cover, [(0, True), (3, True), (4, False)])
    assert cover.gaps(at(-5), at(30), now=at(30)) == [Gap(at(4), None)]


def test_nothing_recorded_means_no_claims(cover):
    assert cover.gaps(at(0), at(60), now=at(60)) == []


def test_purge_drops_old_periods(cover):
    run_ticks(cover, [(0, True), (1, True), (5, False), (60 * 24 * 40, True)])
    assert cover.purge(before=at(60 * 24 * 30)) == 1


# --- the pure gap rule, randomized ---------------------------------------------------
periods_strategy = st.lists(st.tuples(st.integers(0, 600), st.integers(0, 60)), max_size=8).map(
    lambda raw: sorted((at(s), at(s + d)) for s, d in raw))


@given(periods_strategy, st.integers(0, 700))
@settings(max_examples=examples(1500), deadline=None)  # timing varies under load; correctness is what is checked
def test_gaps_are_exactly_the_uncovered_stretches(periods, now_minute):
    now = at(now_minute)
    if periods and periods[-1][1] > now:
        return
    gaps = gaps_between(periods, now, min_gap=timedelta(minutes=2))
    covered = [(s, e) for s, e in periods]
    for gap in gaps:
        end = gap.end or now
        assert end - gap.start >= timedelta(minutes=2)
        for s, e in covered:  # no recorded receiving inside a gap
            assert not (s < end and e > gap.start)
    # every uncovered stretch of 2+ minutes after the first period is reported
    if not periods:
        assert gaps == []
        return
    probe = periods[0][0]
    while probe < now:
        inside = any(s <= probe <= e for s, e in covered)
        in_gap = any(g.start <= probe <= (g.end or now) for g in gaps)
        if not inside:
            stretch_start = max([e for s, e in covered if e <= probe], default=probe)
            stretch_end = min([s for s, e in covered if s >= probe], default=now)
            if stretch_end - stretch_start >= timedelta(minutes=2):
                assert in_gap
        probe += timedelta(seconds=37)
    starts = [g.start for g in gaps]
    assert starts == sorted(starts) and len(set(starts)) == len(starts)


async def test_listener_watcher_records_flowing_periods(monkeypatch):
    import service
    from status import StatusStore
    clock = {"now": at(0)}

    class FakeDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock["now"]
    monkeypatch.setattr(service, "datetime", FakeDatetime)
    monkeypatch.setattr(service.alerts, "show", lambda change: None)
    with Store(":memory:") as store:
        health = service.LinkHealth()
        cover = CoverageStore(store.db)
        check = service.link_watcher(health, StatusStore(store.db), CoverageTracker(cover))
        for minute, flowing in [(0, True), (1, True), (2, True), (3, False), (8, False), (9, True), (10, True)]:
            clock["now"], health.subscribed = at(minute), flowing
            await check()
        assert cover.gaps(at(-1), at(10), now=at(10)) == [Gap(at(3), at(9))]


def test_pc_sleep_while_receiving_is_a_gap(cover):
    tracker = CoverageTracker(cover)
    for m in range(0, 11):
        tracker.tick(True, at(m))
    for m in range(8 * 60, 8 * 60 + 3):  # asleep 8 hours; the link still looks up on wake
        tracker.tick(True, at(m))
    (gap,) = cover.gaps(at(-1), at(8 * 60 + 2), now=at(8 * 60 + 2))
    assert gap.start <= at(10) and at(10) - gap.start <= HEARTBEAT and gap.end == at(8 * 60)


def test_pc_sleep_then_link_found_down_on_wake_is_a_gap(cover):
    tracker = CoverageTracker(cover)
    for m in range(0, 11):
        tracker.tick(True, at(m))
    tracker.tick(False, at(8 * 60))
    for m in range(8 * 60 + 1, 8 * 60 + 4):
        tracker.tick(True, at(m))
    (gap,) = cover.gaps(at(-1), at(8 * 60 + 3), now=at(8 * 60 + 3))
    assert at(10) - gap.start <= HEARTBEAT and gap.end == at(8 * 60 + 1)


def test_clock_moved_back_starts_a_new_period_without_breaking(cover):
    tracker = CoverageTracker(cover)
    for m in range(60, 66):
        tracker.tick(True, at(m))
    for m in range(0, 6):  # clock moved back an hour
        tracker.tick(True, at(m))
    assert len(cover.periods(at(-10), at(100))) == 2


@given(st.lists(st.tuples(st.integers(1, 40), st.booleans(), st.sampled_from([5, 5, 5, 300, 3600])), min_size=1, max_size=25))
@settings(max_examples=examples(500), deadline=None)
def test_no_pause_or_down_time_is_ever_recorded_as_receiving(steps):
    """steps: (ticks, receiving, pause after them in seconds)."""
    with Store(":memory:") as store:
        cover, moment = CoverageStore(store.db), T0
        tracker, unseen = CoverageTracker(cover), []
        for count, receiving, pause in steps:
            for _ in range(count):
                tracker.tick(receiving, moment)
                last, moment = moment, moment + timedelta(seconds=5)
                if not receiving:
                    unseen.append((last, last))
            if pause > 60:
                unseen.append((last + timedelta(seconds=1), last + timedelta(seconds=pause - 1)))
            moment = last + timedelta(seconds=pause)
        for start, end in cover.periods(T0 - timedelta(days=1), moment + timedelta(days=1)):
            for a, b in unseen:
                assert not (start < a and b < end), "down or asleep time inside a receiving period"

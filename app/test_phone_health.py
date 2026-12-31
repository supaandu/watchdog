"""The iPhone's messages connection getting stuck while notifications keep flowing."""
from datetime import datetime, timedelta

import pytest
from hypothesis import given
from hypothesis import strategies as st

from phone_health import CONFIRM_AFTER, STUCK_TEXT, PhoneHealthStore, is_refusal, stuck_text
from status import LinkView
from store import Store

T0 = datetime(2026, 12, 25, 18, 25, 0)
REFUSAL = "the iPhone does not offer messages right now (is it connected, ...)"
LINK_SINCE = (T0 - timedelta(hours=1)).isoformat(timespec="seconds")
UP = LinkView("flowing", LINK_SINCE)


def refuse(health, at, since=LINK_SINCE):
    health.refused(at, since)


@pytest.fixture
def health():
    with Store(":memory:") as store:
        yield PhoneHealthStore(store.db)


@pytest.mark.parametrize("error, expected", [
    (REFUSAL, True),
    ("the iPhone does not offer contacts right now (is it connected, ...)", True),
    ("[WinError -2147014788] no such service", True),
    ("[WinError 10108] socket error", True),
    ("sent 10108 bytes", False),
    ("timed out waiting for the phone", False),
    ("more than one paired phone offers messages", False),
    ("", False),
])
def test_is_refusal(error, expected):
    assert is_refusal(error) is expected


def test_fresh_store_is_healthy(health):
    assert health.read() is None
    assert stuck_text(health.read(), UP) is None


def test_one_refusal_is_not_stuck_yet(health):
    refuse(health, T0)
    assert stuck_text(health.read(), UP) is None, "one refusal can be a blip after a reconnect"


def test_second_refusal_a_minute_later_is_stuck(health):
    refuse(health, T0)
    refuse(health, T0 + CONFIRM_AFTER)
    assert stuck_text(health.read(), UP) == STUCK_TEXT
    assert "iPhone" in STUCK_TEXT and "Bluetooth off and on" in STUCK_TEXT


def test_quick_repeat_refusals_are_not_stuck(health):
    refuse(health, T0)
    refuse(health, T0 + CONFIRM_AFTER - timedelta(seconds=1))
    assert stuck_text(health.read(), UP) is None


def test_stuck_starts_at_the_first_refusal(health):
    refuse(health, T0)
    refuse(health, T0 + timedelta(minutes=5))
    refuse(health, T0 + timedelta(minutes=9))
    state = health.read()
    assert state.since == T0.isoformat(timespec="seconds")
    assert state.last == (T0 + timedelta(minutes=9)).isoformat(timespec="seconds")


def test_success_clears_it(health):
    refuse(health, T0)
    refuse(health, T0 + timedelta(minutes=2))
    health.answered()
    assert health.read() is None
    refuse(health, T0 + timedelta(minutes=3))
    assert stuck_text(health.read(), UP) is None, "a new break starts counting again"


@pytest.mark.parametrize("kind", ["down", "listener-off"])
def test_no_stuck_warning_when_the_phone_is_simply_away(health, kind):
    refuse(health, T0)
    refuse(health, T0 + timedelta(minutes=5))
    assert stuck_text(health.read(), LinkView(kind, LINK_SINCE)) is None, "out of range has its own message"


@given(st.lists(st.tuples(st.booleans(), st.integers(0, 600)), max_size=30))
def test_stuck_means_two_refusals_a_minute_apart_since_the_last_answer(events):
    with Store(":memory:") as store:
        health = PhoneHealthStore(store.db)
        now, refusals = T0, []
        for refused, gap in events:
            now += timedelta(seconds=gap)
            if refused:
                refuse(health, now)
                refusals.append(now)
            else:
                health.answered()
                refusals = []
        expected = len(refusals) >= 2 and refusals[-1] - refusals[0] >= CONFIRM_AFTER
        assert (stuck_text(health.read(), UP) is not None) is expected


def test_refusals_from_before_the_current_connection_do_not_count(health):
    refuse(health, T0)
    refuse(health, T0 + timedelta(minutes=5))
    reconnected = LinkView("flowing", (T0 + timedelta(minutes=6)).isoformat(timespec="seconds"))
    assert stuck_text(health.read(), reconnected) is None, "toggling Bluetooth hides the warning at once"


def test_a_new_connection_restarts_the_count(health):
    refuse(health, T0)
    later = (T0 + timedelta(hours=8)).isoformat(timespec="seconds")
    refuse(health, T0 + timedelta(hours=8, minutes=1), since=later)
    state = health.read()
    assert state.since == state.last, "a blip this morning plus one tonight is not a confirmed break"
    assert stuck_text(state, LinkView("flowing", later)) is None


def test_clock_moving_back_still_counts_the_gap(health):
    refuse(health, T0)
    refuse(health, T0 - timedelta(minutes=50))
    assert stuck_text(health.read(), UP) == STUCK_TEXT

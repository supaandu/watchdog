from datetime import datetime, timedelta

import pytest

from sessions import SessionStore, parse_until
from store import Store

NOW = datetime(2026, 12, 23, 14, 0, 0)


@pytest.fixture
def sessions():
    with Store(":memory:") as store:
        yield SessionStore(store.db)


def test_start_then_active_returns_the_session(sessions):
    started = sessions.start("studying", NOW + timedelta(minutes=50), NOW)
    active = sessions.active(NOW + timedelta(minutes=10))
    assert active == started
    assert (active.sentence, active.planned_end) == ("studying", "2026-12-23T14:50:00")


def test_session_past_its_end_time_ends_itself_at_that_time(sessions):
    started = sessions.start("studying", NOW + timedelta(minutes=25), NOW)
    assert sessions.active(NOW + timedelta(hours=3)) is None  # e.g. the PC slept through the end
    assert sessions.get(started.id).ended_at == "2026-12-23T14:25:00"


def test_ending_early_records_the_time(sessions):
    started = sessions.start("studying", NOW + timedelta(minutes=50), NOW)
    sessions.end(started.id, NOW + timedelta(minutes=5))
    assert sessions.active(NOW + timedelta(minutes=6)) is None
    assert sessions.get(started.id).ended_at == "2026-12-23T14:05:00"


def test_starting_a_new_session_ends_the_running_one(sessions):
    first = sessions.start("a", NOW + timedelta(minutes=50), NOW)
    second = sessions.start("b", NOW + timedelta(minutes=90), NOW + timedelta(minutes=10))
    assert sessions.get(first.id).ended_at == "2026-12-23T14:10:00"
    assert sessions.active(NOW + timedelta(minutes=11)) == second


def test_summary_is_pending_until_marked_shown(sessions):
    started = sessions.start("a", NOW + timedelta(minutes=25), NOW)
    assert sessions.pending_summary(NOW) is None  # still running
    sessions.active(NOW + timedelta(minutes=30))
    assert sessions.pending_summary(NOW + timedelta(minutes=30)).id == started.id
    sessions.mark_summary_shown(started.id)
    assert sessions.pending_summary(NOW + timedelta(minutes=30)) is None


def test_feedback_is_saved_and_can_be_changed(sessions):
    started = sessions.start("a", NOW + timedelta(minutes=25), NOW)
    sessions.set_feedback(started.id, notification_id=4, should_interrupt=True, now=NOW)
    sessions.set_feedback(started.id, notification_id=4, should_interrupt=False, now=NOW)
    sessions.set_feedback(started.id, notification_id=5, should_interrupt=True, now=NOW)
    assert sessions.feedback(started.id) == {4: False, 5: True}


@pytest.mark.parametrize("text, expected", [
    ("17:30", datetime(2026, 12, 23, 17, 30)),
    ("5pm", datetime(2026, 12, 23, 17, 0)),
    ("5:15 pm", datetime(2026, 12, 23, 17, 15)),
    ("9am", datetime(2026, 12, 24, 9, 0)),  # already past today, so tomorrow
    ("13:00", datetime(2026, 12, 24, 13, 0)),
    ("5", datetime(2026, 12, 23, 17, 0)),  # no am/pm: the next 5 o'clock, not tomorrow morning
    ("9:30", datetime(2026, 12, 23, 21, 30)),
    ("12", datetime(2026, 12, 24, 0, 0)),
])
def test_parse_until_accepts_common_times(text, expected):
    assert parse_until(text, NOW) == expected


@pytest.mark.parametrize("text", ["", "later", "25:00", "13pm"])
def test_parse_until_rejects_nonsense(text):
    with pytest.raises(ValueError):
        parse_until(text, NOW)

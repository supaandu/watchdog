from datetime import datetime, timedelta

from history_model import day_label, preview

NOW = datetime(2026, 12, 23, 22, 0, 0)


def test_day_labels():
    assert day_label("2026-12-23T08:00:00", NOW) == "Today"
    assert day_label("2026-12-22T23:59:00", NOW) == "Yesterday"
    assert day_label("2026-12-18T10:00:00", NOW) == "Fri Dec 18"


def test_preview_is_one_short_line():
    assert preview("hello\n  there   friend", 12) == "hello there…"
    assert preview("short", 20) == "short"


from hypothesis import given, settings  # noqa: E402
from hypothesis import strategies as st  # noqa: E402
from prop_budget import examples

from coverage_store import Gap  # noqa: E402
from history_model import gap_text, with_gaps  # noqa: E402

T = datetime(2026, 12, 23, 10, 0, 0)


def iso(minute: int) -> str:
    return (T + timedelta(minutes=minute)).isoformat()


def test_gaps_land_between_the_right_messages():
    rows = with_gaps(["a", "b", "c"], [iso(0), iso(10), iso(50)], [Gap(T + timedelta(minutes=20), T + timedelta(minutes=30))], T + timedelta(minutes=60))
    assert [r if isinstance(r, str) else "GAP" for r in rows] == ["a", "b", "GAP", "c"]


def test_gaps_before_the_conversation_starts_are_left_out_but_later_ones_kept():
    gaps = [Gap(T - timedelta(hours=5), T - timedelta(hours=4)), Gap(T + timedelta(minutes=70), None)]
    rows = with_gaps(["a"], [iso(0)], gaps, T + timedelta(minutes=90))
    assert rows[0] == "a" and isinstance(rows[1], Gap) and len(rows) == 2


def test_a_gap_overlapping_the_first_message_is_kept():
    rows = with_gaps(["a"], [iso(30)], [Gap(T, T + timedelta(minutes=40))], T + timedelta(minutes=60))
    assert isinstance(rows[0], Gap) and rows[1] == "a"


@given(st.lists(st.integers(0, 500), max_size=12), st.lists(st.tuples(st.integers(-100, 600), st.integers(2, 90)), max_size=6))
@settings(max_examples=examples(1500), deadline=None)  # timing varies under load; correctness is what is checked
def test_with_gaps_keeps_every_message_in_order_and_sorts_everything(times, raw_gaps):
    times = sorted(times)
    names = [f"m{i}" for i in range(len(times))]
    gaps = sorted({Gap(T + timedelta(minutes=s), T + timedelta(minutes=s + d)) for s, d in raw_gaps}, key=lambda g: g.start)
    rows = with_gaps(names, [iso(t) for t in times], gaps, T + timedelta(minutes=700))
    assert [r for r in rows if isinstance(r, str)] == names
    def when(r):
        return T + timedelta(minutes=times[names.index(r)]) if isinstance(r, str) else r.start
    keys = [when(r) for r in rows]
    assert keys == sorted(keys) or all(isinstance(r, str) for r in rows)
    if times:
        first = T + timedelta(minutes=times[0])
        assert [g for g in rows if isinstance(g, Gap)] == [g for g in gaps if (g.end or T) > first or g.end is None]


def test_gap_text():
    now = datetime(2026, 12, 24, 9, 0)
    assert gap_text(Gap(datetime(2026, 12, 23, 3, 16), datetime(2026, 12, 23, 17, 32)), now) == \
        "PC not receiving 3:16 AM – 5:32 PM (Yesterday): texts may be missing"
    assert gap_text(Gap(datetime(2026, 12, 23, 23, 0), datetime(2026, 12, 24, 1, 0)), now) == \
        "PC not receiving Yesterday 11:00 PM – Today 1:00 AM: texts may be missing"
    assert gap_text(Gap(datetime(2026, 12, 24, 8, 0), None), now) == \
        "PC not receiving since 8:00 AM (Today): texts may be missing"

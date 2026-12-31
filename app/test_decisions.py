import sqlite3

import pytest

from decisions import AI_ERROR, AI_NO, AI_PENDING, AI_YES, Decision, DecisionStore
from prefs import AI_MODES, PrefStore


@pytest.fixture
def db():
    connection = sqlite3.connect(":memory:")
    yield connection
    connection.close()


def decision(nid=1, session=7, rule="", ai="", why="", final=False) -> Decision:
    return Decision(notification_id=nid, session_id=session, decided_at="2026-12-24T10:00:00",
                    rule=rule, ai=ai, ai_why=why, final=final)


def test_save_and_read_back(db):
    store = DecisionStore(db)
    store.save(decision(rule="call", final=True))
    assert store.get(1) == decision(rule="call", final=True)
    assert store.get(2) is None


def test_first_decision_wins(db):
    """A notification is decided once; a replay never re-decides or re-pops it."""
    store = DecisionStore(db)
    assert store.save(decision(final=False)) is True
    assert store.save(decision(final=True)) is False
    assert store.get(1).final is False


def test_decided_ids(db):
    store = DecisionStore(db)
    store.save(decision(nid=1))
    store.save(decision(nid=5))
    assert store.decided({1, 2, 5}) == {1, 5}
    assert store.decided(set()) == set()


def test_ai_answer_updates_a_pending_row(db):
    store = DecisionStore(db)
    store.save(decision(ai=AI_PENDING))
    store.set_ai(1, AI_YES, "dinner moved", final=True)
    got = store.get(1)
    assert (got.ai, got.ai_why, got.final) == (AI_YES, "dinner moved", True)


def test_ai_answer_never_clears_a_rule_interruption(db):
    store = DecisionStore(db)
    store.save(decision(rule="always", ai=AI_PENDING, final=True))
    store.set_ai(1, AI_NO, "chit-chat", final=False)
    assert store.get(1).final is True


def test_ai_answer_only_lands_on_pending_rows(db):
    store = DecisionStore(db)
    store.save(decision(ai=AI_ERROR))
    store.set_ai(1, AI_YES, "late", final=True)
    assert store.get(1).ai == AI_ERROR and store.get(1).final is False


def test_pending_older_than(db):
    store = DecisionStore(db)
    store.save(decision(nid=1, ai=AI_PENDING))
    store.save(decision(nid=2, ai=AI_YES))
    assert store.pending_since("2026-12-24T10:00:01") == [1]
    assert store.pending_since("2026-12-24T09:59:59") == []


def test_popups_wait_until_shown(db):
    store = DecisionStore(db)
    store.save(decision(nid=1, final=True, rule="call"))
    store.save(decision(nid=2, final=False))
    store.save(decision(nid=3, ai=AI_PENDING))
    assert [d.notification_id for d in store.unshown()] == [1]
    store.mark_shown([1], "2026-12-24T10:00:05")
    assert store.unshown() == []
    store.mark_shown([1], "2026-12-24T10:09:00")  # second mark keeps the first time
    assert db.execute("SELECT shown_at FROM decisions WHERE notification_id = 1").fetchone()[0] == \
        "2026-12-24T10:00:05"


def test_for_session(db):
    store = DecisionStore(db)
    store.save(decision(nid=1, session=7))
    store.save(decision(nid=2, session=8))
    assert set(store.for_session(7)) == {1}


def test_ai_calls_counted_per_session(db):
    store = DecisionStore(db)
    store.save(decision(nid=1, ai=AI_YES))
    store.save(decision(nid=2, ai=AI_ERROR))
    store.save(decision(nid=3, ai=""))
    store.save(decision(nid=4, session=8, ai=AI_NO))
    assert store.ai_calls(7) == 2


# --- preferences ---------------------------------------------------------

def test_always_list_round_trip(db):
    prefs = PrefStore(db)
    assert prefs.always() == ()
    prefs.set_always(["Mom", "  Dad ", "", "mom"])
    assert prefs.always() == ("Dad", "Mom")  # trimmed, blanks and repeats (any case) dropped, sorted


def test_always_list_replaced_not_merged(db):
    prefs = PrefStore(db)
    prefs.set_always(["Mom"])
    prefs.set_always(["Dad"])
    assert prefs.always() == ("Dad",)


def test_ai_mode_defaults_to_live(db):
    prefs = PrefStore(db)
    assert prefs.ai_mode() == "live"
    for mode in AI_MODES:
        prefs.set_ai_mode(mode)
        assert prefs.ai_mode() == mode


def test_bad_ai_mode_rejected(db):
    with pytest.raises(ValueError):
        PrefStore(db).set_ai_mode("loud")


def test_unknown_stored_mode_reads_as_live(db):
    prefs = PrefStore(db)
    db.execute("INSERT OR REPLACE INTO prefs (key, value) VALUES ('ai_mode', 'garbage')")
    assert prefs.ai_mode() == "live"


def test_two_connections_see_each_others_changes(tmp_path):
    """The window writes preferences; the listener reads them."""
    path = str(tmp_path / "shared.db")
    window, listener = sqlite3.connect(path), sqlite3.connect(path)
    try:
        PrefStore(window).set_always(["Mom"])
        PrefStore(window).set_ai_mode("shadow")
        assert PrefStore(listener).always() == ("Mom",)
        assert PrefStore(listener).ai_mode() == "shadow"
    finally:
        window.close()
        listener.close()


def test_turned_down_suggestions_are_remembered(db):
    prefs = PrefStore(db)
    assert prefs.always_declined() == ()
    prefs.decline_always("Mom")
    prefs.decline_always("  mom ")
    prefs.decline_always("Dad")
    assert prefs.always_declined() == ("Dad", "Mom")


def test_add_always_keeps_the_others(db):
    prefs = PrefStore(db)
    prefs.set_always(["Dad"])
    prefs.add_always("Mom")
    assert prefs.always() == ("Dad", "Mom")

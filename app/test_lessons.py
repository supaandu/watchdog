"""Your answers after sessions, turned into examples for the AI and into 'always' suggestions."""
from datetime import datetime, timedelta

import pytest

from decisions import Decision, DecisionStore
from judge import PastDecision
from lessons import MAX_CONFIRMATIONS, MAX_CORRECTIONS, PER_SENDER, SUGGEST_AFTER, Lessons
from records import Notification
from sessions import SessionStore
from store import Store
from triage_rules import AlwaysList

SMS = "com.apple.MobileSMS"
T0 = datetime(2026, 12, 20, 10, 0, 0)
_uid = iter(range(1, 100_000))


@pytest.fixture
def store():
    with Store(":memory:") as s:
        yield s


def session(store, at=T0):
    return SessionStore(store.db).start("studying", at + timedelta(hours=1), at).id


def answered(store, sid, *, title="Sam", subtitle="", message="hey", app=SMS, rule="", final=False,
             should=True, at=T0, answered_at=None, ai="no", decided=True):
    """A notification in a session, its decision, and your answer about it."""
    note = Notification(connection=1, uid=next(_uid), app=app, title=title, subtitle=subtitle,
                        message=message, posted_at=at.isoformat(), received_at=at.isoformat(timespec="seconds"),
                        silent=False, pre_existing=False)
    store.save(note)
    nid = store.db.execute("SELECT id FROM notifications WHERE fingerprint = ?", (note.fingerprint,)).fetchone()[0]
    if decided:
        DecisionStore(store.db).save(Decision(nid, sid, at.isoformat(), rule, ai, "", final))
    if should is not None:
        SessionStore(store.db).set_feedback(sid, nid, should, answered_at or at + timedelta(hours=1))
    return nid


def test_no_answers_no_lessons(store):
    assert Lessons(store).recent() == ()


def test_a_held_message_you_wanted_becomes_a_should_interrupt_example(store):
    sid = session(store)
    answered(store, sid, title="Riley", message="dinner moved to 6", final=False, should=True)
    assert Lessons(store).recent() == (
        PastDecision(sender="Riley", chat="", app="Messages", message="dinner moved to 6", should_interrupt=True,
                     goal="studying"),)


def test_a_popup_you_did_not_want_becomes_a_should_not_example(store):
    sid = session(store)
    answered(store, sid, message="lmaooo", subtitle="Roommates", final=True, should=False, ai="yes")
    (lesson,) = Lessons(store).recent()
    assert lesson.should_interrupt is False and lesson.chat == "Roommates"


def test_rule_decisions_are_not_ai_lessons(store):
    """A call or an always-person got through by rule; the AI never decided those."""
    sid = session(store)
    answered(store, sid, app="com.apple.mobilephone", title="Mom", message="Missed Call", rule="call",
             final=True, should=False)
    assert Lessons(store).recent() == ()


def test_sms_reply_wording_is_stripped_from_the_sender(store):
    sid = session(store)
    answered(store, sid, title="Riley replied to you", message="ok")
    assert Lessons(store).recent()[0].sender == "Riley"


def test_corrections_come_first_newest_first_and_are_capped(store):
    sid = session(store)
    for i in range(MAX_CORRECTIONS + 5):
        answered(store, sid, title=f"P{i}", message=f"wrong {i}", final=False, should=True,
                 answered_at=T0 + timedelta(minutes=i))
    for i in range(MAX_CONFIRMATIONS + 5):
        answered(store, sid, title=f"Q{i}", message=f"right {i}", final=False, should=False,
                 answered_at=T0 + timedelta(hours=2, minutes=i))
    lessons = Lessons(store).recent()
    messages = [lesson.message for lesson in lessons]
    assert len(lessons) == MAX_CORRECTIONS + MAX_CONFIRMATIONS
    assert f"wrong {MAX_CORRECTIONS + 4}" in messages and "wrong 0" not in messages, "the newest corrections kept"
    assert sum(m.startswith("wrong") for m in messages) == MAX_CORRECTIONS
    assert sum(m.startswith("right") for m in messages) == MAX_CONFIRMATIONS


def test_a_deleted_message_drops_out(store):
    """Messages are deleted after 30 days; so are the lessons built on them."""
    sid = session(store)
    answered(store, sid, message="old", at=T0 - timedelta(days=40))
    answered(store, sid, message="new")
    store.purge(before=(T0 - timedelta(days=30)).isoformat())
    assert [lesson.message for lesson in Lessons(store).recent()] == ["new"]


def test_an_answer_never_attaches_to_a_reused_id_from_another_session(store):
    first, second = session(store), session(store, T0 + timedelta(days=1))
    nid = answered(store, first, message="first life", should=True)
    store.db.execute("DELETE FROM notifications")
    store.db.execute("DELETE FROM decisions")
    reused = answered(store, second, message="unrelated new message", should=None,
                      at=T0 + timedelta(days=1))
    assert reused == nid
    assert Lessons(store).recent() == (), "the old answer belonged to a different message"


# --- suggestions for the always list ---------------------------------------------

def test_three_held_messages_you_wanted_from_one_person_suggest_them(store):
    sid = session(store)
    for i in range(SUGGEST_AFTER):
        answered(store, sid, title="Mom", message=f"m{i}", final=False, should=True)
    assert Lessons(store).always_suggestion(AlwaysList([]), ()) == ("Mom", SUGGEST_AFTER)


def test_fewer_than_three_is_no_suggestion(store):
    sid = session(store)
    for i in range(SUGGEST_AFTER - 1):
        answered(store, sid, title="Mom", message=f"m{i}", final=False, should=True)
    answered(store, sid, title="Mom", message="meh", final=False, should=False)
    assert Lessons(store).always_suggestion(AlwaysList([]), ()) is None


def test_no_suggestion_for_people_already_listed_or_turned_down(store):
    sid = session(store)
    for name in ("Mom", "Dad"):
        for i in range(SUGGEST_AFTER):
            answered(store, sid, title=name, message=f"{name}{i}", final=False, should=True)
    lessons = Lessons(store)
    assert lessons.always_suggestion(AlwaysList(["mom"]), ("DAD",)) is None


def test_most_wanted_person_is_suggested_first(store):
    sid = session(store)
    for name, count in (("Dad", SUGGEST_AFTER), ("Mom", SUGGEST_AFTER + 2)):
        for i in range(count):
            answered(store, sid, title=name, message=f"{name}{i}", final=False, should=True)
    assert Lessons(store).always_suggestion(AlwaysList([]), ())[0] == "Mom"


def test_popups_you_confirmed_do_not_count_towards_a_suggestion(store):
    """Only held messages you wanted count: the AI already let the others through."""
    sid = session(store)
    for i in range(SUGGEST_AFTER):
        answered(store, sid, title="Mom", message=f"m{i}", final=True, should=True, ai="yes")
    assert Lessons(store).always_suggestion(AlwaysList([]), ()) is None


def test_old_feedback_is_purged_with_its_messages(store):
    sid = session(store)
    answered(store, sid, message="old", at=T0 - timedelta(days=40), answered_at=T0 - timedelta(days=40))
    answered(store, sid, message="new")
    removed = SessionStore(store.db).purge_feedback(before=(T0 - timedelta(days=30)).isoformat())
    assert removed == 1
    assert len(store.db.execute("SELECT * FROM feedback").fetchall()) == 1


# --- what counts as the AI being wrong -------------------------------------------

def test_shadow_mode_yes_you_rejected_is_a_correction(store):
    """Shadow mode: the AI said yes, nothing popped up, and you said no. The AI was wrong."""
    sid = session(store)
    for i in range(MAX_CONFIRMATIONS + 3):
        answered(store, sid, title=f"Q{i}", message=f"agreed {i}", ai="no", final=False, should=False,
                 answered_at=T0 + timedelta(hours=2, minutes=i))
    answered(store, sid, title="Eli", message="shadow mistake", ai="yes", final=False, should=False)
    assert "shadow mistake" in [lesson.message for lesson in Lessons(store).recent()]


def test_shadow_mode_yes_you_wanted_is_a_confirmation_not_a_correction(store):
    sid = session(store)
    answered(store, sid, title="Eli", message="ai was right", ai="yes", final=False, should=True)
    for i in range(MAX_CORRECTIONS):
        answered(store, sid, title=f"P{i}", message=f"wrong {i}", ai="no", should=True,
                 answered_at=T0 + timedelta(hours=1, minutes=i))
    lessons = Lessons(store).recent()
    assert len(lessons) == MAX_CORRECTIONS + 1, "15 corrections plus it, as one of the confirmations"


def test_real_mistakes_come_before_messages_the_ai_never_judged(store):
    """AI off, errored or over the cap: useful, but after the AI's actual mistakes."""
    sid = session(store)
    for i in range(MAX_CORRECTIONS):
        answered(store, sid, title=f"U{i}", message=f"unjudged {i}", ai="error", should=True,
                 answered_at=T0 + timedelta(hours=3, minutes=i))
    answered(store, sid, title="Eli", message="real mistake", ai="no", should=True)
    messages = [lesson.message for lesson in Lessons(store).recent()]
    assert "real mistake" in messages and len(messages) == MAX_CORRECTIONS, "a real mistake is never crowded out"


def test_one_chatty_person_cannot_fill_every_slot(store):
    sid = session(store)
    for i in range(10):
        answered(store, sid, title="Dana", message=f"spam {i}", should=True, answered_at=T0 + timedelta(minutes=i))
    answered(store, sid, title="Riley", message="dinner moved", should=True)
    senders = [lesson.sender for lesson in Lessons(store).recent()]
    assert senders.count("Dana") == PER_SENDER and "Riley" in senders


def test_identical_messages_appear_once(store):
    sid = session(store)
    for i in range(3):
        answered(store, sid, title="Dana", message="ok", should=False, ai="yes", final=True,
                 at=T0 + timedelta(minutes=i))
    assert [lesson.message for lesson in Lessons(store).recent()] == ["ok"]


def test_a_message_with_no_decision_still_counts_if_it_arrived_during_the_session(store):
    """E.g. it came in the last seconds before the session ended, before the listener decided it."""
    sid = session(store)
    answered(store, sid, title="Riley", message="last second", decided=False, at=T0 + timedelta(minutes=59))
    answered(store, sid, title="Riley", message="before it began", decided=False, at=T0 - timedelta(minutes=5))
    assert [lesson.message for lesson in Lessons(store).recent()] == ["last second"]


def test_a_call_with_no_decision_is_not_an_ai_lesson(store):
    sid = session(store)
    answered(store, sid, app="com.apple.mobilephone", title="Mom", message="Missed Call", decided=False,
             at=T0 + timedelta(minutes=5))
    assert Lessons(store).recent() == ()


def test_examples_carry_the_session_they_came_from(store):
    sid = SessionStore(store.db).start("studying, unless dinner plans change", T0 + timedelta(hours=1), T0).id
    answered(store, sid, message="dinner moved to 6")
    assert Lessons(store).recent()[0].goal == "studying, unless dinner plans change"


# --- suggestion quality -------------------------------------------------------------

def test_no_suggestion_when_you_mostly_said_no_for_that_person(store):
    sid = session(store)
    for i in range(SUGGEST_AFTER):
        answered(store, sid, title="Mom", message=f"yes {i}", should=True)
    for i in range(SUGGEST_AFTER + 1):
        answered(store, sid, title="Mom", message=f"no {i}", should=False)
    assert Lessons(store).always_suggestion(AlwaysList([]), ()) is None


def test_name_variants_count_together(store):
    sid = session(store)
    for i, name in enumerate(("Mom", "mom", "Mom  ")):
        answered(store, sid, title=name, message=f"m{i}", should=True)
    assert Lessons(store).always_suggestion(AlwaysList([]), ())[1] == SUGGEST_AFTER


def test_rule_messages_read_on_the_phone_do_not_count(store):
    sid = session(store)
    for i in range(SUGGEST_AFTER):
        answered(store, sid, title="Mom", message=f"m{i}", rule="always", final=False, should=True, ai="")
    assert Lessons(store).always_suggestion(AlwaysList([]), ()) is None


# --- changing your mind: the newest answer wins ---------------------------------

def test_your_newest_answer_about_a_person_is_always_included(store):
    """Three old AI mistakes from Coach must not hide your newer 'wait' about Coach."""
    sid = session(store)
    for i in range(PER_SENDER):
        answered(store, sid, title="Coach", message=f"old {i}", ai="no", should=True,
                 answered_at=T0 + timedelta(days=1, minutes=i))
    answered(store, sid, title="Coach", message="newest", ai="no", should=False,
             answered_at=T0 + timedelta(days=5))
    lessons = Lessons(store).recent()
    coach = [lesson for lesson in lessons if lesson.sender == "Coach"]
    assert len(coach) == PER_SENDER
    assert lessons[0].message == "newest" and lessons[0].should_interrupt is False


def test_the_latest_label_for_the_same_message_wins(store):
    sid = session(store)
    answered(store, sid, title="Dana", message="ok", ai="no", should=True, at=T0,
             answered_at=T0 + timedelta(days=1))
    answered(store, sid, title="Dana", message="ok", ai="no", should=False, at=T0 + timedelta(minutes=1),
             answered_at=T0 + timedelta(days=6))
    assert [(lesson.message, lesson.should_interrupt) for lesson in Lessons(store).recent()] == [("ok", False)]


def test_examples_are_listed_newest_first(store):
    sid = session(store)
    answered(store, sid, title="A", message="older mistake", ai="no", should=True,
             answered_at=T0 + timedelta(days=1))
    answered(store, sid, title="B", message="newer confirmation", ai="no", should=False,
             answered_at=T0 + timedelta(days=2))
    assert [lesson.message for lesson in Lessons(store).recent()] == ["newer confirmation", "older mistake"]

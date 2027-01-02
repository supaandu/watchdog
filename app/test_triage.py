import asyncio
from datetime import datetime, timedelta

import pytest
from hypothesis import HealthCheck, given, settings, strategies as st
from prop_budget import examples

from decisions import AI_ERROR, AI_NO, AI_PENDING, AI_YES, DecisionStore
from judge import JudgeError, JudgeInput, Judgement
from prefs import PrefStore
from records import Notification
from sessions import SessionStore
from store import Store
from triage import Triage, earlier_in_chat

T0 = datetime(2026, 12, 24, 10, 0, 0)
SMS = "com.apple.MobileSMS"


class Clock:
    def __init__(self, now=T0):
        self.now = now

    def __call__(self):
        return self.now


class FakeJudge:
    def __init__(self, answer=False, error=False):
        self.answer, self.error, self.cases = answer, error, []

    async def judge(self, case: JudgeInput) -> Judgement:
        self.cases.append(case)
        if self.error:
            raise JudgeError("timed out")
        answer = self.answer(case) if callable(self.answer) else self.answer
        return Judgement(interrupt=answer, why="because")


_uid = iter(range(1, 10_000))


def add(store, at, app=SMS, title="Sam", subtitle="", message="hey", pre_existing=False, posted=None):
    note = Notification(connection=1, uid=next(_uid), app=app, title=title, subtitle=subtitle, message=message,
                        posted_at=(posted or at).isoformat(), received_at=at.isoformat(timespec="seconds"),
                        silent=False, pre_existing=pre_existing)
    store.save(note)  # an identical notification is stored once (a replay), so look it up by content
    return store.db.execute("SELECT id FROM notifications WHERE fingerprint = ?",
                            (note.fingerprint,)).fetchone()[0]


@pytest.fixture
def store():
    with Store(":memory:") as s:
        yield s


def start(store, at=T0, minutes=50, sentence="studying"):
    return SessionStore(store.db).start(sentence, at + timedelta(minutes=minutes), at)


def triage(store, judge=None, clock=None, **kw):
    return Triage(store, judge, clock or Clock(T0 + timedelta(minutes=1)), **kw)


async def run(worker):
    await worker.step()
    await worker.drain()


def decision(store, nid):
    return DecisionStore(store.db).get(nid)


# --- when it runs at all -------------------------------------------------

async def test_nothing_happens_without_a_session(store):
    nid = add(store, T0, app="com.apple.mobilephone")
    judge = FakeJudge(True)
    await run(triage(store, judge))
    assert decision(store, nid) is None and judge.cases == []


async def test_notifications_before_the_session_are_ignored(store):
    before = add(store, T0 - timedelta(minutes=5), app="com.apple.mobilephone")
    start(store)
    await run(triage(store))
    assert decision(store, before) is None


async def test_backlog_posted_before_the_session_is_ignored(store):
    start(store)
    old = add(store, T0 + timedelta(seconds=30), app="com.apple.mobilephone", pre_existing=True,
              posted=T0 - timedelta(hours=1))
    await run(triage(store))
    assert decision(store, old) is None


async def test_backlog_posted_during_the_session_is_decided(store):
    """A call missed while Bluetooth was down still pops up once the link is back."""
    start(store)
    late = add(store, T0 + timedelta(seconds=30), app="com.apple.mobilephone", pre_existing=True,
               posted=T0 + timedelta(seconds=10))
    await run(triage(store))
    assert decision(store, late).final is True


# --- rules ----------------------------------------------------------------

async def test_call_interrupts_without_asking_the_ai(store):
    session = start(store)
    nid = add(store, T0 + timedelta(seconds=5), app="com.apple.mobilephone")
    judge = FakeJudge(False)
    await run(triage(store, judge))
    got = decision(store, nid)
    assert (got.final, got.rule, got.ai, got.session_id) == (True, "call", "", session.id)
    assert judge.cases == []


async def test_always_person_interrupts(store):
    start(store)
    PrefStore(store.db).set_always(["Mom"])
    nid = add(store, T0 + timedelta(seconds=5), title="Mom", message="hi")
    await run(triage(store, FakeJudge(False)))
    assert decision(store, nid).rule == "always" and decision(store, nid).final


async def test_urgent_word_interrupts(store):
    start(store)
    nid = add(store, T0 + timedelta(seconds=5), message="call me asap")
    await run(triage(store, FakeJudge(False)))
    assert decision(store, nid).rule == "urgent"


async def test_seen_on_phone_never_pops_up(store):
    start(store)
    nid = add(store, T0 + timedelta(seconds=5), app="com.apple.mobilephone")
    store.db.execute("UPDATE notifications SET removed_at = ? WHERE id = ?", (T0.isoformat(), nid))
    judge = FakeJudge(True)
    await run(triage(store, judge))
    assert decision(store, nid).final is False and decision(store, nid).rule == "call"
    assert judge.cases == []


# --- AI ------------------------------------------------------------------

async def test_ai_yes_interrupts_in_live_mode(store):
    start(store, sentence="studying, unless dinner changes")
    nid = add(store, T0 + timedelta(seconds=5), message="dinner moved to 6")
    judge = FakeJudge(True)
    await run(triage(store, judge))
    got = decision(store, nid)
    assert (got.final, got.ai, got.ai_why, got.rule) == (True, AI_YES, "because", "")
    case = judge.cases[0]
    assert case.goal == "studying, unless dinner changes" and case.sender == "Sam"
    assert case.minutes_left == 49 and case.app == "Messages"


async def test_ai_no_holds(store):
    start(store)
    nid = add(store, T0 + timedelta(seconds=5))
    await run(triage(store, FakeJudge(False)))
    assert (decision(store, nid).final, decision(store, nid).ai) == (False, AI_NO)


async def test_shadow_mode_records_but_never_interrupts(store):
    start(store)
    PrefStore(store.db).set_ai_mode("shadow")
    nid = add(store, T0 + timedelta(seconds=5))
    await run(triage(store, FakeJudge(True)))
    assert (decision(store, nid).final, decision(store, nid).ai) == (False, AI_YES)


async def test_off_mode_never_asks(store):
    start(store)
    PrefStore(store.db).set_ai_mode("off")
    nid = add(store, T0 + timedelta(seconds=5))
    judge = FakeJudge(True)
    await run(triage(store, judge))
    assert judge.cases == [] and decision(store, nid).ai == "" and not decision(store, nid).final


async def test_no_judge_configured_just_uses_rules(store):
    start(store)
    nid = add(store, T0 + timedelta(seconds=5))
    await run(triage(store, None))
    assert decision(store, nid).final is False and decision(store, nid).ai == ""


async def test_ai_error_holds_the_message(store):
    start(store)
    nid = add(store, T0 + timedelta(seconds=5))
    await run(triage(store, FakeJudge(error=True)))
    assert (decision(store, nid).final, decision(store, nid).ai) == (False, AI_ERROR)


async def test_shop_and_game_apps_never_reach_the_ai(store):
    start(store)
    add(store, T0 + timedelta(seconds=5), app="com.ubercab.UberEats", title="Order", message="on its way")
    add(store, T0 + timedelta(seconds=6), app="com.blitzstudios.sleeperbot", message="trade offer")
    judge = FakeJudge(True)
    await run(triage(store, judge))
    assert judge.cases == []


async def test_ai_cap_per_session(store):
    start(store)
    ids = [add(store, T0 + timedelta(seconds=i + 1), message=f"msg {i}") for i in range(5)]
    judge = FakeJudge(False)
    await run(triage(store, judge, ai_cap=3))
    assert len(judge.cases) == 3
    assert [decision(store, n).ai for n in ids] == [AI_NO, AI_NO, AI_NO, "", ""]


async def test_each_notification_is_decided_once(store):
    start(store)
    add(store, T0 + timedelta(seconds=5))
    judge = FakeJudge(False)
    worker = triage(store, judge)
    await run(worker)
    await run(worker)
    assert len(judge.cases) == 1


async def test_stale_pending_answer_becomes_an_error(store):
    """If the listener died mid-question, the row does not stay 'pending' forever."""
    start(store)
    nid = add(store, T0 + timedelta(seconds=5))
    DecisionStore(store.db).save(__import__("decisions").Decision(
        nid, 1, T0.isoformat(), "", AI_PENDING, "", False))
    await run(triage(store, clock=Clock(T0 + timedelta(minutes=3))))
    assert decision(store, nid).ai == AI_ERROR


async def test_ai_sees_recent_messages_from_the_same_chat_only(store):
    start(store)
    add(store, T0 + timedelta(seconds=1), message="are we on tonight")
    add(store, T0 + timedelta(seconds=2), title="Dana", message="unrelated")
    add(store, T0 + timedelta(seconds=3), subtitle="Dinner crew", message="group stuff")
    judge = FakeJudge(False)
    await run(triage(store, judge))
    sams = [c for c in judge.cases if c.sender == "Sam" and not c.chat]
    assert sams[-1].earlier == ()  # the first one has no history
    add(store, T0 + timedelta(seconds=40), message="dinner moved")
    await run(triage(store, judge, clock=Clock(T0 + timedelta(minutes=2))))
    assert judge.cases[-1].earlier == ("Sam: are we on tonight",)


async def test_group_text_tells_the_ai_the_group(store):
    start(store)
    add(store, T0 + timedelta(seconds=1), title="Sam", subtitle="Dinner crew", message="6pm?")
    judge = FakeJudge(False)
    await run(triage(store, judge))
    assert judge.cases[0].chat == "Dinner crew" and judge.cases[0].sender == "Sam"


def test_earlier_in_chat_window_and_limit(store):
    ids = [add(store, T0 + timedelta(minutes=m), message=f"m{m}") for m in (0, 40, 41, 42, 43, 44)]
    items = store.between(T0.isoformat(), (T0 + timedelta(hours=1)).isoformat())
    last = next(i for i in items if i.id == ids[-1])
    assert earlier_in_chat(last, items) == ("Sam: m41", "Sam: m42", "Sam: m43")


# --- properties ----------------------------------------------------------

KINDS = st.sampled_from(["call", "mom", "urgent", "text", "shop", "group"])


def _make(store, kind, at):
    return {
        "call": lambda: add(store, at, app="com.apple.mobilephone"),
        "mom": lambda: add(store, at, title="Mom"),
        "urgent": lambda: add(store, at, message="emergency"),
        "text": lambda: add(store, at, message="lol"),
        "shop": lambda: add(store, at, app="com.ubercab.UberEats", message="urgent deal"),
        "group": lambda: add(store, at, subtitle="Crew", message="hi"),
    }[kind]()


@settings(max_examples=examples(200), deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(st.lists(st.tuples(KINDS, st.integers(-120, 3600)), max_size=12),
       st.sampled_from(["live", "shadow", "off"]), st.lists(st.booleans(), min_size=1, max_size=12),
       st.booleans())
def test_safety_properties(events, mode, answers, ai_fails):
    with Store(":memory:") as s:
        start(s, minutes=50)
        PrefStore(s.db).set_always(["Mom"])
        PrefStore(s.db).set_ai_mode(mode)
        made = [(kind, offset, _make(s, kind, T0 + timedelta(seconds=offset))) for kind, offset in events]
        answer_iter = iter(answers * 20)
        judge = FakeJudge(lambda _case: next(answer_iter), error=ai_fails)
        clock = Clock(T0 + timedelta(seconds=2999))
        worker = Triage(s, judge, clock)
        async def twice():
            await run(worker)
            await run(worker)  # a second pass changes nothing
        asyncio.run(twice())
        store_d = DecisionStore(s.db)
        for kind, offset, nid in made:
            got = store_d.get(nid)
            inside = 0 <= offset <= 2999  # after the clock = not arrived yet
            if not inside:
                assert got is None, "nothing outside the session is decided"
                continue
            # Rules always win, whatever the AI says or whether it is up.
            if kind in ("call", "mom", "urgent"):
                assert got.final is True
            if kind == "shop":
                assert got.final is False and got.ai == ""
            if got.ai:
                assert kind in ("text", "group")
            if mode != "live" or ai_fails:
                assert got.final == (kind in ("call", "mom", "urgent"))
        asked = {nid for kind, offset, nid in made
                 if kind in ("text", "group") and 0 <= offset <= 2999 and mode != "off"}
        assert len(judge.cases) == len(asked), "the AI is asked exactly once per eligible message"


# --- review findings: slow AI, things changing mid-question ---------------

class GatedJudge:
    """Answers only when released, to model a slow API."""

    def __init__(self, answer=True, error=None):
        self.answer, self.error, self.cases = answer, error, []
        self.release = asyncio.Event()

    async def judge(self, case):
        self.cases.append(case)
        await self.release.wait()
        if self.error is not None:
            raise self.error
        return Judgement(interrupt=self.answer, why="because")


async def test_call_is_decided_while_the_ai_is_still_thinking(store):
    start(store)
    text = add(store, T0 + timedelta(seconds=1), message="are you around")
    clock = Clock(T0 + timedelta(seconds=2))
    judge = GatedJudge()
    worker = triage(store, judge, clock=clock)
    await worker.step()
    await asyncio.sleep(0)  # let the AI task start and block
    call = add(store, T0 + timedelta(seconds=3), app="com.apple.mobilephone")
    clock.now = T0 + timedelta(seconds=4)
    await worker.step()  # must not wait for the blocked AI question
    assert decision(store, call).final is True
    assert decision(store, text).ai == AI_PENDING
    judge.release.set()
    await worker.drain()
    assert decision(store, text).ai == AI_YES


async def test_message_read_on_phone_while_ai_thinks_does_not_pop_up(store):
    start(store)
    nid = add(store, T0 + timedelta(seconds=1))
    judge = GatedJudge(answer=True)
    worker = triage(store, judge)
    await worker.step()
    await asyncio.sleep(0)
    store.db.execute("UPDATE notifications SET removed_at = ? WHERE id = ?", (T0.isoformat(), nid))
    judge.release.set()
    await worker.drain()
    got = decision(store, nid)
    assert got.ai == AI_YES and got.final is False


async def test_session_ending_before_the_question_skips_it(store):
    session = start(store)
    nid = add(store, T0 + timedelta(seconds=1))
    judge = FakeJudge(True)
    worker = triage(store, judge)
    await worker.step()  # task queued, not yet run
    SessionStore(store.db).end(session.id, T0 + timedelta(seconds=30))
    await worker.drain()
    assert decision(store, nid).ai == "skipped" and judge.cases == []


async def test_turning_ai_off_skips_queued_questions(store):
    start(store)
    ids = [add(store, T0 + timedelta(seconds=i + 1), message=f"m{i}") for i in range(3)]
    judge = FakeJudge(True)
    worker = triage(store, judge)
    await worker.step()
    PrefStore(store.db).set_ai_mode("off")
    await worker.drain()
    assert judge.cases == [] and all(decision(store, n).ai == "skipped" for n in ids)


async def test_switching_to_shadow_mid_question_does_not_interrupt(store):
    start(store)
    nid = add(store, T0 + timedelta(seconds=1))
    judge = GatedJudge(answer=True)
    worker = triage(store, judge)
    await worker.step()
    await asyncio.sleep(0)
    PrefStore(store.db).set_ai_mode("shadow")
    judge.release.set()
    await worker.drain()
    assert decision(store, nid).final is False and decision(store, nid).ai == AI_YES


async def test_unexpected_judge_exception_holds_the_message(store, caplog):
    start(store)
    nid = add(store, T0 + timedelta(seconds=1), message="secret plans")
    judge = GatedJudge(error=TypeError("Could not resolve authentication method: secret plans"))
    judge.release.set()
    await run(triage(store, judge))
    assert decision(store, nid).ai == AI_ERROR and decision(store, nid).final is False
    assert "TypeError" in caplog.text and "secret plans" not in caplog.text


async def test_slow_question_is_not_expired_while_still_running(store):
    start(store)
    nid = add(store, T0 + timedelta(seconds=1))
    clock = Clock(T0 + timedelta(seconds=2))
    judge = GatedJudge(answer=False)
    worker = triage(store, judge, clock=clock)
    await worker.step()
    await asyncio.sleep(0)
    clock.now = T0 + timedelta(minutes=10)  # long past the expiry, but the session still runs (50 min)
    await worker.step()
    assert decision(store, nid).ai == AI_PENDING
    judge.release.set()
    await worker.drain()
    assert decision(store, nid).ai == AI_NO


async def test_burst_runs_at_most_three_questions_at_once(store):
    start(store)
    for i in range(7):
        add(store, T0 + timedelta(seconds=i + 1), message=f"m{i}")
    judge = GatedJudge(answer=False)
    worker = triage(store, judge)
    await worker.step()
    for _ in range(5):
        await asyncio.sleep(0)
    assert len(judge.cases) == 3
    judge.release.set()
    await worker.drain()
    assert len(judge.cases) == 7


def test_purge_removes_old_and_orphaned_decisions(store):
    from decisions import Decision
    start(store)
    kept = add(store, T0 + timedelta(seconds=1))
    gone = add(store, T0 - timedelta(days=40))
    decisions = DecisionStore(store.db)
    decisions.save(Decision(kept, 1, T0.isoformat(), "", "", "", False))
    decisions.save(Decision(gone, 1, T0.isoformat(), "call", "", "", True))
    decisions.save(Decision(999, 1, (T0 - timedelta(days=40)).isoformat(), "", "", "", False))
    store.purge(before=(T0 - timedelta(days=30)).isoformat())
    decisions.purge(before=(T0 - timedelta(days=30)).isoformat())
    assert decisions.get(kept) is not None
    assert decisions.get(gone) is None, "its notification was purged; the id may be reused"
    assert decisions.get(999) is None


async def test_reused_notification_id_after_purge_is_decided_fresh(store):
    """Empty the table, purge decisions, and a new notification with the same id still pops up."""
    from decisions import Decision
    start(store)
    first = add(store, T0 + timedelta(seconds=1))
    DecisionStore(store.db).save(Decision(first, 1, T0.isoformat(), "", AI_NO, "", False))
    store.db.execute("DELETE FROM notifications")
    DecisionStore(store.db).purge(before="0000")
    again = add(store, T0 + timedelta(seconds=2), app="com.apple.mobilephone")
    assert again == first
    await run(triage(store))
    assert decision(store, again).final is True


# --- your past answers reach the AI ----------------------------------------------

async def test_ai_question_carries_your_past_answers(store):
    old = SessionStore(store.db).start("studying", T0 - timedelta(days=1, minutes=-50), T0 - timedelta(days=1))
    earlier = add(store, T0 - timedelta(days=1, minutes=-5), title="Riley", message="dinner moved to 6")
    from decisions import Decision
    DecisionStore(store.db).save(Decision(earlier, old.id, T0.isoformat(), "", AI_NO, "", False))
    SessionStore(store.db).set_feedback(old.id, earlier, True, T0 - timedelta(hours=20))
    start(store)
    add(store, T0 + timedelta(seconds=5), message="are we still on")
    judge = FakeJudge()
    await run(triage(store, judge))
    (case,) = judge.cases
    assert [(p.message, p.should_interrupt) for p in case.lessons] == [("dinner moved to 6", True)]


async def test_a_failure_reading_past_answers_still_asks_the_ai(store, monkeypatch):
    import sqlite3

    import lessons
    start(store)
    nid = add(store, T0 + timedelta(seconds=5), message="are we still on")

    def broken(self):
        raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(lessons.Lessons, "recent", broken)
    judge = FakeJudge(answer=True)
    await run(triage(store, judge))
    assert judge.cases[0].lessons == () and decision(store, nid).final is True

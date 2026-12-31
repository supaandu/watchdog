"""Decides, for each notification arriving during a focus session, whether it should interrupt.

Runs in the listener every few seconds. Rules first (instant, offline) for every new notification;
then, only for messages from people that no rule let through, the AI, in background tasks so a slow
answer never delays a call. Final answer = rule OR (AI yes and mode is live and not already read).
Logs carry ids and codes only, never names, message text or the AI's reason.
"""
import asyncio
import logging
from collections.abc import Callable, Sequence
from datetime import datetime, timedelta

from decisions import AI_ERROR, AI_NO, AI_PENDING, AI_SKIPPED, AI_YES, Decision, DecisionStore
from judge import Judge, JudgeError, JudgeInput, PastDecision
from lessons import Lessons, describe
from prefs import PrefStore
from records import Notification
from sessions import Session, SessionStore, iso
from store import Store, Stored
from triage_rules import AlwaysList, may_ask_ai, person_of, rule_hit

AI_CAP_PER_SESSION = 150  # a runaway group chat cannot run up a bill
AI_CONCURRENCY = 3
PENDING_EXPIRY = timedelta(minutes=2)  # an AI answer still missing after this (e.g. a crash) is an error
EARLIER_LIMIT = 3
EARLIER_WINDOW = timedelta(minutes=30)

log = logging.getLogger("watchdog.triage")


def chat_key(note: Notification) -> tuple[str, str, str]:
    """Same conversation: same app and group, and for private chats the same person."""
    return (note.app, note.subtitle, "" if note.subtitle else person_of(note))


def earlier_in_chat(item: Stored, seen: Sequence[Stored]) -> tuple[str, ...]:
    """Up to the last few messages of the same chat before this one, for context."""
    note = item.notification
    since = (datetime.fromisoformat(note.received_at) - EARLIER_WINDOW).isoformat()
    lines = [f"{person_of(other.notification)}: {other.notification.message}" for other in seen
             if other.id != item.id and chat_key(other.notification) == chat_key(note)
             and since <= other.notification.received_at <= note.received_at]
    return tuple(lines[-EARLIER_LIMIT:])


def minutes_left(session: Session, now: datetime) -> int:
    return max(0, int((datetime.fromisoformat(session.planned_end) - now).total_seconds() // 60))


def judge_input(item: Stored, session: Session, now: datetime, earlier: tuple[str, ...],
                lessons: tuple[PastDecision, ...] = ()) -> JudgeInput:
    sender, chat, app = describe(item.notification)
    return JudgeInput(goal=session.sentence, minutes_left=minutes_left(session, now), sender=sender, chat=chat,
                      app=app, message=item.notification.message, earlier=earlier, lessons=lessons)


class Triage:
    def __init__(self, store: Store, judge: Judge | None, clock: Callable[[], datetime] = datetime.now,
                 ai_cap: int = AI_CAP_PER_SESSION):
        self.store, self.judge, self.clock, self.ai_cap = store, judge, clock, ai_cap
        self.sessions = SessionStore(store.db)
        self.decisions = DecisionStore(store.db)
        self.prefs = PrefStore(store.db)
        self.lessons = Lessons(store)
        self.inflight: dict[int, asyncio.Task] = {}
        self.slots = asyncio.Semaphore(AI_CONCURRENCY)

    async def step(self) -> None:
        """Decide every new notification by rule now; queue AI questions without waiting for them."""
        now = self.clock()
        self.inflight = {nid: task for nid, task in self.inflight.items() if not task.done()}
        self._expire_pending(now)
        session = self.sessions.active(now)
        if session is None:
            return
        items = self.store.between(session.started_at, iso(now))
        done = self.decisions.decided(item.id for item in items)
        fresh = [item for item in items if item.id not in done]
        if not fresh:
            return
        always, mode = AlwaysList(self.prefs.always()), self.prefs.ai_mode()
        for item in fresh:
            self._decide(item, session, items, always, mode)

    async def drain(self) -> None:
        """Wait for queued AI questions (tests, and a tidy shutdown)."""
        while self.inflight:
            tasks = list(self.inflight.values())
            await asyncio.gather(*tasks, return_exceptions=True)
            self.inflight = {nid: task for nid, task in self.inflight.items() if not task.done()}

    def _expire_pending(self, now: datetime) -> None:
        for nid in self.decisions.pending_since(iso(now - PENDING_EXPIRY)):
            if nid in self.inflight:  # still being asked (e.g. queued behind a burst)
                continue
            self.decisions.set_ai(nid, AI_ERROR, "", final=False)
            log.warning("breakthrough check: AI answer for id=%d never arrived", nid)

    def _wants_ai(self, item: Stored, session: Session, mode: str) -> bool:
        if mode == "off" or self.judge is None or not may_ask_ai(item.notification):
            return False
        if self.decisions.ai_calls(session.id) >= self.ai_cap:
            log.warning("breakthrough check: AI limit of %d messages reached this session", self.ai_cap)
            return False
        return True

    def _decide(self, item: Stored, session: Session, seen: Sequence[Stored], always: AlwaysList,
                mode: str) -> None:
        hit = rule_hit(item.notification, always)
        seen_on_phone = item.removed_at is not None
        ask = hit is None and not seen_on_phone and self._wants_ai(item, session, mode)
        decision = Decision(notification_id=item.id, session_id=session.id, decided_at=iso(self.clock()),
                            rule=hit.value if hit else "", ai=AI_PENDING if ask else "", ai_why="",
                            final=hit is not None and not seen_on_phone)
        if not self.decisions.save(decision):
            return
        log.info("breakthrough check: id=%d rule=%s interrupt=%s%s", item.id, decision.rule or "-",
                 decision.final, " (asking AI)" if ask else "")
        if ask:
            earlier = earlier_in_chat(item, seen)
            self.inflight[item.id] = asyncio.create_task(self._ask_ai(item.id, session.id, earlier))

    async def _ask_ai(self, nid: int, session_id: int, earlier: tuple[str, ...]) -> None:
        async with self.slots:
            try:
                await self._ask_ai_now(nid, session_id, earlier)
            except Exception as error:  # e.g. an SDK error type we did not expect; text may hold data
                self.decisions.set_ai(nid, AI_ERROR, "", final=False)
                log.warning("breakthrough check: AI failed for id=%d (%s)", nid, type(error).__name__)

    def _still_wanted(self, nid: int, session_id: int) -> tuple[Stored, Session] | None:
        """The message, if it is still worth asking about: same session running, AI on, not read yet."""
        session = self.sessions.active(self.clock())
        item = self.store.by_ids([nid]).get(nid)
        if session is None or session.id != session_id or self.prefs.ai_mode() == "off" \
                or item is None or item.removed_at is not None:
            return None
        return item, session

    def _lessons(self) -> tuple[PastDecision, ...]:
        """Your past answers as examples; without them (e.g. database busy) the AI is still asked."""
        try:
            return self.lessons.recent()
        except Exception as error:
            log.warning("breakthrough check: past answers not read (%s)", type(error).__name__)
            return ()

    async def _ask_ai_now(self, nid: int, session_id: int, earlier: tuple[str, ...]) -> None:
        wanted = self._still_wanted(nid, session_id)
        if wanted is None:
            self.decisions.set_ai(nid, AI_SKIPPED, "", final=False)
            log.info("breakthrough check: id=%d no longer needs the AI", nid)
            return
        item, session = wanted
        try:
            verdict = await self.judge.judge(judge_input(item, session, self.clock(), earlier, self._lessons()))
        except JudgeError as error:
            self.decisions.set_ai(nid, AI_ERROR, "", final=False)
            log.warning("breakthrough check: AI gave no answer for id=%d: %s", nid, error)
            return
        live = self.prefs.ai_mode() == "live" and self._still_wanted(nid, session_id) is not None
        final = verdict.interrupt and live
        self.decisions.set_ai(nid, AI_YES if verdict.interrupt else AI_NO, verdict.why, final=final)
        log.info("breakthrough check: id=%d ai=%s interrupt=%s", nid, "yes" if verdict.interrupt else "no", final)

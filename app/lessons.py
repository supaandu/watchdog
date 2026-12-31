"""Your answers after sessions, turned into examples for the AI and into 'always' suggestions.

The AI model never changes. Instead, recent answers go into each question as examples, so its
judgement follows your taste. Priority: answers where the AI said the opposite (its real mistakes),
then answers on messages it never judged (AI off, errored, over the cap), then a few where it was
right, so it does not swing too far. Lessons rest on the stored messages, so they disappear when
those are deleted after 30 days.

An answer counts only for a message from that same session (its decision row, or failing that its
arrival time): notification ids are reused after old messages are deleted, and an old answer must
never attach to a new, unrelated message.
"""
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass

from decisions import AI_NO, AI_YES, DecisionStore
from judge import PastDecision
from records import Notification
from sessions import SessionStore
from store import Store
from triage_rules import TEXTS_APP, AlwaysList, may_ask_ai, name_key, person_of
from ui_model import friendly_app

MAX_CORRECTIONS = 15  # the AI's mistakes, then messages it never judged
MAX_CONFIRMATIONS = 5  # a few where it was right
PER_SENDER = 3  # one chatty person cannot fill every slot
SCAN_LIMIT = 300  # newest answers looked at
SUGGEST_AFTER = 3  # held messages you wanted from one person before suggesting the always list
APP_NAMES = {"com.apple.MobileSMS": "Messages", "net.whatsapp.WhatsApp": "WhatsApp",
             "com.facebook.Messenger": "Messenger", "com.toyopagroup.picaboo": "Snapchat",
             "ph.telegra.Telegraph": "Telegram", "org.whispersystems.signal": "Signal",
             "com.hammerandchisel.discord": "Discord"}

ANSWERS = """
SELECT f.notification_id, f.should_interrupt, d.notification_id IS NOT NULL, d.final, d.rule, d.ai, s.sentence,
       f.answered_at
FROM feedback f
JOIN sessions s ON s.id = f.session_id
JOIN notifications n ON n.id = f.notification_id
LEFT JOIN decisions d ON d.notification_id = f.notification_id AND d.session_id = f.session_id
WHERE d.notification_id IS NOT NULL
   OR (n.received_at >= s.started_at AND n.received_at < MIN(COALESCE(s.ended_at, s.planned_end), s.planned_end))
ORDER BY f.answered_at DESC, f.notification_id DESC LIMIT ?
"""


@dataclass(frozen=True)
class Answer:
    nid: int
    should: bool
    decided: bool  # a decision row exists for this message in that session
    popped: bool  # it interrupted you
    rule: str
    ai: str  # "yes"/"no" when the AI judged it, otherwise not judged
    goal: str
    answered_at: str

    @property
    def judged(self) -> bool:
        return self.ai in (AI_YES, AI_NO)

    @property
    def ai_wrong(self) -> bool:
        return self.judged and self.should != (self.ai == AI_YES)


def describe(note: Notification) -> tuple[str, str, str]:
    """Sender, group chat ("" for private) and friendly app name, as the AI sees them."""
    chat = note.subtitle if note.app == TEXTS_APP else ""
    return person_of(note), chat, APP_NAMES.get(note.app) or friendly_app(note.app)


class Lessons:
    def __init__(self, store: Store):
        self.store = store
        SessionStore(store.db), DecisionStore(store.db)  # make sure their tables exist

    def _answers(self) -> tuple[list[Answer], dict]:
        rows = self.store.db.execute(ANSWERS, (SCAN_LIMIT,)).fetchall()
        answers = [Answer(nid, bool(should), bool(decided), bool(final), rule or "", ai or "", goal or "", at)
                   for nid, should, decided, final, rule, ai, goal, at in rows]
        return answers, self.store.by_ids(a.nid for a in answers)

    def recent(self) -> tuple[PastDecision, ...]:
        """Examples for the AI, newest first. Your latest answer always wins: for the same message
        only the newest label is kept, and each person's newest answer is always among theirs."""
        answers, items = self._answers()
        fresh: dict[tuple[str, str], tuple[Answer, PastDecision]] = {}
        for answer in answers:  # newest first, so the first label seen for a message is the latest
            if answer.nid not in items or answer.rule:
                continue
            note = items[answer.nid].notification
            if not answer.decided and not may_ask_ai(note):
                continue
            lesson = _lesson(note, answer)
            fresh.setdefault((name_key(lesson.sender), lesson.message), (answer, lesson))
        pairs = list(fresh.values())
        chosen = _pick(pairs)
        chosen = _keep_newest_per_sender(chosen, pairs)
        chosen.sort(key=lambda pair: pair[0].answered_at, reverse=True)
        return tuple(lesson for _, lesson in chosen)

    def always_suggestion(self, always: AlwaysList, declined: Iterable[str]) -> tuple[str, int] | None:
        """The person whose held messages you most often said should have interrupted, if often enough
        and more often than you said the opposite about them."""
        answers, items = self._answers()
        yes, no, names = Counter(), Counter(), {}
        for answer in answers:
            if answer.rule or answer.nid not in items:
                continue
            name = " ".join(person_of(items[answer.nid].notification).split())
            key = name_key(name)
            if not key:
                continue
            names.setdefault(key, name)
            if answer.should and not answer.popped:
                yes[key] += 1
            elif not answer.should:
                no[key] += 1
        skip = {name_key(name) for name in declined}
        for key, count in yes.most_common():
            if count < SUGGEST_AFTER:
                return None
            if count > no[key] and names[key] not in always and key not in skip:
                return names[key], count
        return None


Pair = tuple[Answer, PastDecision]


def _pick(pairs: list[Pair]) -> list[Pair]:
    """The AI's mistakes, then messages it never judged (up to 15), then a few it got right (up to 5),
    newest first in each group and at most PER_SENDER per person."""
    wrong = [p for p in pairs if p[0].ai_wrong]
    unjudged = [p for p in pairs if not p[0].judged]
    right = [p for p in pairs if p[0].judged and not p[0].ai_wrong]
    chosen: list[Pair] = []
    per_sender: Counter = Counter()
    for group, cap in ((wrong + unjudged, MAX_CORRECTIONS), (right, MAX_CONFIRMATIONS)):
        taken = 0
        for pair in group:
            sender = name_key(pair[1].sender)
            if taken < cap and per_sender[sender] < PER_SENDER:
                chosen.append(pair)
                per_sender[sender] += 1
                taken += 1
    return chosen


def _keep_newest_per_sender(chosen: list[Pair], pairs: list[Pair]) -> list[Pair]:
    """If a person's newest answer missed out (e.g. older mistakes took their slots), it replaces
    their oldest chosen example, so a change of mind is never hidden."""
    result = list(chosen)
    newest: dict[str, Pair] = {}
    for pair in pairs:  # newest first
        newest.setdefault(name_key(pair[1].sender), pair)
    for sender, pair in newest.items():
        mine = [p for p in result if name_key(p[1].sender) == sender]
        if mine and pair not in result:
            result.remove(min(mine, key=lambda p: p[0].answered_at))
            result.append(pair)
    return result


def _lesson(note: Notification, answer: Answer) -> PastDecision:
    sender, chat, app = describe(note)
    return PastDecision(sender=sender, chat=chat, app=app, message=note.message,
                        should_interrupt=answer.should, goal=answer.goal)

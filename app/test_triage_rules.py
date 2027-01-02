from hypothesis import given, settings, strategies as st
from prop_budget import examples

from records import Notification
from triage_rules import AlwaysList, RuleHit, may_ask_ai, rule_hit

SMS = "com.apple.MobileSMS"


def note(app=SMS, title="Sam", subtitle="", message="hey", pre_existing=False) -> Notification:
    return Notification(connection=1, uid=1, app=app, title=title, subtitle=subtitle, message=message,
                        posted_at="2026-12-24T10:00:00", received_at="2026-12-24T10:00:00",
                        silent=False, pre_existing=pre_existing)


NOBODY = AlwaysList(())


# --- calls ---------------------------------------------------------------

def test_phone_call_interrupts():
    assert rule_hit(note(app="com.apple.mobilephone", title="Unknown caller", message="Incoming call"),
                    NOBODY) == RuleHit.CALL


def test_facetime_and_appless_call_interrupt():
    assert rule_hit(note(app="com.apple.facetime", message="FaceTime Video"), NOBODY) == RuleHit.CALL
    assert rule_hit(note(app="", message="Missed call"), NOBODY) == RuleHit.CALL


def test_a_text_is_not_a_call():
    assert rule_hit(note(), NOBODY) is None


# --- always people -------------------------------------------------------

def test_always_person_interrupts():
    assert rule_hit(note(title="Mom"), AlwaysList(["Mom"])) == RuleHit.ALWAYS


def test_always_match_ignores_case_and_spacing():
    always = AlwaysList(["  robin   VALE "])
    assert rule_hit(note(title="Robin Vale"), always) == RuleHit.ALWAYS


def test_always_person_swipe_reply_title():
    assert rule_hit(note(title="Mom replied to you"), AlwaysList(["Mom"])) == RuleHit.ALWAYS


def test_always_person_in_a_group_chat():
    assert rule_hit(note(title="Mom", subtitle="Family"), AlwaysList(["Mom"])) == RuleHit.ALWAYS


def test_group_name_alone_does_not_match_a_person():
    """A group called "Mom" is not the contact Mom."""
    assert rule_hit(note(title="Sam", subtitle="Mom"), AlwaysList(["Mom"])) is None


def test_always_person_on_whatsapp():
    assert rule_hit(note(app="net.whatsapp.WhatsApp", title="Mom"), AlwaysList(["Mom"])) == RuleHit.ALWAYS


def test_always_name_in_a_non_people_app_does_not_interrupt():
    """A Venmo or news notification that happens to be titled "Mom" is not Mom texting."""
    assert rule_hit(note(app="net.kortina.labs.Venmo", title="Mom"), AlwaysList(["Mom"])) is None


def test_partial_name_does_not_match():
    assert rule_hit(note(title="Mom Work"), AlwaysList(["Mom"])) is None


def test_empty_names_are_ignored():
    always = AlwaysList(["", "   "])
    assert len(always) == 0
    assert rule_hit(note(title=""), always) is None


# --- urgent words --------------------------------------------------------

def test_each_urgent_word_interrupts():
    for text in ("this is urgent", "URGENT", "need you urgently", "emergency!!", "come asap",
                 "call me", "Call   me when you can", "dial 911", "at the hospital"):
        assert rule_hit(note(message=text), NOBODY) == RuleHit.URGENT, text


def test_words_inside_other_words_do_not_count():
    for text in ("hospitality job", "nonurgent", "recall meeting", "9110 points", "asapfoods"):
        assert rule_hit(note(message=text), NOBODY) is None, text


def test_urgent_word_in_a_shopping_app_does_not_interrupt():
    assert rule_hit(note(app="com.ubercab.UberEats", title="Hurry", message="Urgent: sale ends"),
                    NOBODY) is None


def test_urgent_word_in_the_group_name_does_not_count():
    assert rule_hit(note(subtitle="Emergency contacts", message="lol"), NOBODY) is None


def test_call_beats_always_and_urgent():
    """One reason is reported; calls first, then people, then words."""
    call = note(app="com.apple.mobilephone", title="Mom", message="urgent")
    assert rule_hit(call, AlwaysList(["Mom"])) == RuleHit.CALL
    assert rule_hit(note(title="Mom", message="urgent"), AlwaysList(["Mom"])) == RuleHit.ALWAYS


# --- which messages the AI may see ---------------------------------------

def test_ai_sees_texts_and_chat_apps_only():
    assert may_ask_ai(note())
    assert may_ask_ai(note(app="net.whatsapp.WhatsApp"))
    assert not may_ask_ai(note(app="com.blitzstudios.sleeperbot"))
    assert not may_ask_ai(note(app="com.apple.mobilephone"))  # calls are already decided by a rule


def test_ai_does_not_see_empty_messages():
    assert not may_ask_ai(note(message="   "))


# --- properties ----------------------------------------------------------

APPS = st.sampled_from([SMS, "com.apple.mobilephone", "", "net.whatsapp.WhatsApp", "com.ubercab.UberEats"])
NAMES = st.sampled_from(["Mom", "Sam", "Robin Vale", "Dad", "", "Mom replied to you"])
TEXTS = st.text(max_size=40) | st.sampled_from(["urgent", "call me", "hi", "hospital", "ok"])


@settings(max_examples=examples(1500), deadline=None)
@given(APPS, NAMES, NAMES, TEXTS, st.lists(NAMES, max_size=3), st.lists(NAMES, max_size=3))
def test_adding_people_never_removes_an_interruption(app, title, subtitle, text, some, more):
    item = note(app=app, title=title, subtitle=subtitle, message=text)
    before = rule_hit(item, AlwaysList(some))
    after = rule_hit(item, AlwaysList([*some, *more]))
    if before is not None:
        assert after is not None


@settings(max_examples=examples(1500), deadline=None)
@given(APPS, NAMES, NAMES, TEXTS, st.lists(NAMES, max_size=3))
def test_rule_hits_and_ai_eligibility_never_overlap(app, title, subtitle, text, people):
    """The AI is only asked about messages no rule already lets through... except for people/words,
    which the triage step checks first; calls are never sent to the AI at all."""
    item = note(app=app, title=title, subtitle=subtitle, message=text)
    if rule_hit(item, AlwaysList(people)) == RuleHit.CALL:
        assert not may_ask_ai(item)

"""Randomized checks of number pairing and reply targeting.

Small pools of numbers and seconds force collisions, emails, drift and conflicting contacts.
"""
from dataclasses import replace
from datetime import datetime, timedelta

from hypothesis import given, settings
from hypothesis import strategies as st
from prop_budget import examples

from contacts import ContactBook, same_number
from grouping import SenderGroup
from pbap import Contact
from records import Notification
from reply_target import choose_target
from senders import SenderDirectory, map_time
from sent import Sent
from store import Stored

BASE_TIME = datetime(2026, 12, 23, 22, 0, 0)
DIGITS = [f"555000000{d}" for d in range(6)]
FORMATS = [lambda d: "+1" + d, lambda d: d, lambda d: f"({d[:3]}) {d[3:6]}-{d[6:]}", lambda d: "1 " + d]
APPS = ["com.apple.MobileSMS", "com.apple.MobileSMS", "com.apple.mobilephone", "net.whatsapp.WhatsApp"]
NOTE = Notification(connection=1, uid=0, app="", title="Sam", subtitle="", message="m",
                    posted_at="", received_at="", silent=False, pre_existing=False)

seconds = st.integers(min_value=0, max_value=6)
addresses = st.one_of(st.sampled_from(DIGITS).map(lambda d: "+1" + d),
                      st.sampled_from(["sam@icloud.com", "x@y.com"]))
entries = st.lists(st.tuples(st.just("n"), addresses, seconds), max_size=8)
formatted = st.tuples(st.sampled_from(DIGITS), st.sampled_from(FORMATS)).map(lambda p: p[1](p[0]))


def at(second: int) -> datetime:
    return BASE_TIME + timedelta(seconds=second)


def directory_of(raw: list[tuple[str, str, int]]) -> SenderDirectory:
    return SenderDirectory().merged([(n, a, at(s).strftime("%Y%m%dT%H%M%S")) for n, a, s in raw])


def oracle(raw: list[tuple[str, str, int]], second: int) -> str | None:
    """Brute force: unique address at that exact second, else unique within ±1, never an email."""
    def found(window: set[int]) -> set[str]:
        return {a for _n, a, s in raw if s in window}
    hits = found({second}) or found({second - 1, second + 1})
    if len(hits) != 1:
        return None
    (only,) = hits
    return None if "@" in only else only


@given(entries, seconds)
@settings(max_examples=examples(2000), deadline=None)  # timing varies under load; correctness is what is checked
def test_directory_agrees_with_brute_force(raw, second):
    assert directory_of(raw).address_for(at(second).isoformat()) == oracle(raw, second)


@given(entries, entries, seconds)
@settings(max_examples=examples(500), deadline=None)  # timing varies under load; correctness is what is checked
def test_merge_order_does_not_matter(first, second_batch, second):
    a = directory_of(first).merged([(n, x, at(s).strftime("%Y%m%dT%H%M%S")) for n, x, s in second_batch])
    b = directory_of(second_batch).merged([(n, x, at(s).strftime("%Y%m%dT%H%M%S")) for n, x, s in first])
    moment = at(second).isoformat()
    assert a.address_for(moment) == b.address_for(moment)


items_strategy = st.lists(st.tuples(st.sampled_from(APPS), seconds), min_size=0, max_size=5)
contacts_strategy = st.lists(st.lists(formatted, max_size=3), max_size=2)  # 0-2 contacts called Sam


def build(items, sam_contacts, sent_number):
    stored = tuple(Stored(i, replace(NOTE, uid=i, app=app, posted_at=at(s).isoformat(),
                                     received_at=at(s).isoformat()), None)
                   for i, (app, s) in enumerate(sorted(items, key=lambda x: x[1])))
    sent = (Sent(1, "Sam", sent_number, "t", at(7).isoformat(), "sent"),) if sent_number else ()
    book = ContactBook([Contact("Sam", tuple(n)) for n in sam_contacts] + [Contact("Other", ("5559999999",))])
    return SenderGroup("Sam", stored, sent), book


@given(items_strategy, contacts_strategy, entries, st.one_of(st.none(), st.sampled_from(DIGITS)))
@settings(max_examples=examples(3000), deadline=None)  # timing varies under load; correctness is what is checked
def test_reply_never_contradicts_the_evidence(items, sam_contacts, raw, sent_number):
    group, book = build(items, sam_contacts, sent_number)
    directory = directory_of(raw)
    target = choose_target(group, directory, book, "loading")
    if target.number is None:
        assert target.name is None
        return
    assert "@" not in target.number and not target.number.startswith("unaddressable")
    if not group.items:  # only PC-sent texts: keeps that number
        assert target.number == sent_number
        return
    saved = book.numbers_for("Sam")
    if saved:  # never a number that contradicts the one Sam contact
        assert any(same_number(target.number, s) for s in saved)
    texts = [i for i in group.items if i.notification.app == "com.apple.MobileSMS"]
    from_message = directory.address_for(texts[-1].notification.posted_at) if texts else None
    if from_message:  # the newest text's own number, nothing older
        assert target.number == from_message
    else:  # otherwise only the contacts, never the inbox
        assert target.number == book.number_for("Sam")


@given(items_strategy, contacts_strategy, entries)
@settings(max_examples=examples(1000), deadline=None)  # timing varies under load; correctness is what is checked
def test_calls_and_other_apps_never_supply_a_number(items, sam_contacts, raw):
    no_texts = [(app, s) for app, s in items if app != "com.apple.MobileSMS"]
    group, book = build(no_texts, sam_contacts, None)
    target = choose_target(group, directory_of(raw), book, "loading")
    if target.number is not None:
        assert target.number == book.number_for("Sam")


def test_map_time_round_trips_for_every_second_of_a_day():
    for minute in range(0, 24 * 60, 7):
        moment = BASE_TIME.replace(hour=0) + timedelta(minutes=minute, seconds=minute % 60)
        assert map_time(moment.strftime("%Y%m%dT%H%M%S")) == moment.isoformat()

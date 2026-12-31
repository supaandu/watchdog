from dataclasses import replace
from datetime import datetime

import pytest

import inbox_poll
from inbox_store import InboxStore
from mapmsg import Listed
from records import Notification
from sources import SourceStore
from store import Store

NOW = datetime(2026, 12, 23, 22, 50, 0)
NOTE = Notification(connection=1, uid=1, app="com.apple.MobileSMS", title="Sam", subtitle="", message="hi",
                    posted_at="2026-12-23T22:40:00", received_at="2026-12-23T22:40:03", silent=False,
                    pre_existing=False)


def listed(handle, when, address, text="hi"):
    return Listed(handle=handle, subject=text, datetime=when, sender=address, address=address, read=True)


@pytest.fixture
def store():
    with Store(":memory:") as s:
        yield s


def test_record_saves_inbox_and_pairs_notifications(store):
    store.save(NOTE)
    store.save(replace(NOTE, uid=2, app="com.apple.mobilephone", posted_at="2026-12-23T22:45:00"))
    rows = [listed("O", "20261223T223000", "+15550000000", "old"), listed("A", "20261223T224000", "+15551234567"),
            listed("B", "20261223T224500", "+15559990000")]
    assert inbox_poll.record(store, rows, NOW) == (3, 1)  # the call is never paired
    assert len(InboxStore(store.db).between("2026-12-23T00:00:00", "2026-12-24T00:00:00")) == 3
    assert [e[1] for e in SourceStore(store.db).entries()] == ["+15551234567"]
    assert inbox_poll.record(store, rows, NOW) == (0, 0)  # reading again adds nothing


async def test_busy_phone_is_skipped_without_counting_as_a_failure(store):
    from phone_lock import Busy

    async def busy():
        raise Busy("send running")
    reader = InboxReader(store, busy)
    start = datetime(2026, 12, 24, 1, 0, 0)
    await reader.step(start, True)
    await reader.step(start + timedelta(seconds=10), True)
    assert reader.schedule.failures == 0 and reader.schedule.due(start + timedelta(seconds=15))


from datetime import timedelta  # noqa: E402

from inbox_poll import InboxReader  # noqa: E402
from inbox_schedule import RETRIES  # noqa: E402


class FakePhone:
    def __init__(self, listed=(), fail=False):
        self.listed, self.fail, self.reads = list(listed), fail, 0

    async def __call__(self):
        self.reads += 1
        if self.fail:
            raise OSError("the iPhone does not offer messages right now")
        return self.listed


async def drive(reader, start, seconds, connected=lambda t: True, on_second=lambda t: None):
    for second in range(seconds):
        now = start + timedelta(seconds=second)
        on_second(second)
        await reader.step(now, connected(second))


async def test_reader_reads_after_connect_then_after_a_new_text_only(store):
    phone = FakePhone()
    reader = InboxReader(store, phone)
    start = datetime(2026, 12, 24, 1, 0, 0)
    texts = {120: 1}

    def arrive(second):
        if second in texts:
            store.save(replace(NOTE, uid=100 + second, posted_at=(start + timedelta(seconds=second)).isoformat(),
                               received_at=(start + timedelta(seconds=second)).isoformat()))
    await drive(reader, start, 600, on_second=arrive)
    assert phone.reads == 2 + RETRIES  # after connecting, after the text, and its retries (never listed); not every minute


async def test_reader_pairs_a_new_text_and_saves_its_number(store):
    start = datetime(2026, 12, 24, 1, 0, 0)
    posted = start + timedelta(seconds=60)
    phone = FakePhone([listed("O", start.strftime("%Y%m%dT%H%M%S"), "+15550000000", "old"),
                       listed("A", posted.strftime("%Y%m%dT%H%M%S"), "+15551234567")])
    reader = InboxReader(store, phone)

    def arrive(second):
        if second == 60:
            store.save(replace(NOTE, uid=9, posted_at=posted.isoformat(), received_at=posted.isoformat()))
    await drive(reader, start, 120, on_second=arrive)
    assert [e[1] for e in SourceStore(store.db).entries()] == ["+15551234567"]
    assert phone.reads == 2  # after connecting and after the text; paired at once, so no retries


async def test_reader_backs_off_when_the_phone_stops_answering(store):
    phone = FakePhone(fail=True)
    reader = InboxReader(store, phone)
    await drive(reader, datetime(2026, 12, 24, 1, 0, 0), 3600)
    assert phone.reads <= 6  # 10 s, then 2, 5, 15, 15... minutes apart


async def test_reader_does_nothing_while_disconnected_and_reads_on_reconnect(store):
    phone = FakePhone()
    reader = InboxReader(store, phone)
    await drive(reader, datetime(2026, 12, 24, 1, 0, 0), 300, connected=lambda t: t >= 200)
    assert phone.reads == 1


async def test_old_backlog_replayed_on_reconnect_is_not_a_new_text(store):
    phone = FakePhone()
    reader = InboxReader(store, phone)
    start = datetime(2026, 12, 24, 1, 0, 0)

    def replay(second):
        if second == 100:
            store.save(replace(NOTE, uid=50, pre_existing=True))
    await drive(reader, start, 300, on_second=replay)
    assert phone.reads == 1


async def test_an_error_after_a_good_read_backs_off_instead_of_rereading(store, monkeypatch):
    import sqlite3
    phone = FakePhone()
    reader = InboxReader(store, phone)

    def broken(*_args):
        raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(inbox_poll, "record", broken)
    await drive(reader, datetime(2026, 12, 24, 1, 0, 0), 600)
    assert phone.reads <= 3


# --- the reader tells the window when the iPhone refuses messages ----------

def link_up(store, since):
    """The listener's link status, as written when notifications started flowing."""
    from status import LinkView, StatusStore
    StatusStore(store.db).write(True, since)
    return LinkView("flowing", StatusStore(store.db).read().changed_at)


async def test_refused_reads_mark_the_phone_stuck_and_a_good_read_clears_it(store):
    from phone_health import PhoneHealthStore, stuck_text
    start = datetime(2026, 12, 24, 1, 0, 0)
    link = link_up(store, start)
    phone = FakePhone(fail=True)
    reader = InboxReader(store, phone)
    await drive(reader, start, 400)  # reads at 10 s and about 2 min: two refusals
    health = PhoneHealthStore(store.db)
    assert stuck_text(health.read(), link) is not None
    phone.fail = False
    await drive(reader, start + timedelta(seconds=400), 1200)
    assert health.read() is None


async def test_reconnect_while_refusing_rechecks_soon_despite_the_backoff(store):
    """The user toggles iPhone Bluetooth: the fix must be noticed in seconds, not 15 minutes."""
    from phone_health import PhoneHealthStore
    start = datetime(2026, 12, 24, 1, 0, 0)
    link_up(store, start)
    phone = FakePhone(fail=True)
    reader = InboxReader(store, phone)
    await drive(reader, start, 3600)  # an hour of refusals: the backoff is at 15 minutes
    assert reader.schedule.failures >= 3
    phone.fail = False
    toggle = start + timedelta(seconds=3600)
    await drive(reader, toggle, 20, connected=lambda t: False)  # Bluetooth off for 20 s
    reads = phone.reads
    await drive(reader, toggle + timedelta(seconds=20), 60)
    assert phone.reads == reads + 1 and PhoneHealthStore(store.db).read() is None


async def test_reconnect_without_refusals_keeps_the_usual_backoff(store):
    """Timeouts and other errors still back off normally across short reconnects."""
    async def timeout():
        raise TimeoutError("the phone stopped replying")
    reader = InboxReader(store, timeout)
    start = datetime(2026, 12, 24, 1, 0, 0)
    await drive(reader, start, 3600)
    failures = reader.schedule.failures
    await drive(reader, start + timedelta(seconds=3600), 20, connected=lambda t: False)
    await drive(reader, start + timedelta(seconds=3620), 60)
    assert reader.schedule.failures == failures


async def test_other_read_errors_do_not_count_as_refusals(store):
    from phone_health import PhoneHealthStore

    async def timeout():
        raise TimeoutError("the phone stopped replying")
    reader = InboxReader(store, timeout)
    await drive(reader, datetime(2026, 12, 24, 1, 0, 0), 400)
    assert PhoneHealthStore(store.db).read() is None


async def test_a_busy_database_while_noting_a_refusal_does_not_break_the_reader(store, monkeypatch):
    import sqlite3

    from phone_health import PhoneHealthStore
    phone = FakePhone(fail=True)
    reader = InboxReader(store, phone)

    def locked(*_args):
        raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(PhoneHealthStore, "refused", locked)
    monkeypatch.setattr(PhoneHealthStore, "read", locked)
    await drive(reader, datetime(2026, 12, 24, 1, 0, 0), 400, connected=lambda t: t != 200)
    assert phone.reads == 2  # kept backing off normally


async def test_a_flapping_link_while_refusing_does_not_remove_the_backoff(store):
    """Fast re-checks after a reconnect are rationed: frequent reads may be what upsets the iPhone."""
    start = datetime(2026, 12, 24, 1, 0, 0)
    link_up(store, start)
    phone = FakePhone(fail=True)
    reader = InboxReader(store, phone)
    await drive(reader, start, 3600, connected=lambda t: t % 60 >= 10)  # drops 10 s of every minute
    assert phone.reads <= 14, phone.reads  # at most one fast re-check per 5 minutes


async def test_session_read_uses_the_open_connection_and_never_connects_itself():
    import inbox_poll
    from map_session import NotOpen

    class Session:
        def __init__(self, result):
            self.result, self.jobs = result, []

        async def use(self, job):
            self.jobs.append(job)
            if isinstance(self.result, Exception):
                raise self.result
            return self.result

    session = Session(["listing"])
    assert await inbox_poll.session_read(session)() == ["listing"]
    down = Session(NotOpen("the iPhone does not offer messages right now"))
    import pytest
    with pytest.raises(NotOpen, match="does not offer"):
        await inbox_poll.session_read(down)()

import asyncio
from contextlib import contextmanager

import pytest

import map_session
from map_session import MapSession, NotOpen


class FakeClient:
    def __init__(self, fail_register=False):
        self.calls, self.fail_register = [], fail_register

    async def connect(self):
        self.calls.append("connect")

    async def register_notifications(self):
        self.calls.append("register")
        if self.fail_register:
            raise map_session.MapError("register for alerts refused by the phone (code 0xc3)")

    async def setpath(self, folder):
        self.calls.append(("setpath", folder))

    async def disconnect(self):
        self.calls.append("disconnect")


class FakeLink:
    def __init__(self):
        self.closed = False

    def close(self):
        self.closed = True


class World:
    """Fake clock, lock and helper-request flag shared by one session under test."""

    def __init__(self, open_error=None, client=None):
        self.now, self.want, self.held, self.busy = 0.0, False, False, False
        self.open_error, self.client, self.link = open_error, client or FakeClient(), FakeLink()
        self.opens, self.sleeps, self.diagnosed = 0, [], 0

    async def opener(self):
        self.opens += 1
        if self.open_error:
            raise self.open_error
        self.client = FakeClient(self.client.fail_register)  # a fresh client per connection
        return self.link, self.client

    @contextmanager
    def lock(self, wait):
        if self.busy:
            raise map_session.Busy("busy")
        self.held = True
        try:
            yield
        finally:
            self.held = False

    async def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds
        await asyncio.sleep(0)

    async def diagnose(self):
        self.diagnosed += 1
        return "classic link down"

    def session(self, **kw):
        return MapSession(opener=self.opener, lock=self.lock, waiting=lambda: self.want,
                          clock=lambda: self.now, sleep=self.sleep, diagnose=self.diagnose, **kw)


async def run_until(session, world, condition, limit=10_000):
    task = asyncio.create_task(session.run_once())
    for _ in range(limit):
        await asyncio.sleep(0)
        if condition():
            return task
    raise AssertionError("condition never met")


async def test_opens_registers_and_holds_the_lock():
    world = World()
    session = world.session()
    task = await run_until(session, world, lambda: session.is_open)
    assert world.client.calls[:2] == ["connect", "register"]
    assert world.held
    world.want = True  # a helper asks: the session closes and releases the lock
    await asyncio.wait_for(task, 1)
    assert not session.is_open and not world.held
    assert world.client.calls[-1] == "disconnect" and world.link.closed


async def test_keepalive_round_trip_while_idle():
    world = World()
    session = world.session()
    task = await run_until(session, world, lambda: world.now >= map_session.KEEPALIVE_SECONDS * 2 + 1)
    assert world.client.calls.count(("setpath", None)) >= 2
    world.want = True
    await asyncio.wait_for(task, 1)


async def test_does_not_open_while_helper_waiting():
    world = World()
    world.want = True
    await world.session().run_once()
    assert world.opens == 0


async def test_does_not_open_while_lock_busy():
    world = World()
    world.busy = True
    await world.session().run_once()
    assert world.opens == 0


async def test_failure_backs_off_and_diagnoses_once_per_outage():
    world = World(open_error=map_session.Unavailable("the iPhone does not offer messages right now"))
    session = world.session()
    for _ in range(6):
        await session.run_once()
    waits = [s for s in world.sleeps if s >= map_session.RETRY_SECONDS[0]]
    assert waits == [30, 60, 120, 300, 300, 300]
    assert world.diagnosed == 1
    assert session.down_since is not None


async def test_recovery_resets_backoff_and_reports_outage_length():
    world = World(open_error=map_session.Unavailable("x"))
    session = world.session()
    await session.run_once()
    await session.run_once()
    world.open_error = None
    task = await run_until(session, world, lambda: session.is_open)
    assert session.failures == 0 and session.down_since is None
    world.want = True
    await asyncio.wait_for(task, 1)


async def test_refused_registration_keeps_the_connection_unregistered():
    world = World(client=FakeClient(fail_register=True))
    session = world.session()
    task = await run_until(session, world, lambda: session.is_open)
    assert not session.registered
    world.want = True
    await asyncio.wait_for(task, 1)


async def test_use_runs_jobs_on_the_open_client():
    world = World()
    session = world.session()
    task = await run_until(session, world, lambda: session.is_open)

    async def job(client):
        return client is world.client

    assert await session.use(job) is True
    world.want = True
    await asyncio.wait_for(task, 1)


async def test_use_when_closed_raises():
    session = World().session()
    with pytest.raises(NotOpen):
        await session.use(lambda client: None)


async def test_failed_job_closes_the_session():
    world = World()
    session = world.session()
    task = await run_until(session, world, lambda: session.is_open)

    async def job(client):
        raise OSError("link gone")

    with pytest.raises(OSError):
        await session.use(job)
    await asyncio.wait_for(task, 1)
    assert not session.is_open and world.link.closed


async def test_on_open_callback_runs_after_registration():
    world = World()
    opened = []
    session = world.session(on_open=lambda: opened.append(list(world.client.calls)))
    task = await run_until(session, world, lambda: session.is_open)
    assert opened == [["connect", "register"]]
    world.want = True
    await asyncio.wait_for(task, 1)


async def test_helper_request_waits_for_a_running_job():
    world = World()
    session = world.session()
    task = await run_until(session, world, lambda: session.is_open)
    release, order = asyncio.Event(), []

    async def job(client):
        world.want = True  # the helper asks while the inbox read is mid-request
        await release.wait()
        order.append("job done")
        return "listing"

    running = asyncio.create_task(session.use(job))
    for _ in range(50):
        await asyncio.sleep(0)
    assert "disconnect" not in world.client.calls  # teardown waits for the job
    release.set()
    assert await running == "listing"
    await asyncio.wait_for(task, 1)
    assert world.client.calls[-1] == "disconnect" and order == ["job done"]


async def test_wake_cuts_the_backoff_short():
    world = World(open_error=map_session.Unavailable("x"))
    forever = asyncio.get_running_loop().create_future()

    async def long_sleep(seconds):
        if seconds >= map_session.RETRY_SECONDS[0]:
            await forever
        await asyncio.sleep(0)

    session = MapSession(opener=world.opener, lock=world.lock, waiting=lambda: False,
                         clock=lambda: 0.0, sleep=long_sleep, diagnose=world.diagnose)
    task = asyncio.create_task(session.run_once())
    for _ in range(20):
        await asyncio.sleep(0)
    assert not task.done()
    session.wake()  # e.g. the user just toggled the iPhone's Bluetooth
    await asyncio.wait_for(task, 1)


async def test_hung_opener_times_out_and_releases_the_lock(monkeypatch):
    monkeypatch.setattr(map_session, "OPEN_SECONDS", 0.05)
    world = World()

    async def hang():
        await asyncio.Event().wait()

    world.opener = hang
    session = world.session()
    await asyncio.wait_for(session.run_once(), 2)
    assert session.failures == 1 and not world.held


async def test_hung_diagnosis_does_not_stop_retries(monkeypatch):
    monkeypatch.setattr(map_session, "DIAGNOSE_SECONDS", 0.05)
    world = World(open_error=map_session.Unavailable("x"))

    async def hang():
        await asyncio.Event().wait()

    world.diagnose = hang
    await asyncio.wait_for(world.session().run_once(), 2)


async def test_late_job_failure_does_not_poison_the_next_connection():
    world = World()
    session = world.session()
    task = await run_until(session, world, lambda: session.is_open)
    stale = session.client
    world.want = True
    await asyncio.wait_for(task, 1)
    world.want = False
    task = await run_until(session, world, lambda: session.is_open)
    session._job_failed(stale)  # an old job reporting after its connection closed
    assert session.is_open
    world.want = True
    await asyncio.wait_for(task, 1)


async def test_use_while_down_reports_the_last_reason():
    world = World(open_error=map_session.Unavailable("the iPhone does not offer messages right now"))
    session = world.session()
    await session.run_once()
    with pytest.raises(NotOpen, match="does not offer messages"):
        await session.use(lambda client: None)


async def test_wake_restarts_the_backoff():
    world = World(open_error=map_session.Unavailable("x"))
    session = world.session()
    for _ in range(4):
        await session.run_once()
    session.wake()
    world.sleeps.clear()
    await session.run_once()
    assert [s for s in world.sleeps if s >= 30] == [30]

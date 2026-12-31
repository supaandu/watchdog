"""The listener's one long-lived message connection to the iPhone.

Apple's accessory rules ask a message client to register for new-message alerts right after
connecting, and iOS forgets that registration when the connection closes. Connecting for every
job and never registering looked, to the iPhone, like an incomplete car kit, and the phone's
classic Bluetooth link kept dropping for hours. So the listener keeps one connection open,
registered, and lightly used (a tiny request every few minutes).

The window's helper still connects for its own jobs (sends, contacts): it asks with
phone_lock.requesting_phone(), and this session closes and releases the lock until it is done.
"""
import asyncio
import logging
import time
from collections.abc import Awaitable, Callable

from bt_link import MAP_MAS, STEP_SECONDS, BluetoothLink, Unavailable, find_one
from map_client import MapClient, MapError
from phone_lock import Busy, helper_waiting, phone_lock

KEEPALIVE_SECONDS = 240  # well under the idle time after which links are usually dropped
CHECK_SECONDS = 0.5  # how quickly a waiting helper gets the phone
RETRY_SECONDS = (30, 60, 120, 300)
JOB_SECONDS = 30
OPEN_SECONDS = 90  # lookups retry a few times; a stalled Windows call must not hold the lock forever
DIAGNOSE_SECONDS = 30
log = logging.getLogger("watchdog.messages")

__all__ = ["MapSession", "NotOpen", "Busy", "MapError", "Unavailable"]


class NotOpen(Exception):
    pass


async def open_client():
    service = await find_one(MAP_MAS, "messages")
    link = await BluetoothLink.open(service, step_timeout=STEP_SECONDS)
    return link, MapClient(link)


async def _no_diagnosis() -> str:
    return ""


class MapSession:
    def __init__(self, opener=open_client, lock=phone_lock, waiting: Callable[[], bool] = helper_waiting,
                 clock: Callable[[], float] = time.monotonic, sleep=asyncio.sleep,
                 diagnose: Callable[[], Awaitable[str]] = _no_diagnosis,
                 on_open: Callable[[], None] | None = None):
        self.opener, self.lock, self.waiting = opener, lock, waiting
        self.clock, self.sleep, self.diagnose, self.on_open = clock, sleep, diagnose, on_open
        self.client: MapClient | None = None
        self.busy = asyncio.Lock()
        self.broken = False
        self.registered = False
        self.failures = 0
        self.down_since: float | None = None
        self.last_error = "the message connection is not open yet"
        self.woken = asyncio.Event()  # a Bluetooth connection change: retry or check now
        self.check_now = False

    @property
    def is_open(self) -> bool:
        return self.client is not None and not self.broken

    async def run_once(self) -> None:
        """One connection lifetime: open, register, hold until a helper asks or the link fails."""
        if self.waiting():
            await self.sleep(1)
            return
        try:
            with self.lock(0):
                await self._connected()
        except Busy:
            await self.sleep(1)
        except asyncio.CancelledError:
            raise
        except Exception as error:  # the phone not offering messages, refusals, timeouts
            await self._failed(error)

    def wake(self) -> None:
        """The Bluetooth connection changed: retry at once if down, check the link if open."""
        self.check_now = True
        self.failures = 0  # a fresh link starts the backoff again
        self.woken.set()

    async def _connected(self) -> None:
        link, client = await asyncio.wait_for(self.opener(), OPEN_SECONDS)
        connected = False
        try:
            await asyncio.wait_for(client.connect(), STEP_SECONDS)
            connected = True
            registered = await self._register(client)
            self._opened(client, registered)
            await self._hold(client)
        finally:
            async with self.busy:  # never close under a running job
                self.client, self.broken, self.registered = None, False, False
                if connected:
                    try:
                        await asyncio.wait_for(client.disconnect(), STEP_SECONDS)
                    except Exception:  # closing anyway; a failed goodbye changes nothing
                        pass
                link.close()

    async def _register(self, client: MapClient) -> bool:
        """Registration is what Apple asks for, but a refusal must not cost us the connection."""
        try:
            await asyncio.wait_for(client.register_notifications(), STEP_SECONDS)
            return True
        except MapError as error:
            log.warning("message connection open but alerts not registered: %s", error)
            return False

    def _opened(self, client: MapClient, registered: bool) -> None:
        if self.down_since is not None:
            log.info("message connection back after %.0f min", (self.clock() - self.down_since) / 60)
        self.client, self.broken, self.failures, self.down_since = client, False, 0, None
        self.registered = registered
        self.woken.clear()  # a wake before this open must not skip a later backoff
        if registered:
            log.info("message connection open; registered for new-message alerts")
        if self.on_open is not None:
            self.on_open()

    async def _hold(self, client: MapClient) -> None:
        last = self.clock()
        while not self.waiting():
            if self.broken:
                raise ConnectionError("a job on the message connection failed")
            await self.sleep(CHECK_SECONDS)
            if self.check_now or self.clock() - last >= KEEPALIVE_SECONDS:
                self.check_now = False
                async with self.busy:
                    await asyncio.wait_for(client.setpath(None), STEP_SECONDS)
                last = self.clock()
        log.info("message connection handed to the window for a phone job")

    async def _failed(self, error: Exception) -> None:
        delay = RETRY_SECONDS[min(self.failures, len(RETRY_SECONDS) - 1)]
        self.failures += 1
        reason = str(error) or type(error).__name__
        self.last_error = reason
        if self.down_since is None:
            self.down_since = self.clock()
            detail = await self._diagnosis()
            log.info("message connection unavailable: %s%s", reason, f" ({detail})" if detail else "")
        await self._pause(delay)

    async def _pause(self, seconds: float) -> None:
        """Wait before retrying, unless a Bluetooth connection change wakes us first."""
        sleeper = asyncio.ensure_future(self.sleep(seconds))
        waker = asyncio.ensure_future(self.woken.wait())
        try:
            await asyncio.wait({sleeper, waker}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in (sleeper, waker):
                task.cancel()
            self.woken.clear()

    async def _diagnosis(self) -> str:
        try:
            return await asyncio.wait_for(self.diagnose(), DIAGNOSE_SECONDS)
        except Exception as error:  # diagnostics must never stop reconnecting
            return f"diagnosis failed: {type(error).__name__}"

    async def use(self, job: Callable[[MapClient], Awaitable]):
        """Run a job on the open connection. A failure closes the connection so it reopens fresh."""
        if not self.is_open:
            raise NotOpen(self.last_error)  # e.g. "the iPhone does not offer messages right now"
        async with self.busy:
            client = self.client
            if client is None or self.broken:
                raise NotOpen(self.last_error)
            try:
                return await asyncio.wait_for(job(client), JOB_SECONDS)
            except Exception:
                self._job_failed(client)
                raise

    def _job_failed(self, client: MapClient) -> None:
        if client is self.client:  # an old connection's job must not close the new one
            self.broken = True

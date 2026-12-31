"""Watchdog listener: keeps the iPhone link up and records every notification locally.

    python service.py        run with a console (Ctrl+C to stop)
    pythonw service.py       run hidden; this is what the startup shortcut does

Data and logs live in %LOCALAPPDATA%\\Watchdog. Logs never contain names or message text.
"""
import asyncio
import logging
import sys
import time
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from logging.handlers import RotatingFileHandler

import alerts
import envfile
import inbox_poll
from decisions import DecisionStore
from judge import ClaudeJudge
from triage import Triage
from coverage_store import CoverageStore, CoverageTracker
from group_store import GroupStore
from inbox_store import InboxStore
from advertise import CarKitRecords
import bt_diag
from map_session import MapSession
from phone_alerts import PhoneAlerts
from phone_events import PhoneEventStore
from ancs_session import AncsSession, LinkError
from link import Reconnector, ancs_service, find_iphone, is_connected
from linkwatch import LinkState, step
from paths import DATA_DIR, DATABASE
from sink import StoreSink
from sent import SentStore
from sessions import SessionStore
from sources import SourceStore
from status import StatusStore
from store import Store
from winutil import claim_single_instance

POLL_SECONDS = 5
TRIAGE_SECONDS = 2  # how quickly a breakthrough reaches the window
SEARCH_SECONDS = 30
LOST_AFTER_SECONDS = 60
RESTART_SECONDS = 60
KEEP_DAYS = 30
PURGE_EVERY_SECONDS = 6 * 3600

log = logging.getLogger("watchdog")


class LinkHealth:
    """Shared between tasks on the event loop thread only."""

    def __init__(self):
        self.epoch = 0  # bumped on every Bluetooth connection change
        self.subscribed = False  # True only while ANCS events can actually arrive

    def bump(self) -> None:
        self.epoch += 1


def setup_logging() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    handlers = [RotatingFileHandler(DATA_DIR / "listener.log", maxBytes=1_000_000, backupCount=3,
                                    encoding="utf-8")]
    if sys.stdout is not None:  # pythonw has no console
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        handlers.append(logging.StreamHandler(sys.stdout))
    logging.basicConfig(level=logging.INFO, handlers=handlers,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")


async def guarded(name: str, body: Callable[[], Awaitable[None]], pause: float) -> None:
    """Run `body` forever. An unexpected error is logged and retried, never fatal."""
    while True:
        try:
            await body()
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("%s failed; retrying in %ss", name, pause)
        await asyncio.sleep(pause)


async def locate_iphone():
    warned = False
    while (device := await find_iphone()) is None:
        if not warned:
            log.warning("no paired iPhone with notification sharing found")
            alerts.show("no-iphone")
            warned = True
        await asyncio.sleep(SEARCH_SECONDS)
    log.info("found the paired iPhone")
    return device


async def subscribe_once(device, store: Store, health: LinkHealth) -> None:
    if not is_connected(device):
        return
    epoch, service = health.epoch, None
    try:
        service = await ancs_service(device)
        connection = time.time_ns() // 1_000_000
        session = AncsSession(
            service, StoreSink(store, connection),
            is_alive=lambda: is_connected(device) and health.epoch == epoch,
            on_subscribed=lambda: setattr(health, "subscribed", True))
        log.info("subscribing (connection %d)", connection)
        await session.run()
    except (LinkError, OSError) as error:
        hint = " (another program, such as the probe or Phone Link, may be using it)" \
            if "ACCESS_DENIED" in str(error) else ""
        log.warning("session ended: %s%s", error, hint)
    finally:
        health.subscribed = False
        if service is not None:
            service.close()


def link_watcher(health: LinkHealth, status: StatusStore,
                 coverage: CoverageTracker | None = None) -> Callable[[], Awaitable[None]]:
    """Warn when notifications have stopped arriving, whatever the cause, and tell the window.

    Also records when notifications were flowing, so History can mark real gaps.
    """
    state = LinkState(connected=False, changed_at=time.monotonic())

    async def check() -> None:
        nonlocal state
        if health.subscribed != state.connected:
            log.info("notifications %s", "flowing" if health.subscribed else "stopped")
        state, change = step(state, health.subscribed, time.monotonic(), LOST_AFTER_SECONDS)
        if change:
            alerts.show(change)
        status.write(flowing=health.subscribed, now=datetime.now())
        if coverage is not None:
            coverage.tick(health.subscribed, datetime.now())
    return check


async def run() -> None:
    alerts.register()
    with Store(str(DATABASE)) as store:
        log.info("started")
        health, loop = LinkHealth(), asyncio.get_running_loop()
        # Heartbeat first, so the window knows the listener runs even before a phone is found.
        watcher = asyncio.create_task(
            guarded("watch", link_watcher(health, StatusStore(store.db),
                                          CoverageTracker(CoverageStore(store.db))), POLL_SECONDS))
        # Keeps "Show Message Notifications" and "Sync Contacts" available on the iPhone; the MNS
        # record also receives the phone's alerts once the message connection registers for them.
        phone_alerts = PhoneAlerts(store.db)
        records = CarKitRecords(phone_alerts)
        advertiser = asyncio.create_task(guarded("advertise", records.ensure, SEARCH_SECONDS))
        device = await locate_iphone()
        reconnector = Reconnector(device)
        # One long-lived, registered message connection instead of one per job (see map_session).
        messages = MapSession(diagnose=bt_diag.diagnose,
                              on_open=lambda: inbox.schedule.new_text(datetime.now()))
        # Reads after new texts or alerts, reconnects, or every 15 min; over the open connection when there is one.
        inbox = inbox_poll.InboxReader(store, read=inbox_poll.session_read(messages))
        phone_alerts.inbox = inbox

        def on_link_change() -> None:
            health.bump()
            messages.wake()  # e.g. Bluetooth toggled on the iPhone: reopen now, not after the backoff

        token = device.add_connection_status_changed(
            lambda _device, _args: loop.call_soon_threadsafe(on_link_change))
        triage = Triage(store, ClaudeJudge())  # decides which notifications interrupt a focus session

        async def keep_link() -> None:
            try:
                await reconnector.ensure()
            except OSError as error:  # expected while Bluetooth is off; no traceback needed
                log.warning("cannot hold the link yet: %s", error)

        async def purge() -> None:
            cutoff = (datetime.now() - timedelta(days=KEEP_DAYS)).isoformat()
            log.info("removed %d notifications older than %d days", store.purge(before=cutoff), KEEP_DAYS)
            log.info("removed %d sent texts older than %d days", SentStore(store.db).purge(before=cutoff), KEEP_DAYS)
            SourceStore(store.db).purge_orphans()
            DecisionStore(store.db).purge(before=cutoff)  # right after notifications: ids can be reused
            SessionStore(store.db).purge_feedback(before=cutoff)  # same reason
            InboxStore(store.db).purge(before=cutoff)
            GroupStore(store.db).purge_sends(before=cutoff)
            PhoneEventStore(store.db).purge(before=cutoff)
            CoverageStore(store.db).purge(before=datetime.now() - timedelta(days=KEEP_DAYS))

        try:
            await asyncio.gather(
                guarded("reconnect", keep_link, SEARCH_SECONDS),
                guarded("subscribe", lambda: subscribe_once(device, store, health), POLL_SECONDS),
                watcher,
                advertiser,
                guarded("messages", messages.run_once, 1),
                guarded("inbox", lambda: inbox.step(datetime.now(), health.subscribed), POLL_SECONDS),
                guarded("triage", triage.step, TRIAGE_SECONDS),
                guarded("purge", purge, PURGE_EVERY_SECONDS))
        finally:
            records.stop()
            device.remove_connection_status_changed(token)
            reconnector.close()
            device.close()


def main() -> None:
    _mutex = claim_single_instance("WatchdogListener", "Watchdog listener")
    setup_logging()
    if envfile.load():
        log.info("settings read from .env")  # never the key itself
    warned = False
    while True:
        try:
            asyncio.run(run())
        except KeyboardInterrupt:
            return
        except Exception:
            log.exception("listener crashed; restarting in %ss", RESTART_SECONDS)
            if not warned:
                alerts.show("error")
                warned = True
        try:
            time.sleep(RESTART_SECONDS)
        except KeyboardInterrupt:
            return


if __name__ == "__main__":
    main()

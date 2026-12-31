"""One ANCS subscription over a live Bluetooth link: events in, notifications out to a sink."""
import asyncio
import logging
import time
from collections.abc import Callable
from datetime import datetime
from typing import Protocol
from uuid import UUID

from winrt.windows.devices.bluetooth.genericattributeprofile import (
    GattClientCharacteristicConfigurationDescriptorValue as Cccd, GattCommunicationStatus,
    GattProtectionLevel, GattWriteOption)
from winrt.windows.storage.streams import DataWriter

import ancs_protocol as ancs

NOTIFICATION_SOURCE = UUID("9FBF120D-6301-42D9-8C58-25E699A21DBD")
CONTROL_POINT = UUID("69D1D8F3-45E1-49A8-9821-9BBDFDAAD9D9")
DATA_SOURCE = UUID("22EAC6E9-24D6-4BB5-BE44-B36ACE7C7BFB")
REPLY_TIMEOUT_SECONDS = 5
GATT_TIMEOUT_SECONDS = 10
LINK_CHECK_SECONDS = 1
SLEEP_GAP_SECONDS = 30  # a loop that should tick every second paused this long: the PC slept

log = logging.getLogger("watchdog.session")


class LinkError(Exception):
    """The phone is absent, stopped sharing notifications, or dropped the link."""


class Sink(Protocol):
    def on_added(self, event: ancs.Event, attrs: dict[int, str], arrived: datetime) -> None: ...

    def on_removed(self, uid: int) -> None: ...


def check(result, step: str):
    if result.status != GattCommunicationStatus.SUCCESS:
        raise LinkError(f"{step}: {result.status.name}")
    return result


async def gatt(operation, step: str):
    """Await a WinRT GATT call, but never forever."""
    try:
        return check(await asyncio.wait_for(operation, GATT_TIMEOUT_SECONDS), step)
    except asyncio.TimeoutError as error:
        raise LinkError(f"{step}: timed out") from error


async def characteristic(service, uuid: UUID):
    result = await gatt(service.get_characteristics_for_uuid_async(uuid), "characteristic")
    if not len(result.characteristics):
        raise LinkError(f"ANCS characteristic {uuid} is missing")
    item = result.characteristics[0]
    item.protection_level = GattProtectionLevel.ENCRYPTION_REQUIRED
    return item


class AncsSession:
    def __init__(self, service, sink: Sink, is_alive: Callable[[], bool],
                 on_subscribed: Callable[[], None] = lambda: None,
                 clock: Callable[[], float] = time.monotonic):
        """`is_alive` must turn False on any link change, so a stale subscription is never kept."""
        self.service, self.sink, self.is_alive = service, sink, is_alive
        self.on_subscribed, self.clock = on_subscribed, clock
        self.loop = asyncio.get_running_loop()
        self.events: asyncio.Queue = asyncio.Queue()
        self.fragments: asyncio.Queue = asyncio.Queue()
        self.control = None

    def _forward(self, queue: asyncio.Queue):
        # WinRT calls back on its own threads, so hop to the event loop.
        return lambda _sender, args: self.loop.call_soon_threadsafe(
            queue.put_nowait, (bytes(bytearray(args.characteristic_value)), datetime.now()))

    async def run(self) -> None:
        """Subscribe, then deliver events until the link fails (raises LinkError)."""
        self.control = await characteristic(self.service, CONTROL_POINT)
        # Data Source first, so no attribute reply can arrive before we listen for it.
        sources = [(await characteristic(self.service, DATA_SOURCE), self.fragments),
                   (await characteristic(self.service, NOTIFICATION_SOURCE), self.events)]
        tokens = []
        try:
            for source, queue in sources:
                tokens.append((source, source.add_value_changed(self._forward(queue))))
                await gatt(source.write_client_characteristic_configuration_descriptor_with_result_async(
                    Cccd.NOTIFY), "subscribe")
            self.on_subscribed()
            await self.pump()
        finally:
            for source, token in tokens:
                try:
                    source.remove_value_changed(token)
                except OSError:
                    pass  # the device is already gone; release the rest

    async def pump(self) -> None:
        last_tick = self.clock()
        while True:
            if not self.is_alive():
                raise LinkError("link changed")
            now = self.clock()
            if now - last_tick > SLEEP_GAP_SECONDS:
                raise LinkError("resumed after a pause; subscribing again")
            last_tick = now
            try:
                raw, arrived = await asyncio.wait_for(self.events.get(), LINK_CHECK_SECONDS)
            except asyncio.TimeoutError:
                continue
            try:
                event = ancs.parse_event(raw)
            except ValueError:
                continue  # a malformed packet; nothing to fetch for it
            await self.handle(event, arrived)

    async def handle(self, event: ancs.Event, arrived: datetime) -> None:
        if event.kind == "removed":
            self.sink.on_removed(event.uid)
            return
        if event.kind not in ("added", "modified"):
            return
        try:
            attrs = await self._attributes(event.uid)
        except LinkError as error:
            log.warning("could not read notification uid=%d: %s", event.uid, error)
            return  # usually: the notification vanished before we asked
        except (asyncio.TimeoutError, ValueError) as error:
            # A late reply would corrupt the next request. A new session starts clean,
            # and iOS replays whatever is still on the phone.
            raise LinkError(f"attribute reply out of sync ({type(error).__name__})") from error
        self.sink.on_added(event, attrs, arrived)

    async def _attributes(self, uid: int) -> dict[int, str]:
        while not self.fragments.empty():
            self.fragments.get_nowait()
        writer = DataWriter()
        writer.write_bytes(ancs.build_request(uid))
        await gatt(self.control.write_value_with_result_async(
            writer.detach_buffer(), GattWriteOption.WRITE_WITH_RESPONSE), "request")
        data, deadline = b"", self.loop.time() + REPLY_TIMEOUT_SECONDS
        while True:
            fragment, _ = await asyncio.wait_for(self.fragments.get(), deadline - self.loop.time())
            data += fragment
            attrs = ancs.parse_response(data, uid)
            if attrs is not None:
                return attrs

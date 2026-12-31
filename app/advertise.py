"""Advertises this PC to the iPhone as a car-kit-style message and contacts client.

While these records are up, the iPhone offers "Show Message Notifications" and
"Sync Contacts" for this PC. The MNS channel also answers the phone when it connects back.
"""
import asyncio

from winrt.windows.devices.bluetooth.rfcomm import RfcommServiceId, RfcommServiceProvider
from winrt.windows.networking.sockets import SocketProtectionLevel, StreamSocketListener
from winrt.windows.storage.streams import DataWriter

import mns
import pbap
from bt_link import BluetoothLink


def _buffer(data: bytes):
    writer = DataWriter()
    writer.write_bytes(data)
    return writer.detach_buffer()


class Advertised:
    """An RFCOMM service record this PC advertises. Keep a reference while it should stay up."""

    def __init__(self, provider, listener):
        self.provider, self.listener = provider, listener

    @classmethod
    async def start(cls, short_id: int, attributes: dict[int, bytes], on_socket) -> "Advertised":
        loop = asyncio.get_running_loop()
        provider = await RfcommServiceProvider.create_async(RfcommServiceId.from_short_id(short_id))
        listener = StreamSocketListener()
        listener.add_connection_received(
            lambda _, args: loop.call_soon_threadsafe(on_socket, args.socket))
        try:
            await listener.bind_service_name_with_protection_level_async(
                provider.service_id.as_string(),
                SocketProtectionLevel.BLUETOOTH_ENCRYPTION_ALLOW_NULL_AUTHENTICATION)
            for attribute, value in attributes.items():
                provider.sdp_raw_attributes.insert(attribute, _buffer(value))
            provider.start_advertising(listener)
        except OSError:
            listener.close()  # do not leak a socket on every retry
            raise
        return cls(provider, listener)

    def stop(self) -> None:
        self.provider.stop_advertising()
        self.listener.close()


class MnsServer:
    """Keep a reference while advertising: Windows stops when the objects are freed."""

    def __init__(self, on_event):
        self.on_event = on_event  # called with (kind, events): kind is connect/event/disconnect/closed
        self.advertised: Advertised | None = None
        self.tasks: set[asyncio.Task] = set()

    async def start(self) -> None:
        self.advertised = await Advertised.start(mns.MNS_SERVICE, mns.sdp_attributes(), self._serve)

    def _serve(self, socket) -> None:
        task = asyncio.get_running_loop().create_task(self._session(socket))
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def _session(self, socket) -> None:
        link = BluetoothLink(socket, first_timeout=None, step_timeout=None)
        collector = mns.EventCollector()
        try:
            while True:
                request = await link.recv()
                reply, kind = mns.answer(request)
                await link.send(reply)
                events: tuple[mns.Event, ...] = ()
                try:
                    report = collector.add(request)
                    events = mns.parse_event_report(report) if report else ()
                except ValueError:
                    kind = "unreadable-event"  # acknowledged anyway, so the phone keeps sending
                if kind != "event-part":
                    self.on_event(kind, events)
                if kind == "disconnect":
                    return
        except (ConnectionError, OSError, ValueError):
            self.on_event("closed", ())
        finally:
            link.close()

    def stop(self) -> None:
        if self.advertised is not None:
            self.advertised.stop()


class CarKitRecords:
    """Both records the iPhone looks for: MAP notifications (MNS) and the contacts client (PCE)."""

    def __init__(self, on_event):
        self.on_event = on_event
        self.mns: MnsServer | None = None
        self.pce: Advertised | None = None

    async def ensure(self) -> None:
        """Start whatever is not advertised yet. Safe to call repeatedly."""
        if self.mns is None:
            server = MnsServer(self.on_event)
            await server.start()
            self.mns = server
        if self.pce is None:
            self.pce = await Advertised.start(pbap.PCE_SERVICE, pbap.pce_sdp_attributes(),
                                              lambda socket: socket.close())

    def stop(self) -> None:
        for record in (self.mns, self.pce):
            if record is not None:
                record.stop()
        self.mns = self.pce = None

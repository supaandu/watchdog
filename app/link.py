"""Finds the paired iPhone and keeps Windows trying to reconnect to it."""
import logging
from uuid import UUID

from winrt.windows.devices.bluetooth import BluetoothCacheMode, BluetoothConnectionStatus, BluetoothLEDevice
from winrt.windows.devices.bluetooth.advertisement import (
    BluetoothLEAdvertisement, BluetoothLEAdvertisementDataSection, BluetoothLEAdvertisementPublisher,
    BluetoothLEAdvertisementPublisherStatus)
from winrt.windows.devices.bluetooth.genericattributeprofile import GattCommunicationStatus, GattSession
from winrt.windows.devices.enumeration import DeviceInformation
from winrt.windows.storage.streams import DataWriter

from ancs_session import LinkError

ANCS_SERVICE = UUID("7905F431-B5CE-4E99-A40F-4B1E122D00D0")
SOLICIT_128_BIT_UUIDS = 0x15  # Bluetooth "List of 128-bit Service Solicitation UUIDs"

log = logging.getLogger("watchdog.link")


def is_connected(device) -> bool:
    return device.connection_status == BluetoothConnectionStatus.CONNECTED


async def _services(device, mode):
    result = await device.get_gatt_services_for_uuid_async(ANCS_SERVICE, mode)
    return list(result.services) if result.status == GattCommunicationStatus.SUCCESS else []


async def find_iphone():
    """Return the first paired LE device known to offer ANCS, or None.

    Uses Windows' cache, so it works while the phone is out of range. Returns None, rather
    than raising, when Bluetooth is off or a device cannot be read.
    """
    selector = BluetoothLEDevice.get_device_selector_from_pairing_state(True)
    try:
        found = list(await DeviceInformation.find_all_async_aqs_filter(selector))
    except OSError as error:
        log.warning("cannot list paired devices: %s", error)
        return None
    for info in found:
        device = None
        try:
            device = await BluetoothLEDevice.from_id_async(info.id)
            if device is None:
                continue
            services = await _services(device, BluetoothCacheMode.CACHED)
            for service in services:
                service.close()
            if services:
                return device
        except OSError as error:
            log.warning("skipping a paired device: %s", error)
        if device is not None:
            device.close()
    return None


async def ancs_service(device):
    """The live ANCS service on a connected phone; falls back to the cache if the fresh query fails."""
    for mode in (BluetoothCacheMode.UNCACHED, BluetoothCacheMode.CACHED):
        services = await _services(device, mode)
        if services:
            for extra in services[1:]:
                extra.close()
            return services[0]
    raise LinkError("connected, but the iPhone is not sharing notifications")


def _solicitation_publisher():
    """Advertise "I want ANCS", the way watches prompt an iPhone to reconnect. Best effort."""
    writer = DataWriter()
    writer.write_bytes(bytes(reversed(ANCS_SERVICE.bytes)))  # Bluetooth sends UUIDs little-endian
    advertisement = BluetoothLEAdvertisement()
    advertisement.data_sections.append(
        BluetoothLEAdvertisementDataSection(SOLICIT_128_BIT_UUIDS, writer.detach_buffer()))
    publisher = BluetoothLEAdvertisementPublisher(advertisement)
    publisher.add_status_changed(
        lambda _sender, args: log.info("advertising: %s", args.status.name))
    publisher.start()
    return publisher


class Reconnector:
    """Holds a GATT session with maintain_connection, so Windows reconnects whenever it can."""

    def __init__(self, device):
        self.device = device
        self.session = None
        self.publisher = None

    async def ensure(self) -> None:
        """Create whatever is missing or has stopped. Safe to call repeatedly; raises OSError
        (for example while Bluetooth is off) so the caller can retry later."""
        if self.session is None:
            self.session = await GattSession.from_device_id_async(self.device.bluetooth_device_id)
            self.session.maintain_connection = True
            log.info("holding the link open")
        if self.publisher is not None and self.publisher.status in (
                BluetoothLEAdvertisementPublisherStatus.ABORTED,
                BluetoothLEAdvertisementPublisherStatus.STOPPED):
            self.publisher = None  # radio was switched off or the PC slept; start again
        if self.publisher is None:
            try:
                self.publisher = _solicitation_publisher()
            except OSError as error:  # some adapters refuse; reconnecting still works without it
                log.warning("cannot advertise: %s", error)

    def close(self) -> None:
        if self.publisher is not None:
            self.publisher.stop()
        if self.session is not None:
            self.session.close()

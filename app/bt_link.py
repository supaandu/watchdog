"""Opens the iPhone's MAP service over Bluetooth (RFCOMM) and moves whole OBEX packets."""
import asyncio
import logging

from winrt.windows.devices.bluetooth import BluetoothCacheMode, BluetoothDevice, BluetoothError
from winrt.windows.devices.bluetooth.rfcomm import RfcommServiceId
from winrt.windows.devices.enumeration import DeviceInformation
from winrt.windows.networking.sockets import SocketProtectionLevel, StreamSocket
from winrt.windows.storage.streams import DataReader, DataWriter, InputStreamOptions

import obex

MAP_MAS = 0x1132
log = logging.getLogger("watchdog.rfcomm")
STEP_SECONDS = 15
FIRST_REPLY_SECONDS = 60  # the phone may ask the user to allow access first


async def _service(info, service_id):
    """The device's service with this id, or None. Closes the device if it has none."""
    device = await BluetoothDevice.from_id_async(info.id)
    if device is None:
        return None
    result = await device.get_rfcomm_services_for_id_with_cache_mode_async(
        service_id, BluetoothCacheMode.UNCACHED)
    services = list(result.services)
    if services:
        return services[0]
    if result.error != BluetoothError.SUCCESS:
        log.info("a paired device could not be asked for services: %s", result.error.name)
    device.close()
    return None


async def find_map_services() -> list[tuple[str, object]]:
    return await find_services(MAP_MAS)


async def find_services(short_id: int) -> list[tuple[str, object]]:
    """(name, service) for every paired device that offers this RFCOMM service right now."""
    selector = BluetoothDevice.get_device_selector_from_pairing_state(True)
    service_id = RfcommServiceId.from_short_id(short_id)
    found = []
    for info in await DeviceInformation.find_all_async_aqs_filter(selector):
        try:
            service = await _service(info, service_id)
        except OSError as error:
            log.info("skipped a paired device: %s", error)
            continue
        if service is not None:
            found.append((info.name, service))
    return found


LOOKUP_ATTEMPTS = 3
LOOKUP_PAUSE_SECONDS = 2  # the phone sometimes misses the first service query


class Unavailable(Exception):
    pass


async def find_one(short_id: int, what: str):
    """The one paired phone's service, retrying briefly; Unavailable if none or several."""
    for attempt in range(LOOKUP_ATTEMPTS):
        found = await find_services(short_id)
        if len(found) == 1:
            return found[0][1]
        if len(found) > 1:
            raise Unavailable(f"more than one paired phone offers {what}")
        if attempt + 1 < LOOKUP_ATTEMPTS:
            await asyncio.sleep(LOOKUP_PAUSE_SECONDS)
    raise Unavailable(f"the iPhone does not offer {what} right now (is it connected, "
                      f"and is the switch on under this PC in its Bluetooth settings?)")


class BluetoothLink:
    def __init__(self, socket: StreamSocket, first_timeout: float | None = FIRST_REPLY_SECONDS,
                 step_timeout: float | None = STEP_SECONDS):
        self.socket = socket
        self.step_timeout = step_timeout
        self.reader = DataReader(socket.input_stream)
        self.reader.input_stream_options = InputStreamOptions.PARTIAL
        self.writer = DataWriter(socket.output_stream)
        self.timeout = first_timeout

    @classmethod
    async def open(cls, service, step_timeout: float = STEP_SECONDS) -> "BluetoothLink":
        socket = StreamSocket()
        await asyncio.wait_for(socket.connect_async(
            service.connection_host_name, service.connection_service_name,
            SocketProtectionLevel.BLUETOOTH_ENCRYPTION_ALLOW_NULL_AUTHENTICATION), STEP_SECONDS)
        return cls(socket, step_timeout=step_timeout)

    async def send(self, packet: bytes) -> None:
        self.writer.write_bytes(packet)
        await asyncio.wait_for(self.writer.store_async(), STEP_SECONDS)

    async def _read(self, count: int) -> bytes:
        data = b""
        while len(data) < count:
            loaded = await asyncio.wait_for(self.reader.load_async(count - len(data)), self.timeout)
            if loaded == 0:
                raise ConnectionError("the phone closed the connection")
            data += bytes(bytearray(self.reader.read_buffer(loaded)))
        return data

    async def recv(self) -> bytes:
        head = await self._read(3)
        packet = head + await self._read(obex.packet_length(head) - 3)
        self.timeout = self.step_timeout
        return packet

    def close(self) -> None:
        self.socket.close()

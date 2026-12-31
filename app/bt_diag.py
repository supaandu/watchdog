"""Why the iPhone is not offering messages right now, in a log line with no names.

Says whether the classic Bluetooth link is up, how many services the phone lists now versus
what Windows remembers, and whether Windows' own phone services (Phone Link) are running.
"""
import asyncio
import subprocess
from dataclasses import dataclass

from bt_link import MAP_MAS

PHONE_LINK_PROCESSES = ("PhoneExperienceHost.exe", "CrossDeviceService.exe", "YourPhone.exe")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


@dataclass(frozen=True)
class DeviceView:
    link_up: bool
    listed_now: int
    remembered: int


def phone_link_processes(tasklist_csv: str) -> tuple[str, ...]:
    running = {line.split(",")[0].strip('"') for line in tasklist_csv.splitlines() if line}
    return tuple(sorted(name for name in PHONE_LINK_PROCESSES if name in running))


def summary(devices: list[DeviceView], processes: tuple[str, ...]) -> str:
    parts = [f"phone {i}: classic link {'up' if d.link_up else 'down'}, "
             f"{d.listed_now} services listed now, {d.remembered} remembered"
             for i, d in enumerate(devices, 1)] or ["no paired phone offers messages"]
    return "; ".join(parts) + f"; Windows phone services running: {', '.join(processes) or 'none'}"


def _tasklist() -> str:
    try:
        return subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True, text=True,
                              timeout=10, creationflags=NO_WINDOW).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


async def _devices() -> list[DeviceView]:
    """Paired devices Windows remembers offering messages (the iPhone), as they look now."""
    from winrt.windows.devices.bluetooth import (BluetoothCacheMode, BluetoothConnectionStatus,
                                                 BluetoothDevice)
    from winrt.windows.devices.enumeration import DeviceInformation
    selector = BluetoothDevice.get_device_selector_from_pairing_state(True)
    views = []
    for info in await DeviceInformation.find_all_async_aqs_filter(selector):
        device = await BluetoothDevice.from_id_async(info.id)
        if device is None:
            continue
        try:
            remembered = list((await device.get_rfcomm_services_async(BluetoothCacheMode.CACHED)).services)
            if not any(s.service_id.uuid == _map_uuid() for s in remembered):
                continue
            now = (await device.get_rfcomm_services_async(BluetoothCacheMode.UNCACHED)).services
            views.append(DeviceView(device.connection_status == BluetoothConnectionStatus.CONNECTED,
                                    len(list(now)), len(remembered)))
        finally:
            device.close()
    return views


def _map_uuid():
    from winrt.windows.devices.bluetooth.rfcomm import RfcommServiceId
    return RfcommServiceId.from_short_id(MAP_MAS).uuid


async def diagnose() -> str:
    processes = await asyncio.to_thread(_tasklist)
    return summary(await _devices(), phone_link_processes(processes))

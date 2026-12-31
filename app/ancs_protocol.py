"""Pure ANCS wire format: no Bluetooth, no I/O. Spec: Apple ANCS, archived docs."""
import struct
from dataclasses import dataclass

EVENTS = {0: "added", 1: "modified", 2: "removed"}
FLAG_SILENT, FLAG_IMPORTANT, FLAG_PRE_EXISTING = 1, 2, 4

APP_ID, TITLE, SUBTITLE, MESSAGE, MESSAGE_SIZE, DATE = range(6)
# Title, subtitle and message must carry a max length; the others must not.
REQUEST = ((APP_ID, None), (TITLE, 256), (SUBTITLE, 256), (MESSAGE, 2048),
           (MESSAGE_SIZE, None), (DATE, None))


@dataclass(frozen=True)
class Event:
    kind: str
    silent: bool
    important: bool
    pre_existing: bool
    category: int
    uid: int


def parse_event(data: bytes) -> Event:
    if len(data) != 8:
        raise ValueError(f"Notification Source packet must be 8 bytes, got {len(data)}")
    event, flags, category, _count, uid = struct.unpack("<BBBBI", data)
    return Event(EVENTS.get(event, f"unknown-{event}"), bool(flags & FLAG_SILENT),
                 bool(flags & FLAG_IMPORTANT), bool(flags & FLAG_PRE_EXISTING), category, uid)


def build_request(uid: int) -> bytes:
    body = b"".join(bytes([attr]) + (b"" if size is None else struct.pack("<H", size))
                    for attr, size in REQUEST)
    return struct.pack("<BI", 0, uid) + body


def parse_response(data: bytes, uid: int) -> dict[int, str] | None:
    """Return attributes, or None while fragments are still missing."""
    if len(data) < 5:
        return None
    command, got_uid = struct.unpack_from("<BI", data)
    if command != 0 or got_uid != uid:
        raise ValueError("response does not match the request")
    attrs, pos = {}, 5
    for expected, _ in REQUEST:
        if len(data) < pos + 3:
            return None
        attr, size = struct.unpack_from("<BH", data, pos)
        if attr != expected:
            raise ValueError(f"expected attribute {expected}, got {attr}")
        pos += 3
        if len(data) < pos + size:
            return None
        attrs[attr] = data[pos:pos + size].decode("utf-8", "replace")
        pos += size
    return attrs

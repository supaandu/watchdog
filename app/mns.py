"""MAP Message Notification Service: the half that makes this PC look like a car kit.

iPhones only allow MAP access to devices that advertise an MNS record, and then only when
"Show Notifications" is switched on for that device. The phone also connects back to it
to report new messages. Pure: SDP attribute bytes and OBEX answers, no I/O.
"""
import struct
from dataclasses import dataclass

import obex
from mapmsg import _root

MNS_SERVICE = 0x1133
MNS_TARGET = bytes.fromhex("bb582b41420c11dbb0de0800200c9a66")
MAP_PROFILE, MAP_VERSION = 0x1134, 0x0104
SERVICE_NAME = "Watchdog MNS"
FEATURES = 0x0000001F  # notification registration, notifications, browsing, uploading, delete
CONNECTION_ID = 1
MAX_PACKET = 0x4000
NOT_IMPLEMENTED = 0xD1
MAX_REPORT = 64 * 1024  # a report lists a few events; anything bigger is not one


def _sequence(*items: bytes) -> bytes:
    body = b"".join(items)
    return bytes([0x35, len(body)]) + body


def sdp_attributes() -> dict[int, bytes]:
    """Raw SDP attributes for the MNS record. Windows adds the class and protocol lists."""
    profile = _sequence(_sequence(bytes([0x19]) + struct.pack(">H", MAP_PROFILE),
                                  bytes([0x09]) + struct.pack(">H", MAP_VERSION)))
    name = SERVICE_NAME.encode()
    return {
        0x0009: profile,
        0x0100: bytes([0x25, len(name)]) + name,
        0x0317: bytes([0x0A]) + struct.pack(">I", FEATURES),
    }


def _reply(code: int, payload: bytes = b"") -> bytes:
    return bytes([code]) + struct.pack(">H", 3 + len(payload)) + payload


def answer(request: bytes) -> tuple[bytes, str]:
    """The reply to one OBEX request from the phone, and what kind of request it was."""
    opcode = request[0]
    if opcode == obex.CONNECT:
        fields = bytes([obex.OBEX_VERSION, 0]) + struct.pack(">H", MAX_PACKET)
        headers = obex.connection_id_header(CONNECTION_ID) + obex._bytes_header(obex.WHO, MNS_TARGET)
        return _reply(obex.SUCCESS, fields + headers), "connect"
    if opcode == obex.PUT:
        return _reply(obex.CONTINUE), "event-part"
    if opcode == obex.PUT_FINAL:
        return _reply(obex.SUCCESS), "event"
    if opcode == obex.DISCONNECT:
        return _reply(obex.SUCCESS), "disconnect"
    return _reply(NOT_IMPLEMENTED), "other"


@dataclass(frozen=True)
class Event:
    type: str  # e.g. NewMessage, SendingSuccess, SendingFailure, DeliverySuccess, ReadStatusChanged
    handle: str  # the phone's id for the message
    folder: str  # last part of the folder, lowercase: inbox, sent, outbox, deleted
    msg_type: str


def parse_event_report(data: bytes) -> tuple[Event, ...]:
    """The events in one x-bt/MAP-event-report body. Raises ValueError if it is not one."""
    root = _root(data, "MAP-event-report")
    return tuple(Event(e.get("type", ""), e.get("handle", ""),
                       e.get("folder", "").rstrip("/").rsplit("/", 1)[-1].lower(), e.get("msg_type", ""))
                 for e in root.iter("event"))


class EventCollector:
    """Joins the body parts of the phone's PUT requests; one whole report per final PUT."""

    def __init__(self):
        self.body = b""

    def add(self, request: bytes) -> bytes | None:
        """The finished report body after a final PUT, else None."""
        if request[0] not in (obex.PUT, obex.PUT_FINAL):
            return None
        for header_id, value in obex._headers(request[3:]):
            if header_id in (obex.BODY, obex.END_OF_BODY):
                self.body += value
        if len(self.body) > MAX_REPORT:
            self.body = b""
            raise ValueError("event report too long")
        if request[0] == obex.PUT:
            return None
        report, self.body = self.body, b""
        return report

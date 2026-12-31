"""OBEX packets, the request/response format that Bluetooth MAP runs on. Pure, no I/O.

Only the parts MAP needs: CONNECT, SETPATH, GET, PUT and the headers they carry.
"""
import struct
from dataclasses import dataclass, field

CONNECT, DISCONNECT, PUT, PUT_FINAL, GET_FINAL, SETPATH = 0x80, 0x81, 0x02, 0x82, 0x83, 0x85
CONTINUE, SUCCESS = 0x90, 0xA0
OBEX_VERSION = 0x10
SETPATH_NO_CREATE = 0x02

NAME, TYPE, TARGET, WHO, BODY, END_OF_BODY, APP_PARAMS, CONNECTION_ID = (
    0x01, 0x42, 0x46, 0x4A, 0x48, 0x49, 0x4C, 0xCB)


def _packet(opcode: int, payload: bytes) -> bytes:
    return bytes([opcode]) + struct.pack(">H", 3 + len(payload)) + payload


def _bytes_header(header_id: int, value: bytes) -> bytes:
    return bytes([header_id]) + struct.pack(">H", 3 + len(value)) + value


def name_header(name: str) -> bytes:
    value = (name + "\x00").encode("utf-16-be") if name else b""
    return _bytes_header(NAME, value)


def type_header(mime: str) -> bytes:
    return _bytes_header(TYPE, mime.encode("ascii") + b"\x00")


def connection_id_header(connection_id: int) -> bytes:
    return bytes([CONNECTION_ID]) + struct.pack(">I", connection_id)


def app_params(params: list[tuple[int, bytes]]) -> bytes:
    value = b"".join(bytes([tag, len(data)]) + data for tag, data in params)
    return _bytes_header(APP_PARAMS, value)


def connect(target: bytes, max_packet: int) -> bytes:
    fields = bytes([OBEX_VERSION, 0]) + struct.pack(">H", max_packet)
    return _packet(CONNECT, fields + _bytes_header(TARGET, target))


def disconnect(connection_id: int) -> bytes:
    return _packet(DISCONNECT, connection_id_header(connection_id))


def setpath(connection_id: int, folder: str | None) -> bytes:
    """Go into `folder`, or back to the root when it is None."""
    headers = connection_id_header(connection_id) + name_header(folder or "")
    return _packet(SETPATH, bytes([SETPATH_NO_CREATE, 0]) + headers)


def get(connection_id: int, headers: list[bytes]) -> bytes:
    return _packet(GET_FINAL, connection_id_header(connection_id) + b"".join(headers))


def put(connection_id: int, headers: list[bytes], chunk: bytes, final: bool) -> bytes:
    body = _bytes_header(END_OF_BODY if final else BODY, chunk)
    payload = connection_id_header(connection_id) + b"".join(headers) + body
    return _packet(PUT_FINAL if final else PUT, payload)


def packet_length(first_three: bytes) -> int:
    return struct.unpack(">H", first_three[1:3])[0]


@dataclass(frozen=True)
class Response:
    code: int
    body: bytes = b""
    connection_id: int | None = None
    max_packet: int | None = None
    app_params: dict[int, bytes] = field(default_factory=dict)
    name: str = ""  # e.g. the handle the phone gave a pushed message

    @property
    def ok(self) -> bool:
        return self.code == SUCCESS

    @property
    def more(self) -> bool:
        return self.code == CONTINUE


def _parse_app_params(value: bytes) -> dict[int, bytes]:
    params, at = {}, 0
    while at + 2 <= len(value):
        tag, size = value[at], value[at + 1]
        params[tag] = value[at + 2:at + 2 + size]
        at += 2 + size
    return params


def _headers(data: bytes):
    at = 0
    while at < len(data):
        header_id, kind = data[at], data[at] >> 6
        if kind in (0, 1):
            size = struct.unpack(">H", data[at + 1:at + 3])[0]
            if size < 3 or at + size > len(data):
                raise ValueError("bad OBEX header length")
            yield header_id, data[at + 3:at + size]
            at += size
        else:
            size = 2 if kind == 2 else 5
            if at + size > len(data):
                raise ValueError("truncated OBEX header")
            yield header_id, data[at + 1:at + size]
            at += size


def parse_response(packet: bytes, connect: bool = False) -> Response:
    try:
        return _parse_response(packet, connect)
    except struct.error as error:
        raise ValueError(f"malformed OBEX packet: {error}") from error


def _parse_response(packet: bytes, connect: bool) -> Response:
    if len(packet) < 3 or packet_length(packet) != len(packet):
        raise ValueError("OBEX packet length does not match")
    code, rest, max_packet = packet[0], packet[3:], None
    if connect and len(rest) >= 4:
        max_packet = struct.unpack(">H", rest[2:4])[0]
        rest = rest[4:]
    body, connection_id, params, name = b"", None, {}, ""
    for header_id, value in _headers(rest):
        if header_id in (BODY, END_OF_BODY):
            body += value
        elif header_id == NAME:
            name = value.decode("utf-16-be", errors="replace").rstrip("\x00")
        elif header_id == CONNECTION_ID:
            connection_id = struct.unpack(">I", value)[0]
        elif header_id == APP_PARAMS:
            params = _parse_app_params(value)
    return Response(code, body, connection_id, max_packet, params, name)

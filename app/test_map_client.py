import struct

import pytest

import mapmsg
import obex
from map_client import MapClient, MapError


def response(code: int, headers: bytes = b"", connect: bool = False) -> bytes:
    fields = bytes([0x10, 0, 0x04, 0x00]) if connect else b""
    payload = fields + headers
    return bytes([code]) + struct.pack(">H", 3 + len(payload)) + payload


class FakeLink:
    def __init__(self, replies: list[bytes]):
        self.replies, self.sent = list(replies), []

    async def send(self, packet: bytes) -> None:
        self.sent.append(packet)

    async def recv(self) -> bytes:
        return self.replies.pop(0)


async def connected(replies: list[bytes]) -> tuple[MapClient, FakeLink]:
    link = FakeLink([response(0xA0, obex.connection_id_header(9), connect=True)] + replies)
    client = MapClient(link)
    await client.connect()
    return client, link


async def test_connect_sends_mas_target_and_keeps_connection_id():
    client, link = await connected([])
    assert link.sent[0] == obex.connect(mapmsg.MAS_TARGET, max_packet=client.max_packet)
    assert client.connection_id == 9
    assert client.peer_max_packet == 0x0400


async def test_connect_failure_raises():
    link = FakeLink([response(0xC3, connect=True)])
    with pytest.raises(MapError, match="0xc3"):
        await MapClient(link).connect()


async def test_open_messages_walks_from_root():
    client, link = await connected([response(0xA0)] * 3)
    await client.open_messages()
    assert link.sent[1:] == [obex.setpath(9, None), obex.setpath(9, "telecom"), obex.setpath(9, "msg")]


async def test_get_follows_continue_until_success():
    first = response(0x90, bytes([0x48, 0, 5]) + b"ab")
    last = response(0xA0, bytes([0x49, 0, 4]) + b"c")
    client, link = await connected([first, last])
    body = await client.get([obex.type_header("t")])
    assert body.body == b"abc"
    assert link.sent[2] == obex.get(9, [])


async def test_push_splits_large_messages_into_chunks():
    handle = obex.name_header("H1")
    client, link = await connected([response(0x90), response(0x90), response(0xA0, handle)])
    await client.push("outbox", b"x" * 1500)
    puts = link.sent[1:]
    assert [p[0] for p in puts] == [0x02, 0x02, 0x82]
    assert all(len(p) <= client.peer_max_packet for p in puts)
    assert b"".join(obex.parse_response(p).body for p in puts) == b"x" * 1500


async def test_push_failure_raises():
    client, _ = await connected([response(0xC0)])
    with pytest.raises(MapError):
        await client.push("outbox", b"x")


async def test_push_stops_if_phone_finishes_early():
    client, _ = await connected([response(0xA0)])
    with pytest.raises(MapError):
        await client.push("outbox", b"x")


async def test_get_gives_up_after_too_many_parts():
    client, _ = await connected([response(0x90)] * 2000)
    with pytest.raises(MapError, match="too long"):
        await client.get([])


async def test_register_notifications_sends_registration_put():
    client, link = await connected([response(0xA0)])
    await client.register_notifications()
    sent = link.sent[1]
    assert sent[0] == obex.PUT_FINAL
    assert obex.type_header("x-bt/MAP-NotificationRegistration") in sent
    assert obex.app_params([(0x0E, b"\x01")]) in sent
    assert sent.endswith(bytes([obex.END_OF_BODY, 0, 4, 0x30]))  # the spec's one filler byte


async def test_register_notifications_refused_raises():
    client, _ = await connected([response(0xC3)])
    with pytest.raises(MapError):
        await client.register_notifications()


async def test_push_returns_the_handle_the_phone_gave_the_message():
    client, _ = await connected([response(0x90), response(0xA0, obex.name_header("20000100001"))])
    assert await client.push("outbox", b"tiny") == "20000100001"


async def test_push_without_handle_returns_empty():
    client, _ = await connected([response(0x90), response(0xA0)])
    assert await client.push("outbox", b"tiny") == ""

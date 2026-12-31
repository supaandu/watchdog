"""A minimal MAP client: connect, browse folders, list and fetch messages, push a message.

Talks through any `link` with async send(bytes) and recv() -> one whole OBEX packet,
so it can be tested without Bluetooth.
"""
import struct
from typing import Protocol

import mapmsg
import obex

MAX_PACKET = 0x4000
PACKET_OVERHEAD = 3 + 5 + 3  # packet header, connection id, body header
MAX_LIST_COUNT, CHARSET, NOTIFICATION_STATUS = 0x01, 0x14, 0x0E
REGISTRATION_TYPE = "x-bt/MAP-NotificationRegistration"
FILLER = b"\x30"  # MAP requires a one-byte body on this request
MAX_PARTS = 1000  # a listing of 10 messages needs a handful
UTF8 = b"\x01"


class Link(Protocol):
    async def send(self, packet: bytes) -> None: ...
    async def recv(self) -> bytes: ...


class MapError(Exception):
    pass


class MapClient:
    def __init__(self, link: Link, target: bytes = mapmsg.MAS_TARGET):
        self.link = link
        self.target = target  # MAP by default; the generic OBEX parts also serve PBAP
        self.max_packet = MAX_PACKET
        self.connection_id = 0
        self.peer_max_packet = 255  # the OBEX minimum until the phone says otherwise

    async def _request(self, packet: bytes, step: str, connect: bool = False) -> obex.Response:
        await self.link.send(packet)
        reply = obex.parse_response(await self.link.recv(), connect=connect)
        if not (reply.ok or reply.more):
            raise MapError(f"{step} refused by the phone (code {reply.code:#x})")
        return reply

    async def connect(self) -> None:
        reply = await self._request(obex.connect(self.target, self.max_packet), "connect", True)
        if not reply.ok or reply.connection_id is None:
            raise MapError(f"connect refused by the phone (code {reply.code:#x})")
        self.connection_id = reply.connection_id
        self.peer_max_packet = min(reply.max_packet or 255, self.max_packet)

    async def disconnect(self) -> None:
        await self._request(obex.disconnect(self.connection_id), "disconnect")

    async def setpath(self, folder: str | None) -> None:
        await self._request(obex.setpath(self.connection_id, folder), f"open folder {folder or '/'}")

    async def open_messages(self) -> None:
        for folder in (None, "telecom", "msg"):
            await self.setpath(folder)

    async def get(self, headers: list[bytes]) -> obex.Response:
        reply = await self._request(obex.get(self.connection_id, headers), "get")
        body, params = reply.body, dict(reply.app_params)
        parts = 1
        while reply.more:
            parts += 1
            if parts > MAX_PARTS:
                raise MapError("the phone's reply is too long")
            reply = await self._request(obex.get(self.connection_id, []), "get")
            body += reply.body
            params.update(reply.app_params)
        return obex.Response(reply.code, body, app_params=params)

    async def folders(self) -> list[str]:
        reply = await self.get([obex.type_header("x-obex/folder-listing")])
        return mapmsg.parse_folders(reply.body)

    async def listing(self, folder: str, count: int) -> list[mapmsg.Listed]:
        params = obex.app_params([(MAX_LIST_COUNT, struct.pack(">H", count))])
        headers = [obex.name_header(folder), obex.type_header("x-bt/MAP-msg-listing"), params]
        return mapmsg.parse_listing((await self.get(headers)).body)

    async def register_notifications(self, on: bool = True) -> None:
        """Ask the phone to send new-message and sent/failed events to this PC's MNS service.

        Apple's accessory rules expect this right after connecting; iOS forgets it on disconnect."""
        headers = [obex.type_header(REGISTRATION_TYPE),
                   obex.app_params([(NOTIFICATION_STATUS, b"\x01" if on else b"\x00")])]
        await self._request(obex.put(self.connection_id, headers, FILLER, final=True), "register for alerts")

    async def push(self, folder: str, bmessage: bytes) -> str:
        """Send a bMessage; returns the handle the phone gave it ('' if it gave none)."""
        headers = [obex.name_header(folder), obex.type_header("x-bt/message"),
                   obex.app_params([(CHARSET, UTF8)])]
        at = 0
        while at < len(bmessage):
            room = self.peer_max_packet - PACKET_OVERHEAD - sum(map(len, headers))
            if room <= 0:
                raise MapError("the phone's packet size is too small")
            chunk = bmessage[at:at + room]
            reply = await self._request(obex.put(self.connection_id, headers, chunk, final=False), "send")
            if not reply.more:
                raise MapError("the phone ended the send early")
            headers, at = [], at + len(chunk)
        reply = await self._request(obex.put(self.connection_id, headers, b"", final=True), "send")
        if not reply.ok:
            raise MapError(f"send not confirmed by the phone (code {reply.code:#x})")
        return reply.name

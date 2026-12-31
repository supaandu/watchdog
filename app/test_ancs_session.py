"""Runs the real session logic against a fake phone. No Bluetooth needed."""
import asyncio
import struct
from datetime import datetime
from types import SimpleNamespace

import pytest
from winrt.windows.devices.bluetooth.genericattributeprofile import GattCommunicationStatus

import ancs_protocol as ancs
from ancs_session import AncsSession, LinkError
from test_ancs_protocol import response

OK = SimpleNamespace(status=GattCommunicationStatus.SUCCESS)


class Sink:
    def __init__(self):
        self.added, self.removed = [], []

    def on_added(self, event, attrs, arrived):
        self.added.append((event, attrs, arrived))

    def on_removed(self, uid):
        self.removed.append(uid)


def session_with(sink, replies):
    session = AncsSession(service=None, sink=sink, is_alive=lambda: True)

    async def write(_buffer, _option):
        for fragment in replies:
            session.fragments.put_nowait((fragment, datetime.now()))
        return OK
    session.control = SimpleNamespace(write_value_with_result_async=write)
    return session


def event(kind=0, flags=0, uid=9):
    return ancs.parse_event(bytes([kind, flags, 4, 1]) + struct.pack("<I", uid))


def reply(uid=9):
    return response(uid, ["com.apple.MobileSMS", "Sam", "", "hi there", "8", "20261223T180000"])


@pytest.mark.asyncio
async def test_fragmented_reply_reaches_the_sink_with_its_text():
    sink, data = Sink(), reply()
    arrived = datetime(2026, 12, 23, 18, 0, 3)
    await session_with(sink, [data[:20], data[20:]]).handle(event(), arrived)
    (got_event, attrs, got_arrived), = sink.added
    assert (got_event.uid, attrs[ancs.MESSAGE], got_arrived) == (9, "hi there", arrived)


@pytest.mark.asyncio
async def test_removed_event_needs_no_attribute_request():
    sink = Sink()
    await session_with(sink, []).handle(event(kind=2), datetime.now())
    assert (sink.added, sink.removed) == ([], [9])


@pytest.mark.asyncio
async def test_modified_event_is_passed_on_like_a_new_one():
    sink = Sink()
    await session_with(sink, [reply()]).handle(event(kind=1), datetime.now())
    assert len(sink.added) == 1


@pytest.mark.asyncio
async def test_out_of_sync_reply_restarts_the_session():
    with pytest.raises(LinkError):
        await session_with(Sink(), [reply(uid=8)]).handle(event(), datetime.now())


@pytest.mark.asyncio
async def test_pump_stops_when_the_link_drops():
    session = AncsSession(service=None, sink=Sink(), is_alive=lambda: False)
    with pytest.raises(LinkError):
        await asyncio.wait_for(session.pump(), 3)


@pytest.mark.asyncio
async def test_pump_resubscribes_after_the_pc_sleeps():
    ticks = iter([0, 1, 100])
    session = AncsSession(service=None, sink=Sink(), is_alive=lambda: True, clock=lambda: next(ticks))
    with pytest.raises(LinkError, match="pause"):
        await asyncio.wait_for(session.pump(), 5)


@pytest.mark.asyncio
async def test_failed_attribute_read_is_logged_without_text(caplog):
    session = session_with(Sink(), [])

    async def refuse(_buffer, _option):
        return SimpleNamespace(status=GattCommunicationStatus.UNREACHABLE)
    session.control = SimpleNamespace(write_value_with_result_async=refuse)
    await session.handle(event(), datetime.now())
    assert "uid=9" in caplog.text and "UNREACHABLE" in caplog.text

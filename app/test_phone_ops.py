import json
import struct

import pytest

import obex
import pbap
import phone_ops
from map_client import MapClient
from test_map_client import FakeLink, response


def size_reply(size: int) -> bytes:
    return response(0xA0, obex.app_params([(pbap.PHONEBOOK_SIZE, struct.pack(">H", size))]))


def cards_reply(names: list[str]) -> bytes:
    text = "".join(f"BEGIN:VCARD\r\nFN:{n}\r\nTEL:555 000 {i:04d}\r\nEND:VCARD\r\n"
                   for i, n in enumerate(names)).encode()
    return response(0xA0, bytes([0x49]) + struct.pack(">H", 3 + len(text)) + text)


async def client_with(replies: list[bytes], target: bytes) -> tuple[MapClient, FakeLink]:
    link = FakeLink([response(0xA0, obex.connection_id_header(3), connect=True)] + replies)
    client = MapClient(link, target=target)
    await client.connect()
    return client, link


async def test_read_contacts_pages_until_size(monkeypatch):
    monkeypatch.setattr(phone_ops, "PAGE", 2)
    client, _ = await client_with([size_reply(3), cards_reply(["a", "b"]), cards_reply(["c"])], pbap.PBAP_TARGET)
    assert [c.name for c in await phone_ops.read_contacts(client)] == ["a", "b", "c"]


async def test_read_contacts_zero_and_repeated_pages(monkeypatch):
    monkeypatch.setattr(phone_ops, "PAGE", 2)
    client, _ = await client_with([size_reply(0)], pbap.PBAP_TARGET)
    assert await phone_ops.read_contacts(client) == []
    client, _ = await client_with([response(0xA0), cards_reply(["a", "b"]), cards_reply(["a", "b"])],
                                  pbap.PBAP_TARGET)
    assert len(await phone_ops.read_contacts(client)) == 2


async def test_send_text_opens_folder_and_pushes_bmessage():
    client, link = await client_with([response(0xA0)] * 4 + [response(0x90), response(0xA0)], b"x" * 16)
    await phone_ops.send_text(client, "+1 555 123 4567", "hi")
    pushed = obex.parse_response(link.sent[5]).body
    assert b"TEL:+15551234567" in pushed and b"BEGIN:MSG\r\nhi\r\nEND:MSG" in pushed


def test_contacts_json_round_trip():
    contacts = [pbap.Contact("A", ("1", "2"))]
    assert phone_ops.contacts_from_json(phone_ops.contacts_to_json(contacts)) == contacts


@pytest.mark.parametrize("output, expected", [
    (b'{"ok": true}\n', {"ok": True}),
    (b"noise\n" + json.dumps({"ok": False, "error": "x"}).encode() + b"\n", {"ok": False, "error": "x"}),
    (b"", {"ok": False, "error": "the phone helper gave no answer", "pushing": False}),
    (b"not json", {"ok": False, "error": "the phone helper gave no answer", "pushing": False}),
])
def test_parse_result_takes_last_json_line(output, expected):
    assert phone_ops.parse_result(output) == expected


@pytest.mark.parametrize("result, status", [
    ({"ok": True}, "sent"), ({"ok": False, "unknown": True, "error": "x"}, "unknown"),
    ({"ok": False, "error": "x"}, "failed")])
def test_send_status(result, status):
    assert phone_ops.send_status(result) == status


def test_no_answer_after_pushing_started_is_unknown():
    result = phone_ops.parse_result(b'{"stage": "pushing"}\n')
    assert phone_ops.send_status(result) == "unknown"


def test_no_answer_before_pushing_is_failed():
    assert phone_ops.send_status(phone_ops.parse_result(b"")) == "failed"


def test_final_answer_wins_over_stage_line():
    assert phone_ops.parse_result(b'{"stage": "pushing"}\n{"ok": true}\n') == {"ok": True}


LISTING = (b'<MAP-msg-listing version="1.0">'
           b'<msg handle="1" subject="secret" datetime="20261223T224000" sender_name="Adrian Sorel" '
           b'sender_addressing="+15551234567" type="SMS_GSM" read="no"/>'
           b'<msg handle="2" subject="x" datetime="20261223T223900" sender_name="" '
           b'sender_addressing="a@b.com" type="SMS_GSM" read="no"/>'
           b'</MAP-msg-listing>')


async def test_read_senders_keeps_names_addresses_and_times_but_no_text():
    body = bytes([0x49]) + struct.pack(">H", 3 + len(LISTING)) + LISTING
    client, link = await client_with([response(0xA0)] * 3 + [response(0xA0, body)], b"x" * 16)
    senders = await phone_ops.read_senders(client)
    assert senders == [("Adrian Sorel", "+15551234567", "20261223T224000"), ("", "a@b.com", "20261223T223900")]
    assert b"secret" not in phone_ops.senders_to_json(senders).encode()


def test_senders_json_round_trip():
    senders = [("A", "1", "20261223T224000")]
    assert phone_ops.senders_from_json(phone_ops.senders_to_json(senders)) == senders


def listing_reply(recipients: list[str]) -> bytes:
    msgs = "".join(f'<msg handle="{i}" subject="" datetime="" sender_name="" sender_addressing="" '
                   f'recipient_addressing="{r}" read="yes"/>' for i, r in enumerate(recipients))
    body = f'<MAP-msg-listing version="1.0">{msgs}</MAP-msg-listing>'.encode()
    return response(0xA0, bytes([0x49]) + struct.pack(">H", 3 + len(body)) + body)


@pytest.mark.parametrize("listed, expected", [
    (["Al@iCloud.com", "+15551112222"], None),  # recorded exactly: no warning
    (["pat@icloud.com"], "different"),  # recorded someone else
    ([], None),  # nothing listed: the phone just doesn't say
])
async def test_an_email_send_is_checked_against_what_the_phone_recorded(listed, expected):
    client, link = await client_with([response(0xA0)] * 4 + [response(0x90), response(0xA0), listing_reply(listed)],
                                     b"x" * 16)
    warning = await phone_ops.send_text(client, "al@icloud.com", "hi")
    pushed = obex.parse_response(link.sent[5]).body
    assert b"TEL:al@icloud.com" in pushed
    assert (warning is None) if expected is None else (expected in warning)


async def test_phone_number_sends_are_not_checked():
    client, link = await client_with([response(0xA0)] * 4 + [response(0x90), response(0xA0)], b"x" * 16)
    assert await phone_ops.send_text(client, "+1 555 123 4567", "hi") is None
    assert len(link.sent) == 7  # connect, alert registration, 3 folders, 2 send packets: nothing more


async def test_a_failed_check_after_the_push_never_turns_a_send_into_not_sent():
    client, _ = await client_with([response(0xA0)] * 4 + [response(0x90), response(0xA0), response(0xC3)], b"x" * 16)
    assert await phone_ops.send_text(client, "al@icloud.com", "hi") is None  # pushed; the check just couldn't run


async def test_send_text_reports_the_handle_the_phone_gave():
    client, _ = await client_with([response(0xA0)] * 4 + [response(0x90), response(0xA0, obex.name_header("H7"))],
                                  b"x" * 16)
    handles = []
    assert await phone_ops.send_text(client, "+1 555 123 4567", "hi", on_pushed=handles.append) is None
    assert handles == ["H7"]


@pytest.fixture(autouse=True)
def no_alert_wait(monkeypatch):
    monkeypatch.setattr(phone_ops, "ALERT_WAIT_SECONDS", 0)


async def test_send_registers_for_alerts_before_pushing():
    client, link = await client_with([response(0xA0)] * 4 + [response(0x90), response(0xA0)], b"x" * 16)
    await phone_ops.send_text(client, "+1 555 123 4567", "hi")
    assert obex.type_header("x-bt/MAP-NotificationRegistration") in link.sent[1]


async def test_refused_registration_still_sends():
    client, link = await client_with([response(0xC3)] + [response(0xA0)] * 3 + [response(0x90), response(0xA0)],
                                     b"x" * 16)
    await phone_ops.send_text(client, "+1 555 123 4567", "hi")
    assert b"BEGIN:MSG\r\nhi\r\nEND:MSG" in obex.parse_response(link.sent[5]).body


async def test_waits_for_the_alert_only_when_registered_and_given_a_handle(monkeypatch):
    waits = []

    async def fake_sleep(seconds):
        waits.append(seconds)

    monkeypatch.setattr(phone_ops, "ALERT_WAIT_SECONDS", 3)
    monkeypatch.setattr(phone_ops.asyncio, "sleep", fake_sleep)
    client, _ = await client_with([response(0xA0)] * 4 + [response(0x90), response(0xA0, obex.name_header("H"))],
                                  b"x" * 16)
    await phone_ops.send_text(client, "+1 555 123 4567", "hi")
    client2, _ = await client_with([response(0xA0)] * 4 + [response(0x90), response(0xA0)], b"x" * 16)
    await phone_ops.send_text(client2, "+1 555 123 4567", "hi")
    assert waits == [3]


async def test_broken_link_during_registration_raises_before_pushing():
    class Broken:
        async def send(self, packet):
            pass

        async def recv(self):
            raise TimeoutError

    from map_client import MapClient
    client = MapClient(Broken())
    marks = []
    with pytest.raises(TimeoutError):
        await phone_ops.send_text(client, "+1 555 123 4567", "hi", before_push=lambda: marks.append("push"))
    assert marks == []  # never pushed, so the window can say "not sent"


async def test_before_push_runs_just_before_the_push():
    client, link = await client_with([response(0xA0)] * 4 + [response(0x90), response(0xA0)], b"x" * 16)
    marks = []
    await phone_ops.send_text(client, "+1 555 123 4567", "hi", before_push=lambda: marks.append(len(link.sent)))
    assert marks == [5]  # after connect, registration and 3 folders


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def time(self):
        return self.now

    async def sleep(self, seconds):
        self.now += seconds


@pytest.fixture
def clock(monkeypatch):
    fake = FakeClock()
    monkeypatch.setattr(phone_ops, "ALERT_WAIT_SECONDS", 3)
    monkeypatch.setattr(phone_ops, "_now", fake.time)
    monkeypatch.setattr(phone_ops.asyncio, "sleep", fake.sleep)
    return fake


def pushed_with_handle():
    return [response(0xA0)] * 4 + [response(0x90), response(0xA0, obex.name_header("H"))]


def near(value, target):
    return target <= value < target + 2 * phone_ops.ALERT_POLL_SECONDS


async def test_alert_wait_ends_as_soon_as_the_alert_is_seen(clock):
    asked = []

    def seen(handle):
        asked.append(handle)
        return clock.now >= 1.0

    client, _ = await client_with(pushed_with_handle(), b"x" * 16)
    await phone_ops.send_text(client, "+1 555 123 4567", "hi", alert_seen=seen)
    assert near(clock.now, 1.0)
    assert set(asked) == {"H"}


async def test_alert_wait_gives_up_after_the_limit(clock):
    client, _ = await client_with(pushed_with_handle(), b"x" * 16)
    await phone_ops.send_text(client, "+1 555 123 4567", "hi", alert_seen=lambda handle: False)
    assert near(clock.now, 3.0)


async def test_alert_already_there_means_no_wait(clock):
    client, _ = await client_with(pushed_with_handle(), b"x" * 16)
    await phone_ops.send_text(client, "+1 555 123 4567", "hi", alert_seen=lambda handle: True)
    assert clock.now == 0.0


async def test_a_failed_look_counts_as_not_seen_yet(clock):
    def flaky(handle):
        if clock.now < 0.5:
            raise OSError("database is locked")
        return True

    client, _ = await client_with(pushed_with_handle(), b"x" * 16)
    assert await phone_ops.send_text(client, "+1 555 123 4567", "hi", alert_seen=flaky) is None
    assert near(clock.now, 0.5)


async def test_always_failing_look_waits_the_limit_and_still_sends(clock):
    def broken(handle):
        raise OSError("database is locked")

    client, _ = await client_with(pushed_with_handle(), b"x" * 16)
    assert await phone_ops.send_text(client, "+1 555 123 4567", "hi", alert_seen=broken) is None
    assert near(clock.now, 3.0)


async def test_email_send_keeps_the_full_wait_before_reading_back(clock):
    client, _ = await client_with(pushed_with_handle() + [response(0xA0)], b"x" * 16)
    await phone_ops.send_text(client, "al@icloud.com", "hi", alert_seen=lambda handle: True)
    assert clock.now == 3.0

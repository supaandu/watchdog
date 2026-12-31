import advertise


class FakeRecord:
    started = 0

    def __init__(self, *_args):
        self.stopped = False

    async def start(self):
        FakeRecord.started += 1

    def stop(self):
        self.stopped = True


async def test_ensure_starts_each_record_once_and_stop_clears(monkeypatch):
    FakeRecord.started = 0
    monkeypatch.setattr(advertise, "MnsServer", FakeRecord)

    async def fake_advertised(*_args):
        FakeRecord.started += 1
        return FakeRecord()
    monkeypatch.setattr(advertise.Advertised, "start", staticmethod(fake_advertised))
    records = advertise.CarKitRecords(lambda kind: None)
    await records.ensure()
    await records.ensure()
    assert FakeRecord.started == 2
    mns, pce = records.mns, records.pce
    records.stop()
    assert mns.stopped and pce.stopped and records.mns is None


async def test_ensure_retries_only_what_failed(monkeypatch):
    monkeypatch.setattr(advertise, "MnsServer", FakeRecord)
    calls = []

    async def flaky(*_args):
        calls.append(1)
        if len(calls) == 1:
            raise OSError("radio off")
        return FakeRecord()
    monkeypatch.setattr(advertise.Advertised, "start", staticmethod(flaky))
    records = advertise.CarKitRecords(lambda kind: None)
    try:
        await records.ensure()
    except OSError:
        pass
    first_mns = records.mns
    await records.ensure()
    assert records.mns is first_mns and records.pce is not None


class ScriptedLink:
    """Stands in for BluetoothLink on an accepted MNS socket: replays the phone's requests."""

    def __init__(self, requests):
        self.requests, self.sent, self.closed = list(requests), [], False

    def __call__(self, socket, **kwargs):
        return self

    async def recv(self):
        if not self.requests:
            raise ConnectionError("closed")
        return self.requests.pop(0)

    async def send(self, packet):
        self.sent.append(packet)

    def close(self):
        self.closed = True


def _req(opcode, payload=b""):
    import struct
    return bytes([opcode]) + struct.pack(">H", 3 + len(payload)) + payload


async def test_mns_session_parses_event_reports(monkeypatch):
    import mns
    import obex
    report = (b'<MAP-event-report version="1.0"><event type="NewMessage" handle="1" '
              b'folder="TELECOM/MSG/INBOX" msg_type="SMS_GSM"/></MAP-event-report>')
    body = obex._bytes_header(obex.END_OF_BODY, report)
    script = ScriptedLink([_req(obex.CONNECT, bytes([0x10, 0, 0x10, 0])), _req(obex.PUT_FINAL, body),
                           _req(obex.PUT_FINAL, obex._bytes_header(obex.END_OF_BODY, b"<junk")),
                           _req(obex.DISCONNECT)])
    monkeypatch.setattr(advertise, "BluetoothLink", script)
    seen = []
    server = advertise.MnsServer(lambda kind, events=(): seen.append((kind, events)))
    await server._session(object())
    assert seen == [("connect", ()), ("event", (mns.Event("NewMessage", "1", "inbox", "SMS_GSM"),)),
                    ("unreadable-event", ()), ("disconnect", ())]
    assert script.closed and all(p[0] == obex.SUCCESS for p in script.sent)

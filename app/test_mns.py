import struct

import mns
import obex


def request(opcode: int, payload: bytes = b"") -> bytes:
    return bytes([opcode]) + struct.pack(">H", 3 + len(payload)) + payload


def test_profile_descriptor_is_map_version_1_4():
    assert mns.sdp_attributes()[0x0009] == bytes.fromhex("3508 3506 191134 090104")


def test_service_name_is_text_element():
    name = mns.sdp_attributes()[0x0100]
    assert name[0] == 0x25 and name[2:] == mns.SERVICE_NAME.encode()
    assert name[1] == len(mns.SERVICE_NAME)


def test_supported_features_is_uint32():
    assert mns.sdp_attributes()[0x0317] == bytes([0x0A]) + struct.pack(">I", mns.FEATURES)


def test_connect_is_accepted_with_connection_id_and_who():
    target = obex._bytes_header(obex.TARGET, mns.MNS_TARGET)
    reply, kind = mns.answer(request(obex.CONNECT, bytes([0x10, 0, 0x10, 0]) + target))
    assert kind == "connect"
    parsed = obex.parse_response(reply, connect=True)
    assert parsed.ok and parsed.connection_id == mns.CONNECTION_ID
    assert obex._bytes_header(obex.WHO, mns.MNS_TARGET) in reply


def test_event_parts_continue_until_final():
    assert mns.answer(request(obex.PUT))[0] == bytes([obex.CONTINUE, 0, 3])
    assert mns.answer(request(obex.PUT_FINAL)) == (bytes([obex.SUCCESS, 0, 3]), "event")


def test_disconnect_is_accepted():
    assert mns.answer(request(obex.DISCONNECT)) == (bytes([obex.SUCCESS, 0, 3]), "disconnect")


def test_other_requests_are_not_implemented():
    assert mns.answer(request(obex.GET_FINAL))[0] == bytes([0xD1, 0, 3])


REPORT = (b'<MAP-event-report version="1.0">'
          b'<event type="NewMessage" handle="20000100003" folder="TELECOM/MSG/INBOX" msg_type="SMS_GSM"/>'
          b'<event type="SendingSuccess" handle="20000100001" folder="telecom/msg/sent" msg_type="SMS_GSM"/>'
          b'</MAP-event-report>')


def put(final: bool, chunk: bytes) -> bytes:
    body = obex._bytes_header(obex.END_OF_BODY if final else obex.BODY, chunk)
    headers = obex.connection_id_header(mns.CONNECTION_ID) + obex.type_header("x-bt/MAP-event-report")
    return request(obex.PUT_FINAL if final else obex.PUT, headers + body)


def test_event_report_is_parsed():
    events = mns.parse_event_report(REPORT)
    assert events == (mns.Event("NewMessage", "20000100003", "inbox", "SMS_GSM"),
                      mns.Event("SendingSuccess", "20000100001", "sent", "SMS_GSM"))


def test_event_report_rejects_other_xml_and_dtds():
    import pytest
    with pytest.raises(ValueError):
        mns.parse_event_report(b"<other/>")
    with pytest.raises(ValueError):
        mns.parse_event_report(b'<!DOCTYPE x [<!ENTITY a "b">]><MAP-event-report/>')


def test_collector_joins_parts_into_one_report():
    collector = mns.EventCollector()
    assert collector.add(put(False, REPORT[:40])) is None
    assert collector.add(put(True, REPORT[40:])) == REPORT
    assert collector.add(put(True, b"")) == b""  # starts afresh after each report


def test_collector_ignores_non_put_requests():
    collector = mns.EventCollector()
    assert collector.add(request(obex.DISCONNECT)) is None


def test_collector_caps_runaway_reports():
    collector = mns.EventCollector()
    import pytest
    with pytest.raises(ValueError):
        for _ in range(100):
            collector.add(put(False, b"x" * 2000))

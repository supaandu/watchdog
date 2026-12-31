import struct

import pytest

import obex


def test_connect_packet_has_version_flags_size_and_target():
    target = bytes(range(16))
    packet = obex.connect(target, max_packet=0x2000)
    assert packet[0] == 0x80
    assert struct.unpack(">H", packet[1:3])[0] == len(packet)
    assert packet[3:7] == bytes([0x10, 0x00, 0x20, 0x00])
    assert packet[7:] == bytes([0x46, 0x00, 19]) + target


def test_name_header_is_utf16_with_terminator():
    assert obex.name_header("ab") == bytes([0x01, 0x00, 9, 0, 0x61, 0, 0x62, 0, 0])


def test_empty_name_header_has_no_terminator():
    assert obex.name_header("") == bytes([0x01, 0x00, 3])


def test_type_header_is_ascii_with_terminator():
    assert obex.type_header("x-bt/message") == bytes([0x42, 0x00, 16]) + b"x-bt/message\x00"


def test_connection_id_header_is_four_bytes():
    assert obex.connection_id_header(7) == bytes([0xCB, 0, 0, 0, 7])


def test_app_params_are_tag_length_value():
    params = obex.app_params([(0x01, struct.pack(">H", 10)), (0x14, b"\x01")])
    assert params == bytes([0x4C, 0x00, 10, 0x01, 2, 0, 10, 0x14, 1, 1])


def test_setpath_to_child_does_not_create():
    packet = obex.setpath(5, "msg")
    assert packet[0] == 0x85
    assert packet[3:5] == bytes([0x02, 0x00])
    assert packet[5:] == obex.connection_id_header(5) + obex.name_header("msg")


def test_setpath_to_root_sends_empty_name():
    assert obex.setpath(5, None)[5:] == obex.connection_id_header(5) + obex.name_header("")


def test_get_is_final_and_carries_headers():
    packet = obex.get(1, [obex.type_header("t")])
    assert packet[0] == 0x83
    assert packet[3:] == obex.connection_id_header(1) + obex.type_header("t")


def test_put_marks_only_the_last_chunk_final():
    first = obex.put(1, [obex.name_header("outbox")], b"abc", final=False)
    last = obex.put(1, [], b"", final=True)
    assert first[0] == 0x02 and first.endswith(bytes([0x48, 0, 6]) + b"abc")
    assert last[0] == 0x82 and last.endswith(bytes([0x49, 0, 3]))


def test_parse_connect_response_reads_connection_id():
    body = bytes([0x10, 0, 0x10, 0]) + obex.connection_id_header(42) + bytes([0x4A, 0, 5, 1, 2])
    packet = bytes([0xA0]) + struct.pack(">H", 3 + len(body)) + body
    response = obex.parse_response(packet, connect=True)
    assert response.code == 0xA0
    assert response.connection_id == 42
    assert response.max_packet == 0x1000


def test_parse_response_joins_body_chunks():
    headers = bytes([0x48, 0, 5, 0x61, 0x62]) + bytes([0x49, 0, 4, 0x63])
    packet = bytes([0x90]) + struct.pack(">H", 3 + len(headers)) + headers
    response = obex.parse_response(packet)
    assert response.code == 0x90
    assert response.body == b"abc"
    assert not response.ok and response.more


def test_parse_response_reads_app_params():
    headers = obex.app_params([(0x12, struct.pack(">H", 3))])
    packet = bytes([0xA0]) + struct.pack(">H", 3 + len(headers)) + headers
    assert obex.parse_response(packet).app_params == {0x12: b"\x00\x03"}


def test_parse_response_rejects_wrong_length():
    with pytest.raises(ValueError):
        obex.parse_response(bytes([0xA0, 0, 9]))


def test_packet_length_reads_header():
    assert obex.packet_length(bytes([0xA0, 0x01, 0x00])) == 256


def test_parse_short_connect_refusal_keeps_code():
    response = obex.parse_response(bytes([0xC3, 0, 3]), connect=True)
    assert response.code == 0xC3 and response.max_packet is None


def test_parse_truncated_connection_id_is_value_error():
    with pytest.raises(ValueError):
        obex.parse_response(bytes([0xA0, 0, 5, 0xCB, 0]))


def test_response_name_header_is_decoded():
    header = obex.name_header("0042")
    packet = bytes([0xA0, 0, 3 + len(header)]) + header
    assert obex.parse_response(packet).name == "0042"


def test_response_without_name_has_empty_name():
    assert obex.parse_response(bytes([0xA0, 0, 3])).name == ""

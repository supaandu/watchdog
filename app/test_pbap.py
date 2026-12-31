import struct

import pbap

CARDS = (
    "BEGIN:VCARD\r\nVERSION:3.0\r\nFN:Sam Lee\r\nN:Lee;Sam;;;\r\n"
    "TEL;TYPE=CELL:+1 (555) 123-4567\r\nTEL;TYPE=HOME:555 000 1111\r\nEND:VCARD\r\n"
    "BEGIN:VCARD\r\nVERSION:3.0\r\nN:Ng;Jo;;;\r\nFN:\r\nEND:VCARD\r\n"
    "BEGIN:VCARD\r\nVERSION:3.0\r\nFN:Dr. Very Long\r\n  Name\\, Jr.\r\nTEL:911\r\nEND:VCARD\r\n"
)


def test_parse_reads_names_and_numbers():
    contacts = pbap.parse_vcards(CARDS.encode())
    assert contacts[0] == pbap.Contact("Sam Lee", ("+1 (555) 123-4567", "555 000 1111"))


def test_parse_builds_name_from_n_when_fn_is_empty():
    assert pbap.parse_vcards(CARDS.encode())[1] == pbap.Contact("Jo Ng", ())


def test_parse_unfolds_lines_and_unescapes():
    assert pbap.parse_vcards(CARDS.encode())[2].name == "Dr. Very Long Name, Jr."


def test_parse_ignores_text_outside_cards():
    assert pbap.parse_vcards(b"junk\r\nEND:VCARD\r\n") == []


def test_parse_accepts_bare_newlines():
    data = b"BEGIN:VCARD\nFN:A\nTEL:123\nEND:VCARD\n"
    assert pbap.parse_vcards(data) == [pbap.Contact("A", ("123",))]


def test_pull_params_ask_for_vcard3_with_name_and_phone_only():
    params = dict(pbap.pull_params(count=50, offset=100))
    assert params[pbap.FORMAT] == b"\x01"
    assert params[pbap.MAX_LIST_COUNT] == struct.pack(">H", 50)
    assert params[pbap.LIST_START_OFFSET] == struct.pack(">H", 100)
    assert params[pbap.PROPERTY_SELECTOR] == struct.pack(">Q", 0x87)


def test_size_from_params():
    assert pbap.phonebook_size({pbap.PHONEBOOK_SIZE: b"\x01\x2c"}) == 300
    assert pbap.phonebook_size({}) is None


def test_mask_number_keeps_last_four_digits():
    assert pbap.mask_number("+1 (555) 123-4567") == "•••4567"
    assert pbap.mask_number("12") == "••"
    assert pbap.mask_number("1234567") == "•••4567"


def test_pce_record_is_pbap_1_2():
    assert pbap.pce_sdp_attributes()[0x0009] == bytes.fromhex("3508 3506 191130 090102")


def test_parse_reads_grouped_properties():
    data = b"BEGIN:VCARD\r\nFN:Al\r\nitem1.TEL;type=pref:555 222 3333\r\nitem1.X-ABLabel:work\r\nEND:VCARD\r\n"
    assert pbap.parse_vcards(data)[0].numbers == ("555 222 3333",)


def test_parse_unfolds_before_decoding_utf8():
    data = "BEGIN:VCARD\r\nFN:Ren\u00e9\r\nEND:VCARD\r\n".encode()
    split = data.replace(b"\xc3\xa9", b"\xc3\r\n \xa9")
    assert pbap.parse_vcards(split)[0].name == "Ren\u00e9"


def test_parse_decodes_quoted_printable_with_soft_breaks():
    data = (b"BEGIN:VCARD\r\nVERSION:2.1\r\nFN;CHARSET=UTF-8;ENCODING=QUOTED-PRINTABLE:Ren=C3=A9 Lo=\r\n"
            b"ng\r\nEND:VCARD\r\n")
    assert pbap.parse_vcards(data)[0].name == "Ren\u00e9 Long"


def test_parse_keeps_escaped_semicolons_inside_n_parts():
    data = b"BEGIN:VCARD\r\nN:A\\;B;Bob;;;\r\nEND:VCARD\r\n"
    assert pbap.parse_vcards(data)[0].name == "Bob A;B"


def test_unescape_handles_backslash_and_newline():
    data = b"BEGIN:VCARD\r\nFN:a\\\\b\\nc\r\nEND:VCARD\r\n"
    assert pbap.parse_vcards(data)[0].name == "a\\b c"


def test_mask_number_hides_short_numbers_entirely():
    assert pbap.mask_number("12345") == "•••••"


def test_mask_digits_hides_numbers_inside_names():
    assert pbap.mask_digits("+1 555 000 1111") == "•••1111"
    assert pbap.mask_digits("Mom 555-123-4567 cell") == "Mom •••4567 cell"
    assert pbap.mask_digits("Sam 2") == "Sam 2"


def test_mobile_numbers_come_first():
    data = (b"BEGIN:VCARD\r\nFN:Al\r\nTEL;TYPE=HOME:111 111 1111\r\nTEL;TYPE=WORK:222 222 2222\r\n"
            b"item1.TEL;type=IPHONE;type=pref:333 333 3333\r\nTEL;TYPE=CELL:444 444 4444\r\nEND:VCARD\r\n")
    assert pbap.parse_vcards(data)[0].numbers == (
        "333 333 3333", "444 444 4444", "111 111 1111", "222 222 2222")

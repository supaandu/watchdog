import pytest

import mapmsg

LISTING = """<?xml version="1.0" encoding="UTF-8"?>
<MAP-msg-listing version="1.0">
  <msg handle="0400000000000A1" subject="See you at 7" datetime="20261223T183000"
       sender_name="Sam" sender_addressing="+15551234567" recipient_addressing=""
       type="SMS_GSM" size="12" read="no" sent="no"/>
  <msg handle="0400000000000A2" subject="ok" datetime="20261223T183100"
       type="SMS_GSM" read="yes"/>
</MAP-msg-listing>"""


def test_parse_listing_reads_each_message():
    items = mapmsg.parse_listing(LISTING.encode())
    assert [i.handle for i in items] == ["0400000000000A1", "0400000000000A2"]
    first = items[0]
    assert first.subject == "See you at 7"
    assert first.sender == "Sam"
    assert first.address == "+15551234567"
    assert first.datetime == "20261223T183000"
    assert first.read is False
    assert items[1].sender == "" and items[1].read is True


def test_parse_listing_rejects_other_xml():
    with pytest.raises(ValueError):
        mapmsg.parse_listing(b"<other/>")


def test_parse_listing_refuses_entity_declarations():
    with pytest.raises(ValueError):
        mapmsg.parse_listing(b'<!DOCTYPE x [<!ENTITY a "b">]><MAP-msg-listing/>')


def test_parse_folders_lists_names():
    xml = b'<folder-listing version="1.0"><folder name="inbox"/><folder name="sent"/></folder-listing>'
    assert mapmsg.parse_folders(xml) == ["inbox", "sent"]


def test_bmessage_counts_length_of_msg_block():
    text = mapmsg.build_bmessage("+15550000000", "hi there")
    lines = text.split("\r\n")
    assert lines[0] == "BEGIN:BMSG" and "TEL:+15550000000" in lines
    block = "BEGIN:MSG\r\nhi there\r\nEND:MSG\r\n"
    assert f"LENGTH:{len(block.encode())}" in lines
    assert block in text
    assert text.endswith("END:BMSG\r\n")


def test_bmessage_length_counts_bytes_not_characters():
    text = mapmsg.build_bmessage("+15550000000", "é")
    assert "LENGTH:24" in text


@pytest.mark.parametrize("address", ["", "12;34", "1\r\nEND:VCARD"])
def test_bmessage_rejects_bad_address(address):
    with pytest.raises(ValueError):
        mapmsg.build_bmessage(address, "hi")


@pytest.mark.parametrize("text", ["", "a\r\nEND:MSG\r\nb"])
def test_bmessage_rejects_bad_text(text):
    with pytest.raises(ValueError):
        mapmsg.build_bmessage("+15550000000", text)


def test_message_text_reads_body_and_sender():
    raw = ("BEGIN:BMSG\r\nVERSION:1.0\r\nSTATUS:UNREAD\r\nTYPE:SMS_GSM\r\nFOLDER:telecom/msg/inbox\r\n"
           "BEGIN:VCARD\r\nVERSION:2.1\r\nN:Sam\r\nTEL:+15551234567\r\nEND:VCARD\r\n"
           "BEGIN:BENV\r\nBEGIN:BBODY\r\nCHARSET:UTF-8\r\nLENGTH:30\r\n"
           "BEGIN:MSG\r\nline one\r\nline two\r\nEND:MSG\r\nEND:BBODY\r\nEND:BENV\r\nEND:BMSG\r\n")
    message = mapmsg.parse_bmessage(raw.encode())
    assert message.text == "line one\nline two"
    assert message.sender == "+15551234567"
    assert message.folder == "telecom/msg/inbox"


def test_parse_folders_accepts_standard_doctype():
    xml = (b'<?xml version="1.0"?>\n<!DOCTYPE folder-listing SYSTEM "obex-folder-listing.dtd">\n'
           b'<folder-listing version="1.0"><folder name="inbox"/></folder-listing>')
    assert mapmsg.parse_folders(xml) == ["inbox"]


@pytest.mark.parametrize("data", [b"", b"<MAP-msg-listing", b'<!DOCTYPE x [<!ELEMENT a ANY>]><x/>'])
def test_parse_listing_turns_bad_xml_into_value_error(data):
    with pytest.raises(ValueError):
        mapmsg.parse_listing(data)


@pytest.mark.parametrize("raw, number", [("+1 (555) 123-4567", "+15551234567"), ("555.123.4567", "5551234567")])
def test_normalize_number_strips_punctuation(raw, number):
    assert mapmsg.normalize_number(raw) == number


@pytest.mark.parametrize("raw", ["...", "   ", "(-)", "12", "a@b.com", "+1555abc", "+" + "1" * 16])
def test_normalize_number_rejects_non_numbers(raw):
    with pytest.raises(ValueError):
        mapmsg.normalize_number(raw)


def test_bmessage_recipient_vcard_has_name_and_clean_number():
    lines = mapmsg.build_bmessage("+1 (555) 000-0000", "hi").split("\r\n")
    assert lines[lines.index("VERSION:2.1") + 1] == "N:"
    assert "TEL:+15550000000" in lines


import pytest  # noqa: E402

from mapmsg import build_group_bmessage  # noqa: E402


def test_group_bmessage_lists_every_recipient_once_in_the_envelope():
    text = build_group_bmessage(["+1 (555) 123-4567", "5559990000"], "hi all")
    lines = text.split("\r\n")
    assert lines.count("BEGIN:VCARD") == 2 and "TEL:+15551234567" in lines and "TEL:5559990000" in lines
    benv, bbody = lines.index("BEGIN:BENV"), lines.index("BEGIN:BBODY")
    assert all(benv < i < bbody for i, l in enumerate(lines) if l.startswith("TEL:"))
    block = text[text.index("BEGIN:MSG"):text.index("END:BBODY")]
    assert f"LENGTH:{len(block.encode())}" in lines


@pytest.mark.parametrize("numbers", [["+15551234567"], [], ["+15551234567", "15551234567"], ["+15551234567", "abc"]])
def test_group_bmessage_refuses_fewer_than_two_distinct_valid_numbers(numbers):
    with pytest.raises(ValueError):
        build_group_bmessage(numbers, "hi")


def test_group_bmessage_refuses_bad_text():
    with pytest.raises(ValueError):
        build_group_bmessage(["+15551234567", "+15559990000"], "a\r\nEND:MSG\r\nb")


def test_phone_number_bmessage_is_unchanged_no_sender_card():
    text = mapmsg.build_bmessage("+15550000000", "hi")
    assert text.split("\r\n")[:11] == ["BEGIN:BMSG", "VERSION:1.0", "STATUS:READ", "TYPE:SMS_GSM",
                                       "FOLDER:telecom/msg/outbox", "BEGIN:BENV", "BEGIN:VCARD", "VERSION:2.1",
                                       "N:", "TEL:+15550000000", "END:VCARD"]


def test_email_bmessage_has_an_empty_sender_card_and_the_email_in_tel():
    lines = mapmsg.build_bmessage(" Al@iCloud.com ", "hi").split("\r\n")
    benv = lines.index("BEGIN:BENV")
    assert lines[5:benv] == ["BEGIN:VCARD", "VERSION:2.1", "N:", "TEL:", "END:VCARD"]  # sender card, outside BENV
    recipient = lines[benv + 1:lines.index("END:VCARD", benv)]
    assert recipient == ["BEGIN:VCARD", "VERSION:2.1", "N:al@icloud.com", "FN:al@icloud.com", "TEL:al@icloud.com"]
    assert "TYPE:SMS_GSM" in lines


@pytest.mark.parametrize("address", ["al@icloud", "al@icloud.com\r\nTEL:5551234567", "a,b@c.com"])
def test_email_bmessage_rejects_anything_but_one_clean_address(address):
    with pytest.raises(ValueError):
        mapmsg.build_bmessage(address, "hi")


def test_listing_keeps_the_recipient():
    xml = (b'<MAP-msg-listing version="1.0"><msg handle="1" subject="s" datetime="20261228T010000" '
           b'sender_name="" sender_addressing="" recipient_addressing="al@icloud.com" read="yes"/></MAP-msg-listing>')
    assert mapmsg.parse_listing(xml)[0].recipient == "al@icloud.com"

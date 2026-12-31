"""PBAP (Phone Book Access Profile): request parameters and vCard parsing. Pure, no I/O.

The iPhone is the server (PSE). This PC is the client (PCE) and must advertise a PCE record
before the phone offers its "Sync Contacts" switch.
"""
import quopri
import re
import struct
from dataclasses import dataclass

PBAP_TARGET = bytes.fromhex("796135f0f0c511d809660800200c9a66")
PSE_SERVICE, PCE_SERVICE, PBAP_PROFILE, PBAP_VERSION = 0x112F, 0x112E, 0x1130, 0x0102
SERVICE_NAME = "Watchdog contacts"
PHONEBOOK = "telecom/pb.vcf"
PHONEBOOK_TYPE = "x-bt/phonebook"

MAX_LIST_COUNT, LIST_START_OFFSET, PROPERTY_SELECTOR, FORMAT, PHONEBOOK_SIZE = (
    0x04, 0x05, 0x06, 0x07, 0x08)
VCARD_30 = b"\x01"
VERSION_FN_N_TEL = 0x87  # property bits 0 (VERSION), 1 (FN), 2 (N), 7 (TEL)


@dataclass(frozen=True)
class Contact:
    name: str
    numbers: tuple[str, ...]


def _sequence(*items: bytes) -> bytes:
    body = b"".join(items)
    return bytes([0x35, len(body)]) + body


def pce_sdp_attributes() -> dict[int, bytes]:
    profile = _sequence(_sequence(bytes([0x19]) + struct.pack(">H", PBAP_PROFILE),
                                  bytes([0x09]) + struct.pack(">H", PBAP_VERSION)))
    name = SERVICE_NAME.encode()
    return {0x0009: profile, 0x0100: bytes([0x25, len(name)]) + name}


def pull_params(count: int, offset: int = 0) -> list[tuple[int, bytes]]:
    return [(FORMAT, VCARD_30), (PROPERTY_SELECTOR, struct.pack(">Q", VERSION_FN_N_TEL)),
            (MAX_LIST_COUNT, struct.pack(">H", count)),
            (LIST_START_OFFSET, struct.pack(">H", offset))]


def phonebook_size(params: dict[int, bytes]) -> int | None:
    value = params.get(PHONEBOOK_SIZE)
    return struct.unpack(">H", value)[0] if value and len(value) == 2 else None


ESCAPE = re.compile(r"\\(.)")
UNESCAPED_SEMICOLON = re.compile(r"(?<!\\);")
FOLD_BYTES = re.compile(rb"\r?\n[ \t]")
MOBILE_TYPES = ("IPHONE", "CELL", "MOBILE")
NUMBER_IN_TEXT = re.compile(r"\+?\d(?:[\d ().\-]*\d){4,}")


def _unescape(value: str) -> str:
    return ESCAPE.sub(lambda m: " " if m.group(1) in "nN" else m.group(1), value)


def _name_from_n(value: str) -> str:
    parts = [_unescape(p).strip() for p in UNESCAPED_SEMICOLON.split(value)]
    family, given = (parts + ["", ""])[:2]
    return " ".join(p for p in (given, family) if p)


def _contact(lines: list[str]) -> Contact:
    full, structured, numbers = "", "", []
    for line in lines:
        key, _, value = line.partition(":")
        prop = key.split(";")[0].rsplit(".", 1)[-1].upper()  # drop "item1." groups
        if prop == "FN":
            full = _unescape(value).strip()
        elif prop == "N":
            structured = _name_from_n(value)
        elif prop == "TEL" and value.strip():
            mobile = any(kind in key.upper() for kind in MOBILE_TYPES)
            numbers.append((0 if mobile else 1, value.strip()))
    numbers.sort(key=lambda pair: pair[0])  # stable: mobile numbers first, else phone order
    return Contact(full or structured, tuple(number for _, number in numbers))


def _is_quoted_printable(line: bytes) -> bool:
    return b"QUOTED-PRINTABLE" in line.partition(b":")[0].upper()


def _decode_line(line: bytes) -> str:
    if not _is_quoted_printable(line):
        return line.decode("utf-8", errors="replace")
    key, _, value = line.partition(b":")
    return key.decode("ascii", errors="replace") + ":" + quopri.decodestring(value).decode(
        "utf-8", errors="replace")


def _lines(data: bytes) -> list[str]:
    """Unfold (as bytes, so split UTF-8 survives), join QP soft breaks, then decode."""
    raw = re.split(rb"\r?\n", FOLD_BYTES.sub(b"", data))
    lines: list[bytes] = []
    for line in raw:
        if lines and _is_quoted_printable(lines[-1]) and lines[-1].endswith(b"="):
            lines[-1] = lines[-1][:-1] + line
        else:
            lines.append(line)
    return [_decode_line(line) for line in lines]


def parse_vcards(data: bytes) -> list[Contact]:
    contacts, card = [], None
    for line in _lines(data):
        upper = line.strip().upper()
        if upper == "BEGIN:VCARD":
            card = []
        elif upper == "END:VCARD":
            if card is not None:
                contacts.append(_contact(card))
            card = None
        elif card is not None:
            card.append(line)
    return contacts


def mask_number(number: str) -> str:
    digits = re.sub(r"\D", "", number)
    return "•••" + digits[-4:] if len(digits) > 6 else "•" * len(digits)


def mask_digits(text: str) -> str:
    """Mask phone-number-like runs inside free text such as a contact name."""
    return NUMBER_IN_TEXT.sub(lambda m: mask_number(m.group()), text)

"""MAP message formats: folder and message listings (XML) and bMessage. Pure, no I/O."""
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass

MAS_TARGET = bytes.fromhex("bb582b40420c11dbb0de0800200c9a66")  # MAP Message Access Service
PUNCTUATION = re.compile(r"[ ()\-.]")
NUMBER = re.compile(r"\+?[0-9]{3,15}")
INTERNAL_DTD = re.compile(rb"<!DOCTYPE[^>]*\[")


@dataclass(frozen=True)
class Listed:
    handle: str
    subject: str
    datetime: str
    sender: str
    address: str
    read: bool
    recipient: str = ""  # who a sent message went to, as the phone recorded it


@dataclass(frozen=True)
class Message:
    text: str
    sender: str
    folder: str


def _root(data: bytes, tag: str) -> ET.Element:
    if b"<!ENTITY" in data or INTERNAL_DTD.search(data):
        raise ValueError("listing declares its own DTD")
    try:
        root = ET.fromstring(data)
    except ET.ParseError as error:
        raise ValueError(f"listing is not valid XML: {error}") from error
    if root.tag != tag:
        raise ValueError(f"expected <{tag}>, got <{root.tag}>")
    return root


def parse_listing(data: bytes) -> list[Listed]:
    return [
        Listed(handle=m.get("handle", ""), subject=m.get("subject", ""),
               datetime=m.get("datetime", ""), sender=m.get("sender_name", ""),
               address=m.get("sender_addressing", ""), read=m.get("read", "no") == "yes",
               recipient=m.get("recipient_addressing", ""))
        for m in _root(data, "MAP-msg-listing").iter("msg")]


def parse_folders(data: bytes) -> list[str]:
    return [f.get("name", "") for f in _root(data, "folder-listing").iter("folder")]


def normalize_number(raw: str) -> str:
    """'+1 (555) 123-4567' -> '+15551234567'. Raises ValueError if it is not a phone number."""
    number = PUNCTUATION.sub("", raw)
    if not NUMBER.fullmatch(number):
        raise ValueError("not a phone number (digits, optional leading +)")
    return number


# iOS needs an (empty) sender card before the envelope when the recipient is an email: without
# it, iOS drops the first 2 characters of the address. The email goes in TEL, as iOS expects.
SENDER_CARD = ["BEGIN:VCARD", "VERSION:2.1", "N:", "TEL:", "END:VCARD"]


def build_bmessage(address: str, text: str) -> str:
    """A bMessage asking the phone to send `text` to a phone number or an email address (Apple ID)."""
    from address import email_of  # address builds on this module; imported here to avoid a cycle
    email = email_of(address)
    if email is not None:
        recipient = ["BEGIN:VCARD", "VERSION:2.1", f"N:{email}", f"FN:{email}", f"TEL:{email}", "END:VCARD"]
        return _envelope(recipient, text, sender=SENDER_CARD)
    return _bmessage([normalize_number(address)], text)


def build_group_bmessage(addresses: list[str], text: str) -> str:
    """One bMessage to several numbers (the MAP envelope may list many recipients).

    What the iPhone does with it (existing group thread, new group, or separate texts) is
    exactly what the group trial finds out.
    """
    numbers = [normalize_number(a) for a in addresses]
    digits = {n.lstrip("+")[-10:] for n in numbers}
    if len(numbers) < 2 or len(digits) != len(numbers):
        raise ValueError("a group message needs at least two different numbers")
    return _bmessage(numbers, text)


def _bmessage(numbers: list[str], text: str) -> str:
    recipients = [line for n in numbers for line in ("BEGIN:VCARD", "VERSION:2.1", "N:", f"TEL:{n}", "END:VCARD")]
    return _envelope(recipients, text)


def _envelope(recipients: list[str], text: str, sender: list[str] = ()) -> str:
    if not text or "END:MSG" in text:
        raise ValueError("message text is empty or contains a reserved line")
    body = text.replace("\r\n", "\n").replace("\n", "\r\n")
    block = f"BEGIN:MSG\r\n{body}\r\nEND:MSG\r\n"
    lines = ["BEGIN:BMSG", "VERSION:1.0", "STATUS:READ", "TYPE:SMS_GSM", "FOLDER:telecom/msg/outbox", *sender,
             "BEGIN:BENV", *recipients, "BEGIN:BBODY", "CHARSET:UTF-8", f"LENGTH:{len(block.encode())}"]
    return "\r\n".join(lines) + "\r\n" + block + "END:BBODY\r\nEND:BENV\r\nEND:BMSG\r\n"


def parse_bmessage(data: bytes) -> Message:
    lines = data.decode("utf-8", errors="replace").split("\r\n")
    folder = next((l[7:] for l in lines if l.startswith("FOLDER:")), "")
    sender = next((l[4:] for l in lines if l.startswith("TEL:")), "")
    start = lines.index("BEGIN:MSG") + 1 if "BEGIN:MSG" in lines else len(lines)
    end = lines.index("END:MSG", start) if "END:MSG" in lines[start:] else len(lines)
    return Message(text="\n".join(lines[start:end]), sender=sender, folder=folder)

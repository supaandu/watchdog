"""What the phone helper does over an open OBEX session, plus its JSON wire format.

No Bluetooth here, so it can be tested with a fake link; phone_tool.py does the I/O.
"""
import asyncio
import json
import time
from collections.abc import Callable

import mapmsg
from address import email_of
import obex
import pbap
from map_client import MapClient, MapError

PAGE = 200
MAX_CONTACTS = 20000
NO_ANSWER = {"ok": False, "error": "the phone helper gave no answer"}


async def _pull(client: MapClient, count: int, offset: int) -> obex.Response:
    headers = [obex.name_header(pbap.PHONEBOOK), obex.type_header(pbap.PHONEBOOK_TYPE),
               obex.app_params(pbap.pull_params(count, offset))]
    return await client.get(headers)


async def read_contacts(client: MapClient) -> list[pbap.Contact]:
    size = pbap.phonebook_size((await _pull(client, 0, 0)).app_params)
    limit = MAX_CONTACTS if size is None else min(size, MAX_CONTACTS)
    contacts: list[pbap.Contact] = []
    previous: list[pbap.Contact] = []
    while len(contacts) < limit:
        page = pbap.parse_vcards((await _pull(client, PAGE, len(contacts))).body)
        if not page or page == previous:  # done, or the phone ignores paging
            break
        contacts.extend(page)
        previous = page
    return contacts


CHECK_SENT = 5  # newest sent messages read back after an email send
ALERT_WAIT_SECONDS = 3  # at most this long connected after a push, so the phone's sent/failed alert can arrive
ALERT_POLL_SECONDS = 0.1  # how often to look for that alert
_now = time.monotonic


async def _wait_for_alert(handle: str, alert_seen: Callable[[str], bool] | None) -> None:
    """Stay connected until the alert for this handle has arrived, or the limit passes.
    Without a way to look, wait the whole limit; a failed look just means "not seen yet"."""
    if alert_seen is None:
        await asyncio.sleep(ALERT_WAIT_SECONDS)
        return
    deadline = _now() + ALERT_WAIT_SECONDS
    while True:
        try:
            if alert_seen(handle):
                return
        except Exception:  # the check is only a shortcut; never let it fail a pushed send
            pass
        left = deadline - _now()
        if left <= 0:
            return
        await asyncio.sleep(min(ALERT_POLL_SECONDS, left))


async def _register(client: MapClient) -> bool:
    """Ask for alerts on this connection too, so the listener hears how the send went.
    Optional: the phone refusing never stops the send. A broken link raises, before anything is pushed."""
    try:
        await client.register_notifications()
        return True
    except MapError:
        return False


async def send_text(client: MapClient, address: str, text: str,
                    on_pushed: Callable[[str], None] | None = None,
                    before_push: Callable[[], None] | None = None,
                    alert_seen: Callable[[str], bool] | None = None) -> str | None:
    """Push the text. For an email, read back what the phone recorded: a warning if it differs.

    on_pushed gets the handle the phone gave the message, so its sent/failed alert can be matched.
    alert_seen(handle) says whether that alert has arrived, so the wait for it can end early."""
    bmessage = mapmsg.build_bmessage(address, text)  # validates before touching the phone
    registered = await _register(client)
    await client.open_messages()
    if before_push is not None:
        before_push()  # from here on, a failure may still have sent it
    handle = await client.push("outbox", bmessage.encode("utf-8"))
    if on_pushed is not None and handle:
        on_pushed(handle)
    email = email_of(address)
    if registered and handle:  # the alert goes to the listener's MNS service
        # an email is read back from the sent list below, so give the phone the full time to record it
        await _wait_for_alert(handle, None if email else alert_seen)
    if email is None:
        return None
    try:
        recorded = [m.recipient for m in await client.listing("sent", CHECK_SENT) if m.recipient]
    except (MapError, ValueError):  # it was pushed; only the check failed, which proves nothing
        return None
    if recorded and not any(email_of(r) == email for r in recorded):
        return "the iPhone recorded a different recipient than the one chosen; check Messages on the iPhone"
    return None


def contacts_to_json(contacts: list[pbap.Contact]) -> str:
    return json.dumps({"ok": True, "contacts": [[c.name, list(c.numbers)] for c in contacts]})


def contacts_from_json(text: str) -> list[pbap.Contact]:
    return [pbap.Contact(name, tuple(numbers)) for name, numbers in json.loads(text)["contacts"]]


PUSHING = json.dumps({"stage": "pushing"})  # printed just before the message goes to the phone


def parse_result(output: bytes) -> dict:
    """The helper's answer: the last JSON line with "ok". With none, say whether pushing began."""
    pushing = False
    for line in reversed(output.decode("utf-8", errors="replace").splitlines()):
        try:
            value = json.loads(line)
        except ValueError:
            continue
        if isinstance(value, dict) and "ok" in value:
            return value
        if value == {"stage": "pushing"}:
            pushing = True
    return {**NO_ANSWER, "pushing": pushing}


def send_status(result: dict) -> str:
    """sent, unknown (may have gone out; never retry automatically) or failed."""
    if result.get("ok"):
        return "sent"
    return "unknown" if result.get("unknown") or result.get("pushing") else "failed"


INBOX_COUNT = 10  # the iPhone only ever lists the 10 newest anyway


async def read_inbox(client: MapClient) -> list[mapmsg.Listed]:
    """The newest received texts as the phone lists them, previews included."""
    await client.open_messages()
    return await client.listing("inbox", INBOX_COUNT)


async def read_senders(client: MapClient) -> list[tuple[str, str, str]]:
    """(sender name, address it came from, time) for the newest received messages. No text."""
    await client.open_messages()
    listed = await client.listing("inbox", INBOX_COUNT)
    return [(item.sender, item.address, item.datetime) for item in listed]


def senders_to_json(senders: list[tuple[str, str, str]]) -> str:
    return json.dumps({"ok": True, "senders": [list(entry) for entry in senders]})


def senders_from_json(text: str) -> list[tuple[str, str, str]]:
    return [tuple(entry) for entry in json.loads(text)["senders"]]

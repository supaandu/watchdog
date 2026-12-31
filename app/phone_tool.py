"""Phone helper, started by the window for one job, so Bluetooth code stays out of the UI.

    python phone_tool.py contacts          prints {"ok": true, "contacts": [[name, [numbers]], ...]}
    python phone_tool.py send < job.json   job: {"number": "...", "text": "..."}; prints {"ok": ...}
    python phone_tool.py inbox             prints {"ok": true, "senders": [[name, address, time], ...]}

Answers on stdout as one JSON line. Writes nothing to disk (it only reads the listener's saved
phone alerts, to stop waiting once a send is confirmed); errors never contain message text.
"""
import asyncio
import json
import sqlite3
import sys
import warnings
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

import pbap
import phone_ops
from phone_lock import Busy, phone_lock, requesting_phone
from bt_link import MAP_MAS, STEP_SECONDS, BluetoothLink, Unavailable, find_one
from map_client import MapClient, MapError
from mapmsg import MAS_TARGET, build_bmessage
from paths import DATABASE
from phone_events import alert_after

CONTACTS_STEP_SECONDS = 60
DB_WAIT_SECONDS = 0.2  # a busy database just means "not seen yet"


def alert_checker(path: Path, since: str) -> Callable[[str], bool] | None:
    """Looks, read-only, for the listener having saved the phone's sent/failed alert for a handle.
    None if there is no database to look in."""
    path = Path(path)
    if not path.exists():
        return None
    uri = path.resolve().as_uri() + "?mode=ro"
    wal = path.with_name(path.name + "-wal")

    def seen(handle: str) -> bool:
        if not wal.exists():  # no listener has it open, so nothing new can arrive; opening would add files
            return False
        db = sqlite3.connect(uri, uri=True, timeout=DB_WAIT_SECONDS)
        try:
            return alert_after(db, handle, since)
        finally:
            db.close()
    return seen


LOCK_WAIT_SECONDS = 60  # the listener finishes a job (30 s at most) and closes its connection


async def session(short_id: int, what: str, target: bytes, step_timeout: float, job):
    with requesting_phone(), phone_lock(LOCK_WAIT_SECONDS):  # the listener's connection steps aside
        return await _session(short_id, what, target, step_timeout, job)


async def _session(short_id: int, what: str, target: bytes, step_timeout: float, job):
    service = await find_one(short_id, what)
    link = await BluetoothLink.open(service, step_timeout=step_timeout)
    client = MapClient(link, target=target)
    try:
        await client.connect()
        result = await job(client)
        try:
            await client.disconnect()
        except (MapError, OSError, ValueError):
            pass  # the job is done; a failed goodbye does not change the answer
        return result
    finally:
        link.close()


async def contacts() -> str:
    found = await session(pbap.PSE_SERVICE, "contacts", pbap.PBAP_TARGET, CONTACTS_STEP_SECONDS,
                          phone_ops.read_contacts)
    return phone_ops.contacts_to_json(found)


async def inbox() -> str:
    found = await session(MAP_MAS, "messages", MAS_TARGET, STEP_SECONDS, phone_ops.read_senders)
    return phone_ops.senders_to_json(found)


async def send(job: dict) -> str:
    number, text = str(job.get("number", "")), str(job.get("text", ""))
    build_bmessage(number, text)  # a bad number or text fails here, before the phone is touched
    pushing, handles, since = False, [], ""

    def pushing_now() -> None:
        nonlocal pushing, since
        pushing = True
        since = datetime.now().isoformat(timespec="seconds")  # alerts from before this are not ours
        sys.stdout.write(phone_ops.PUSHING + "\n")  # lets the window tell "never sent" from "maybe sent"
        sys.stdout.flush()

    def confirmed(handle: str) -> bool:
        check = alert_checker(DATABASE, since)
        return check is not None and check(handle)

    async def push(client: MapClient) -> str | None:
        return await phone_ops.send_text(client, number, text, on_pushed=handles.append,
                                         before_push=pushing_now, alert_seen=confirmed)

    try:
        warning = await session(MAP_MAS, "messages", MAS_TARGET, STEP_SECONDS, push)
    except MapError:
        raise  # the phone said no: definitely not sent
    except Exception as error:  # any other failure once pushing began may have sent it
        if pushing:
            return json.dumps({"ok": False, "unknown": True, "error": str(error) or type(error).__name__,
                               "handle": handles[-1] if handles else ""})
        raise
    if warning:  # pushed, but the phone recorded someone else: never report it as sent
        return json.dumps({"ok": False, "unknown": True, "error": warning, "handle": handles[-1] if handles else ""})
    return json.dumps({"ok": True, "handle": handles[-1] if handles else ""})


def run() -> int:
    warnings.filterwarnings("ignore", category=DeprecationWarning)
    command = sys.argv[1] if len(sys.argv) > 1 else ""
    try:
        if command == "contacts":
            answer = asyncio.run(contacts())
        elif command == "inbox":
            answer = asyncio.run(inbox())
        elif command == "send":
            answer = asyncio.run(send(json.loads(sys.stdin.read() or "{}")))
        else:
            answer = json.dumps({"ok": False, "error": f"unknown command {command!r}"})
    except TimeoutError:
        answer = json.dumps({"ok": False, "error": "the phone did not answer in time"})
    except Busy:
        answer = json.dumps({"ok": False, "error": "the phone was busy with another connection; try again"})
    except (Unavailable, MapError, ValueError, ConnectionError, OSError) as error:
        answer = json.dumps({"ok": False, "error": str(error) or type(error).__name__})
    except Exception as error:  # unexpected: still answer, so the window is never left guessing
        answer = json.dumps({"ok": False, "error": f"unexpected {type(error).__name__}"})
    sys.stdout.write(answer + "\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(run())

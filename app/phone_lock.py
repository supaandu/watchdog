"""One Bluetooth message connection at a time, across the listener and the window's helpers.

The listener keeps one message connection open; a helper asks for the phone with
requesting_phone(), and the listener closes its connection and releases the lock until done.

The iPhone may refuse a second message connection while one is open, which would make a
send fail. Both programs take this file lock around every connection.
"""
import msvcrt
import os
import time
from contextlib import contextmanager
from pathlib import Path

from paths import DATA_DIR

LOCK_FILE = DATA_DIR / "phone.lock"
POLL_SECONDS = 0.25


class Busy(Exception):
    pass


@contextmanager
def phone_lock(wait_seconds: float, path: Path = LOCK_FILE):
    """Hold the lock; wait up to wait_seconds for it, else raise Busy."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = os.open(path, os.O_RDWR | os.O_CREAT)
    deadline = time.monotonic() + wait_seconds
    try:
        while True:
            try:
                msvcrt.locking(handle, msvcrt.LK_NBLCK, 1)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise Busy("another phone connection is open") from None
                time.sleep(POLL_SECONDS)
        try:
            yield
        finally:
            os.lseek(handle, 0, os.SEEK_SET)
            msvcrt.locking(handle, msvcrt.LK_UNLCK, 1)
    finally:
        os.close(handle)


WANT_FILE = DATA_DIR / "phone.want"
STALE_REQUEST_SECONDS = 300  # longer than any helper job; an older file was left by a crash
CLOCK_SLACK_SECONDS = 5  # file times can run a hair ahead of time.time()


@contextmanager
def requesting_phone(path: Path = WANT_FILE):
    """While inside, the listener's long-lived message connection steps aside for this program."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("")
    try:
        yield
    finally:
        path.unlink(missing_ok=True)


def helper_waiting(path: Path = WANT_FILE) -> bool:
    """Another program asked for the phone recently."""
    try:
        age = time.time() - path.stat().st_mtime
    except FileNotFoundError:
        return False
    return -CLOCK_SLACK_SECONDS <= age < STALE_REQUEST_SECONDS  # far in the future (clock set back): stale


def clear_request(path: Path = WANT_FILE) -> None:
    """Remove a request left by a helper that was killed before it could clean up."""
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


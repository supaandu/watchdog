"""When the listener reads the iPhone's inbox list: rarely, and only for a reason.

Connecting every minute seemed to make the iPhone stop answering this PC's classic
Bluetooth link, so reads happen shortly after a new text, shortly after reconnecting,
and every 15 minutes as a safety net (texts that arrive with their chat open make no
notification). Reads are spaced out and failures back off. Pure logic, no Bluetooth.
"""
from datetime import datetime, timedelta

AFTER_TEXT = timedelta(seconds=5)  # give the phone a moment to list the new text
AFTER_CONNECT = timedelta(seconds=10)
SAFETY_EVERY = timedelta(minutes=15)
MIN_SPACING = timedelta(seconds=30)
RETRIES = 3  # extra reads when a new text was not listed yet
BACKOFF = (timedelta(minutes=2), timedelta(minutes=5), timedelta(minutes=15))
FORGET_EVERY = timedelta(minutes=5)  # fast re-checks after a reconnect, at most this often
LONG_OUTAGE = timedelta(minutes=15)  # only a reconnect after this long forgets earlier failures


class InboxSchedule:
    def __init__(self):
        self.is_connected = False
        self.wanted: datetime | None = None  # a read is wanted from this time on
        self.last_read: datetime | None = None  # any attempt, for spacing
        self.last_success: datetime | None = None
        self.last_text: datetime | None = None
        self.blocked_until: datetime | None = None
        self.failures = 0
        self.retries_left = 0
        self.disconnected_at: datetime | None = None
        self.last_forgot: datetime | None = None

    def connected(self, now: datetime) -> None:
        """A flapping link must not cancel the backoff; a long outage may."""
        if self.disconnected_at is not None and now - self.disconnected_at >= LONG_OUTAGE:
            self.failures, self.blocked_until = 0, None
        self.is_connected, self.disconnected_at = True, None
        self.wanted, self.retries_left = now + AFTER_CONNECT, RETRIES

    def recheck_soon(self, now: datetime) -> None:
        """Read soon after this reconnect even though earlier reads failed (the user may have fixed it).
        Rationed, so a flapping link cannot turn the backoff into a read per reconnect."""
        last = self.last_forgot
        if last is not None and timedelta(0) <= now - last < FORGET_EVERY:
            return
        self.last_forgot = now
        self.blocked_until = None  # failures stay: if this read fails too, the long backoff resumes

    def disconnected(self, now: datetime | None = None) -> None:
        self.is_connected, self.wanted = False, None
        self.disconnected_at = now

    def new_text(self, now: datetime) -> None:
        self.last_text, self.retries_left = now, RETRIES
        if self.wanted is None or now + AFTER_TEXT < self.wanted:
            self.wanted = now + AFTER_TEXT

    def due(self, now: datetime) -> bool:
        if not self.is_connected:
            return False
        # Times in the future mean the clock moved back: treat them as expired, never as a stall.
        if self.blocked_until is not None and now < self.blocked_until <= now + BACKOFF[-1]:
            return False
        if self.last_read is not None and timedelta(0) <= now - self.last_read < MIN_SPACING:
            return False
        wanted = self.wanted
        if self.last_success is not None:
            safety = self.last_success + SAFETY_EVERY
            wanted = safety if wanted is None else min(wanted, safety)
        return wanted is not None and now >= wanted

    def succeeded(self, started: datetime, unpaired: bool) -> None:
        """started: when the read began; texts after that still need a read of their own."""
        self.last_read = self.last_success = started
        self.failures, self.blocked_until = 0, None
        if self.last_text is not None and self.last_text > started:
            self.wanted = self.last_text + AFTER_TEXT
        elif unpaired and self.retries_left > 0:
            self.retries_left -= 1
            self.wanted = started  # spacing makes it MIN_SPACING later
        else:
            self.wanted = None

    def failed(self, now: datetime) -> None:
        self.last_read = now
        self.failures += 1
        self.blocked_until = now + BACKOFF[min(self.failures, len(BACKOFF)) - 1]
        if self.wanted is None:
            self.wanted = now  # try again once the backoff ends

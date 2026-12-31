"""When the listener was actually receiving notifications, so History can show real gaps.

The listener ticks every few seconds: while notifications flow it keeps extending the
current period (saved at most every HEARTBEAT, so a crash loses at most that much).
A gap is uncovered time between periods; nothing is claimed before the first record.
"""
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta

SCHEMA = """
CREATE TABLE IF NOT EXISTS coverage (
    id INTEGER PRIMARY KEY,
    start TEXT NOT NULL,
    end TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS coverage_by_end ON coverage (end);
"""
HEARTBEAT = timedelta(seconds=30)
STALE = timedelta(seconds=60)  # ticks come every 5 s; a longer pause means the PC slept or hung
MIN_GAP = timedelta(minutes=2)  # shorter drops are reconnects; nothing is realistically lost


@dataclass(frozen=True)
class Gap:
    start: datetime
    end: datetime | None  # None: still not receiving


def _iso(moment: datetime) -> str:
    return moment.isoformat(timespec="seconds")


class CoverageStore:
    def __init__(self, db: sqlite3.Connection):
        self.db = db
        self.db.executescript(SCHEMA)

    def begin(self, at: datetime) -> int:
        with self.db:
            return self.db.execute("INSERT INTO coverage (start, end) VALUES (?, ?)", (_iso(at), _iso(at))).lastrowid

    def extend(self, period: int, at: datetime) -> None:
        with self.db:
            self.db.execute("UPDATE coverage SET end = ? WHERE id = ? AND end < ?", (_iso(at), period, _iso(at)))

    def periods(self, start: datetime, end: datetime) -> list[tuple[datetime, datetime]]:
        """Periods touching [start, end], plus the one just before (to find a gap at the start)."""
        rows = self.db.execute(
            "SELECT start, end FROM coverage WHERE end >= ? AND start <= ? "
            "UNION SELECT start, end FROM (SELECT start, end FROM coverage WHERE end < ? ORDER BY end DESC LIMIT 1) "
            "ORDER BY start", (_iso(start), _iso(end), _iso(start)))
        return [(datetime.fromisoformat(s), datetime.fromisoformat(e)) for s, e in rows]

    def gaps(self, start: datetime, end: datetime, now: datetime) -> list[Gap]:
        found = gaps_between(self.periods(start, end), now, MIN_GAP)
        return [g for g in found if (g.end or now) >= start and g.start <= end]

    def purge(self, before: datetime) -> int:
        with self.db:
            return self.db.execute("DELETE FROM coverage WHERE end < ?", (_iso(before),)).rowcount


def gaps_between(periods: list[tuple[datetime, datetime]], now: datetime, min_gap: timedelta) -> list[Gap]:
    """Uncovered stretches of at least min_gap after the first period, up to now."""
    gaps, covered_until = [], None
    for start, end in sorted(periods):
        if covered_until is not None and start - covered_until >= min_gap:
            gaps.append(Gap(covered_until, start))
        covered_until = end if covered_until is None else max(covered_until, end)
    if covered_until is not None and now - covered_until >= min_gap:
        gaps.append(Gap(covered_until, None))
    return gaps


class CoverageTracker:
    """Turns the listener's regular 'are notifications flowing?' checks into saved periods.

    A period is only ever extended to a tick that actually happened: after a pause longer
    than STALE (the PC slept) or a clock jump backwards, the old period ends at the last
    tick before the pause, and a new one starts if notifications are flowing again.
    """

    def __init__(self, store: CoverageStore):
        self.store = store
        self.period: int | None = None
        self.saved_at: datetime | None = None
        self.last_tick: datetime | None = None

    def tick(self, receiving: bool, now: datetime) -> None:
        last, self.last_tick = self.last_tick, now
        if self.period is not None and last is not None and not timedelta(0) <= now - last <= STALE:
            self._close(last)
        if receiving and self.period is None:
            self.period, self.saved_at = self.store.begin(now), now
        elif receiving and now - self.saved_at >= HEARTBEAT:
            self.store.extend(self.period, now)
            self.saved_at = now
        elif not receiving and self.period is not None:
            self._close(now)  # it was flowing until this check

    def _close(self, at: datetime) -> None:
        self.store.extend(self.period, at)
        self.period = self.saved_at = None

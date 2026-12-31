"""Text helpers for the history view, without Qt."""
from datetime import datetime, timedelta


def day_label(iso_time: str, now: datetime) -> str:
    day = datetime.fromisoformat(iso_time).date()
    if day == now.date():
        return "Today"
    if day == (now - timedelta(days=1)).date():
        return "Yesterday"
    return f"{day:%a %b} {day.day}"


def preview(text: str, width: int) -> str:
    line = " ".join(text.split())
    return line if len(line) <= width else line[: width - 1].rstrip() + "…"


def _clock(moment: datetime) -> str:
    return moment.strftime("%I:%M %p").lstrip("0")


def gap_text(gap, now: datetime) -> str:
    """One line for a stretch when this PC was not receiving."""
    start_day = day_label(gap.start.isoformat(), now)
    if gap.end is None:
        span = f"since {_clock(gap.start)} ({start_day})"
    elif gap.end.date() == gap.start.date():
        span = f"{_clock(gap.start)} – {_clock(gap.end)} ({start_day})"
    else:
        span = f"{start_day} {_clock(gap.start)} – {day_label(gap.end.isoformat(), now)} {_clock(gap.end)}"
    return f"PC not receiving {span}: texts may be missing"


def with_gaps(entries: list, times: list[str], gaps: list, now: datetime) -> list:
    """Entries (oldest first, with their ISO times) with gaps placed where they happened.

    Gaps that ended before the conversation's first message are left out: they say nothing
    about this conversation. Later ones, including one still open, are kept.
    """
    if not entries:
        return []
    first = datetime.fromisoformat(times[0][:19])
    pending = [g for g in sorted(gaps, key=lambda g: g.start) if g.end is None or g.end > first]
    rows = []
    for entry, when in zip(entries, times):
        moment = datetime.fromisoformat(when[:19])
        while pending and pending[0].start <= moment:
            rows.append(pending.pop(0))
        rows.append(entry)
    return rows + pending

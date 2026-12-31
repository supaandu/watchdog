"""What the window shows, computed without Qt so it can be tested."""
import math
from dataclasses import dataclass
from datetime import datetime

from grouping import Summary
from sent import Sent, SentStore
from sessions import Session, SessionStore, iso
from status import LinkView, StatusStore, link_view
from store import Store, Stored


@dataclass(frozen=True)
class Snapshot:
    link: LinkView
    session: Session | None  # the running session
    held: tuple[Stored, ...]  # notifications received during the running session
    summary_due: Session | None  # an ended session whose summary has not been shown
    sent: tuple[Sent, ...] = ()  # texts sent from this PC during the running session


def take_snapshot(store: Store, sessions: SessionStore, status: StatusStore, now: datetime,
                  sent: SentStore | None = None) -> Snapshot:
    session = sessions.active(now)
    held = tuple(store.between(session.started_at, iso(now))) if session else ()
    texts = tuple(sent.between(session.started_at, iso(now))) if session and sent else ()
    return Snapshot(link_view(status.read(), now), session, held, sessions.pending_summary(now), texts)


def held_in(store: Store, session: Session) -> list[Stored]:
    return store.between(session.started_at, session.end)


def clock(iso_time: str) -> str:
    moment = datetime.fromisoformat(iso_time)
    return f"{moment.hour % 12 or 12}:{moment.minute:02d} {'PM' if moment.hour >= 12 else 'AM'}"


def friendly_app(app_id: str) -> str:
    if not app_id:
        return "Unknown app"
    name = app_id.rsplit(".", 1)[-1]
    return name[:1].upper() + name[1:]


def minutes_left(planned_end: str, now: datetime) -> int:
    return max(0, math.ceil((datetime.fromisoformat(planned_end) - now).total_seconds() / 60))


def duration_minutes(session: Session) -> int:
    span = datetime.fromisoformat(session.end) - datetime.fromisoformat(session.started_at)
    return round(span.total_seconds() / 60)


def link_line(link: LinkView) -> str:
    if link.kind == "flowing":
        return "notifications flowing"
    if link.kind == "down":
        return f"link down since {clock(link.since)}, check your phone"
    return "listener not running, check your phone"


def tray_tooltip(snap: Snapshot, now: datetime) -> str:
    lines = [f"Watchdog: {link_line(snap.link)}"]
    if snap.session:
        lines.append(f"Focusing: {minutes_left(snap.session.planned_end, now)} min left, {len(snap.held)} held")
    return "\n".join(lines)


def plural(count: int, word: str) -> str:
    return f"{count} {word}{'' if count == 1 else 's'}"


def summary_line(session: Session, summary: Summary) -> str:
    return (f"{duration_minutes(session)} min · {plural(summary.people_items, 'message')} from "
            f"{plural(summary.people, 'person').replace('persons', 'people')} · "
            f"{summary.other_items} from other apps")

"""Decides when a dropped phone link deserves a warning. Pure logic, no Bluetooth."""
from dataclasses import dataclass, replace


@dataclass(frozen=True)
class LinkState:
    connected: bool
    changed_at: float  # monotonic seconds
    alerted: bool = False


def step(state: LinkState, connected: bool, now: float, grace: float) -> tuple[LinkState, str | None]:
    """Return the next state and "lost", "restored" or None.

    Short drops are ignored. A warning goes out once the link has been down for `grace`
    seconds, and "restored" follows only if that warning was given.
    """
    if connected != state.connected:
        alert = "restored" if connected and state.alerted else None
        return LinkState(connected=connected, changed_at=now), alert
    if not connected and not state.alerted and now - state.changed_at >= grace:
        return replace(state, alerted=True), "lost"
    return state, None

from datetime import datetime, timedelta

from status import StatusStore, link_view
from store import Store

NOW = datetime(2026, 12, 23, 14, 0, 0)


def test_status_round_trip_and_views():
    with Store(":memory:") as store:
        status = StatusStore(store.db)
        assert link_view(status.read(), NOW).kind == "listener-off"  # never written

        status.write(flowing=True, now=NOW)
        assert link_view(status.read(), NOW + timedelta(seconds=10)).kind == "flowing"

        status.write(flowing=False, now=NOW + timedelta(seconds=20))
        status.write(flowing=False, now=NOW + timedelta(seconds=25))
        view = link_view(status.read(), NOW + timedelta(seconds=26))
        assert (view.kind, view.since) == ("down", "2026-12-23T14:00:20")  # since the change, not the heartbeat


def test_stale_heartbeat_means_the_listener_is_not_running():
    with Store(":memory:") as store:
        status = StatusStore(store.db)
        status.write(flowing=True, now=NOW)
        assert link_view(status.read(), NOW + timedelta(minutes=2)).kind == "listener-off"

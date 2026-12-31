from linkwatch import LinkState, step

GRACE = 60


def run(samples, start=LinkState(connected=False, changed_at=0)):
    """Feed (connected, time) samples; return the alerts raised."""
    state, alerts = start, []
    for connected, now in samples:
        state, alert = step(state, connected, now, GRACE)
        if alert:
            alerts.append((alert, now))
    return alerts


def test_short_drop_raises_no_alert():
    assert run([(True, 1), (False, 10), (True, 40)]) == []


def test_long_drop_alerts_once_then_reports_restore():
    alerts = run([(True, 1), (False, 10), (False, 69), (False, 70), (False, 200), (True, 300)])
    assert alerts == [("lost", 70), ("restored", 300)]


def test_never_connecting_at_startup_alerts():
    assert run([(False, 30), (False, 60)]) == [("lost", 60)]


def test_restore_without_a_prior_alert_is_silent():
    assert run([(False, 10), (True, 20)]) == []

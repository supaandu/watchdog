"""The whole window must start and refresh: catches wiring mistakes no unit test sees."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

import focus_app  # noqa: E402
from store import Store  # noqa: E402


@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


def test_window_starts_refreshes_and_opens_history(app, monkeypatch):
    for name in ("load_contacts", "load_inbox"):
        monkeypatch.setattr(focus_app.PhoneJobs, name, lambda self: None)
    with Store(":memory:") as store:
        window = focus_app.FocusApp(app, store)
        try:
            for _ in range(3):
                window._refresh()
            window.show_history()
            window._contacts_failed("x")
        finally:
            window.timer.stop()
            window.contacts_timer.stop()
            window.tray.hide()

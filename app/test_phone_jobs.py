"""Runs PhoneJobs against a stand-in helper script instead of the phone."""
import os
import sys

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QEventLoop, QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

import phone_jobs  # noqa: E402

FAKE = '''
import json, sys
kind = sys.argv[1]
if kind == "contacts":
    print(json.dumps({"ok": True, "contacts": [["Sam", ["+1 555 123 4567"]]]}))
else:
    job = json.loads(sys.stdin.read())
    print(json.dumps({"ok": job["number"] == "+15551234567", "error": "refused"}))
'''


@pytest.fixture
def jobs(tmp_path, monkeypatch, qt_app):
    tool = tmp_path / "fake_tool.py"
    tool.write_text(FAKE)
    monkeypatch.setattr(phone_jobs, "TOOL", str(tool))
    monkeypatch.setattr(phone_jobs, "helper_python", lambda: sys.executable)
    return phone_jobs.PhoneJobs()


@pytest.fixture(scope="module")
def qt_app():
    return QApplication.instance() or QApplication([])


class Waiter:
    """Runs the event loop until `count` signals arrived, unless they already did.

    A signal can fire inside the call that triggers it (a helper that fails to start),
    before the loop runs; QEventLoop.quit() is lost then, and exec() would sit until the
    timeout."""

    def __init__(self, got: list, count: int, loop: QEventLoop):
        self.got, self.count, self.loop = got, count, loop

    def exec(self) -> None:
        if len(self.got) < self.count:
            self.loop.exec()


def wait_for(signal, count=1, timeout_ms=15000):
    got, loop = [], QEventLoop()

    def collect(*args):
        got.append(args)
        if len(got) >= count:
            loop.quit()
    signal.connect(collect)
    QTimer.singleShot(timeout_ms, loop.quit)
    return got, Waiter(got, count, loop)


def test_contacts_arrive_as_a_book(jobs):
    got, loop = wait_for(jobs.contacts_ready)
    jobs.load_contacts()
    loop.exec()
    assert got and got[0][0].number_for("Sam") == "+15551234567"


def test_sends_run_one_after_another(jobs):
    got, loop = wait_for(jobs.send_finished, count=2)
    jobs.send(1, "+15551234567", "hi")
    jobs.send(2, "+10000000000", "hi")
    loop.exec()
    assert got == [(1, "sent", "refused"), (2, "failed", "refused")]


def test_slow_helper_before_pushing_is_failed(jobs, tmp_path, monkeypatch):
    slow = tmp_path / "slow.py"
    slow.write_text("import time; time.sleep(30)")
    monkeypatch.setattr(phone_jobs, "TOOL", str(slow))
    monkeypatch.setitem(phone_jobs.TIMEOUT_MS, "send", 300)
    got, loop = wait_for(jobs.send_finished)
    jobs.send(5, "+15551234567", "hi")
    loop.exec()
    assert got == [(5, "failed", "the phone helper took too long")]


def test_slow_helper_after_pushing_is_unknown(jobs, tmp_path, monkeypatch):
    slow = tmp_path / "slow.py"
    slow.write_text("import sys, time\nsys.stdin.read()\nprint('{\"stage\": \"pushing\"}', flush=True)\ntime.sleep(30)")
    monkeypatch.setattr(phone_jobs, "TOOL", str(slow))
    monkeypatch.setitem(phone_jobs.TIMEOUT_MS, "send", 3000)  # long enough to start Python under load; it sleeps 30 s
    got, loop = wait_for(jobs.send_finished)
    jobs.send(5, "+15551234567", "hi")
    loop.exec()
    assert got == [(5, "unknown", "the phone helper took too long")]


def test_helper_dying_mid_push_is_unknown(jobs, tmp_path, monkeypatch):
    dying = tmp_path / "dying.py"
    dying.write_text("import os, sys\nsys.stdin.read()\nprint('{\"stage\": \"pushing\"}', flush=True)\nos._exit(3)\n")
    monkeypatch.setattr(phone_jobs, "TOOL", str(dying))
    got, loop = wait_for(jobs.send_finished)
    jobs.send(2, "+15551234567", "hi")
    loop.exec()
    assert got[0][:2] == (2, "unknown")


def test_helper_that_cannot_start_fails_and_queue_moves_on(jobs, monkeypatch):
    monkeypatch.setattr(phone_jobs, "helper_python", lambda: "C:/no/such/python.exe")
    got, loop = wait_for(jobs.send_finished, count=2)
    jobs.send(1, "+15551234567", "a")
    jobs.send(2, "+15551234567", "b")
    loop.exec()
    assert [(g[0], g[1]) for g in got] == [(1, "failed"), (2, "failed")]


def test_sends_go_ahead_of_queued_contacts(jobs):
    jobs.current = ("contacts",)  # pretend a contacts job is running
    jobs.queue.extend([("send", 1, "{}"), ("contacts",)])
    jobs.send(7, "+15551234567", "hi")
    assert [job[0] for job in jobs.queue] == ["send", "send", "contacts"]
    assert jobs.queue[1][1] == 7
    jobs.current = None
    jobs.queue.clear()


def test_shutdown_reports_queued_and_running_sends(jobs):
    jobs.current = ("send", 1, "{}")
    jobs.queue.extend([("contacts",), ("send", 2, "{}")])
    assert jobs.shutdown() == ([2], 1)
    jobs.current = None


def test_empty_contacts_answer_counts_as_failure(jobs, tmp_path, monkeypatch):
    empty = tmp_path / "empty.py"
    empty.write_text('print(\'{"ok": true, "contacts": []}\')')
    monkeypatch.setattr(phone_jobs, "TOOL", str(empty))
    got, loop = wait_for(jobs.contacts_failed)
    jobs.load_contacts()
    loop.exec()
    assert got and "no contacts" in got[0][0]


def test_inbox_arrives_as_sender_list(jobs, tmp_path, monkeypatch):
    tool = tmp_path / "inbox.py"
    tool.write_text('print(\'{"ok": true, "senders": [["+1", "+15551234567", "20261223T224000"]]}\')')
    monkeypatch.setattr(phone_jobs, "TOOL", str(tool))
    got, loop = wait_for(jobs.inbox_ready)
    jobs.load_inbox()
    loop.exec()
    assert got and got[0][0] == [("+1", "+15551234567", "20261223T224000")]


def test_queue_order_is_send_then_inbox_then_contacts(jobs):
    jobs.current = ("contacts",)
    jobs.queue.extend([("contacts",)])
    jobs.load_inbox()
    jobs.send(3, "+15551234567", "hi")
    jobs.load_inbox()  # already queued: not added twice
    assert [job[0] for job in jobs.queue] == ["send", "inbox", "contacts"]
    jobs.current = None
    jobs.queue.clear()


def test_busy_reports_queued_or_running_kinds(jobs):
    assert not jobs.busy("inbox")
    jobs.queue.append(("inbox",))
    assert jobs.busy("inbox")
    jobs.queue.clear()
    jobs.current = ("inbox",)
    assert jobs.busy("inbox")
    jobs.current = None


def test_send_result_handle_is_emitted_before_finish(qt_app):
    jobs = phone_jobs.PhoneJobs()
    seen = []
    jobs.send_handle.connect(lambda sent_id, handle: seen.append(("handle", sent_id, handle)))
    jobs.send_finished.connect(lambda sent_id, status, error: seen.append(("finished", sent_id, status)))
    jobs.current = ("send", 4, "{}")
    jobs._report(jobs.current, {"ok": True, "handle": "H7"})
    assert seen == [("handle", 4, "H7"), ("finished", 4, "sent")]


def test_send_without_handle_emits_no_handle(qt_app):
    jobs = phone_jobs.PhoneJobs()
    seen = []
    jobs.send_handle.connect(lambda *args: seen.append(args))
    jobs._report(("send", 4, "{}"), {"ok": False, "error": "x"})
    assert seen == []


def test_finished_job_clears_a_leftover_phone_request(qt_app, monkeypatch):
    cleared = []
    monkeypatch.setattr(phone_jobs, "clear_request", lambda: cleared.append(True))
    jobs = phone_jobs.PhoneJobs()
    jobs.current = ("inbox",)
    jobs._done({"ok": False, "error": "killed"})
    assert cleared == [True]

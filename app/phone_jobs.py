"""Runs phone_tool.py for the window, one job at a time, without blocking the UI."""
import json
import logging
import sys
from collections import deque
from pathlib import Path

from PySide6.QtCore import QObject, QProcess, QTimer, Signal

from contacts import ContactBook
from phone_lock import clear_request
from phone_ops import contacts_from_json, parse_result, send_status, senders_from_json

TOOL = str(Path(__file__).with_name("phone_tool.py"))
TIMEOUT_MS = {"contacts": 180_000, "send": 150_000, "inbox": 90_000}  # send: lookups + slow first reply
PRIORITY = {"send": 0, "inbox": 1, "contacts": 2}  # sends never wait behind lookups
log = logging.getLogger("watchdog.phone")


def helper_python() -> str:
    """pythonw.exe beside the current interpreter, so no console window flashes up."""
    windowless = Path(sys.executable).with_name("pythonw.exe")
    return str(windowless) if windowless.exists() else sys.executable


class PhoneJobs(QObject):
    contacts_ready = Signal(object)  # ContactBook
    contacts_failed = Signal(str)
    inbox_ready = Signal(object)  # [(sender, address, time)] of the newest received texts
    inbox_failed = Signal(str)
    send_handle = Signal(int, str)  # sent id, the phone's id for the pushed message
    send_finished = Signal(int, str, str)  # sent id, status (sent/failed/unknown), error

    def __init__(self):
        super().__init__()
        self.queue: deque[tuple] = deque()
        self.process: QProcess | None = None
        self.current: tuple | None = None
        self.timed_out = False
        self._retired: set[QProcess] = set()  # finished processes kept alive until Qt deletes them
        self.timer = QTimer(self, singleShot=True, timeout=self._timeout)

    def load_contacts(self) -> None:
        self._enqueue_once("contacts")

    def load_inbox(self) -> None:
        self._enqueue_once("inbox")

    def send(self, sent_id: int, number: str, text: str) -> None:
        self._enqueue(("send", sent_id, json.dumps({"number": number, "text": text})))

    def busy(self, kind: str) -> bool:
        """A job of this kind is queued or running."""
        return any(job[0] == kind for job in [*self.queue, self.current or ("",)])

    def _enqueue_once(self, kind: str) -> None:
        if not any(job[0] == kind for job in self.queue):
            self._enqueue((kind,))

    def _enqueue(self, job: tuple) -> None:
        """Insert by priority, keeping first-come order within the same kind."""
        rank = PRIORITY[job[0]]
        at = next((i for i, queued in enumerate(self.queue) if PRIORITY[queued[0]] > rank), len(self.queue))
        self.queue.insert(at, job)
        self._next()

    def shutdown(self) -> tuple[list[int], int | None]:
        """Stop everything. Returns (sends never started, send that was running)."""
        never = [job[1] for job in self.queue if job[0] == "send"]
        running = self.current[1] if self.current and self.current[0] == "send" else None
        self.queue.clear()
        self.current = None
        self.timer.stop()
        clear_request()  # the killed helper cannot clean up after itself
        if self.process is not None:
            self.process.kill()
            self.process = None
        return never, running

    def _next(self) -> None:
        if self.current is not None or not self.queue:
            return
        job = self.queue.popleft()
        self.current, self.timed_out = job, False
        process = QProcess()  # no parent: deleting PhoneJobs must not free a process mid-cleanup
        process.setProgram(helper_python())
        process.setArguments([TOOL, job[0]])
        process.finished.connect(lambda code, status, p=process: self._finished(p, code, status))
        process.errorOccurred.connect(lambda error, p=process: self._error(p, error))
        self.process = process
        self.timer.start(TIMEOUT_MS[job[0]])
        process.start()
        if self.process is not process:  # failed to start; _error already moved on
            return
        if job[0] == "send":
            process.write(job[2].encode("utf-8"))
        process.closeWriteChannel()

    def _timeout(self) -> None:
        if self.process is not None:
            self.timed_out = True
            self.process.kill()  # finished() follows

    def _error(self, process: QProcess, error) -> None:
        if process is self.process and error == QProcess.FailedToStart:
            self._done({"ok": False, "error": "could not start the phone helper"})

    def _finished(self, process: QProcess, code: int, status) -> None:
        if process is not self.process:
            return
        log.info("phone helper exited: code %s, %s", code, "crashed" if status == QProcess.CrashExit else "normal")
        result = parse_result(bytes(process.readAllStandardOutput()))
        if self.timed_out and not result.get("ok"):
            result = {**result, "error": "the phone helper took too long"}
            result.setdefault("pushing", False)
        self._done(result)

    def _done(self, result: dict) -> None:
        clear_request()  # a killed helper leaves its request behind, keeping the listener away
        job, self.current = self.current, None
        self.timer.stop()
        if self.process is not None:
            retired, self.process = self.process, None
            self._retired.add(retired)
            retired.destroyed.connect(lambda *_args, p=retired: self._retired.discard(p))
            retired.deleteLater()
        if job is None:
            return
        self._report(job, result)
        self._next()

    def _report(self, job: tuple, result: dict) -> None:
        error = str(result.get("error", ""))
        if job[0] == "contacts":
            book = ContactBook(contacts_from_json(json.dumps(result))) if result.get("ok") else None
            if book is not None and book.loaded:
                log.info("contacts loaded: %d", len(book.contacts))
                self.contacts_ready.emit(book)
            else:
                error = error or "the iPhone returned no contacts"
                log.warning("contacts not loaded: %s", error)
                self.contacts_failed.emit(error)
            return
        if job[0] == "inbox":
            if result.get("ok"):
                self.inbox_ready.emit(senders_from_json(json.dumps(result)))
            else:
                log.info("inbox not read: %s", error)
                self.inbox_failed.emit(error)
            return
        status = send_status(result)
        if result.get("handle"):
            self.send_handle.emit(job[1], str(result["handle"]))
        log.info("send finished: %s %s", status, error)
        self.send_finished.emit(job[1], status, error)

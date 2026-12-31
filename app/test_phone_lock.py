import subprocess
import sys
import time

import pytest

from phone_lock import Busy, phone_lock

HOLD = "import sys,time; sys.path.insert(0, '.'); from phone_lock import phone_lock; from pathlib import Path\n" \
       "with phone_lock(5, Path(sys.argv[1])):\n    print('held', flush=True); time.sleep(float(sys.argv[2]))"


def test_second_program_waits_then_gets_the_lock(tmp_path):
    path = tmp_path / "phone.lock"
    other = subprocess.Popen([sys.executable, "-c", HOLD, str(path), "1"], stdout=subprocess.PIPE, text=True)
    assert other.stdout.readline().strip() == "held"
    with pytest.raises(Busy):
        with phone_lock(0.2, path):
            pass
    start = time.monotonic()
    with phone_lock(10, path):
        assert time.monotonic() - start < 5
    other.wait(10)


def test_lock_is_released_after_use_and_after_errors(tmp_path):
    path = tmp_path / "phone.lock"
    with pytest.raises(ValueError):
        with phone_lock(1, path):
            raise ValueError
    with phone_lock(0, path):
        pass


from phone_lock import STALE_REQUEST_SECONDS, helper_waiting, requesting_phone


def test_request_file_exists_only_while_requesting(tmp_path):
    want = tmp_path / "phone.want"
    assert not helper_waiting(want)
    with requesting_phone(want):
        assert helper_waiting(want)
    assert not helper_waiting(want)


def test_request_file_removed_even_on_error(tmp_path):
    want = tmp_path / "phone.want"
    with pytest.raises(RuntimeError):
        with requesting_phone(want):
            raise RuntimeError
    assert not want.exists()


def test_stale_request_is_ignored(tmp_path):
    import os
    want = tmp_path / "phone.want"
    want.write_text("")
    old = time.time() - STALE_REQUEST_SECONDS - 5
    os.utime(want, (old, old))
    assert not helper_waiting(want)  # a crashed helper must not block the listener forever


def test_future_request_time_is_stale(tmp_path):
    import os
    want = tmp_path / "phone.want"
    want.write_text("")
    future = time.time() + 3600
    os.utime(want, (future, future))
    assert not helper_waiting(want)


def test_clear_request_removes_leftover(tmp_path):
    from phone_lock import clear_request
    want = tmp_path / "phone.want"
    want.write_text("")
    clear_request(want)
    clear_request(want)  # already gone: fine
    assert not want.exists()

"""How many cases each property test runs.

Quick by default, so the suite is fast while working; FOCUSAGENT_DEEP=1 runs every test's
full count (the pre-commit check does). Use it as `@settings(max_examples=examples(1500))`.
"""
import os

QUICK_SHARE = 10  # a quick run does 1/10 of the full count
QUICK_FLOOR = 50  # but at least this many, so rare cases still get a chance


def examples(full: int) -> int:
    if os.environ.get("FOCUSAGENT_DEEP") == "1":  # read each call, so nothing can go stale
        return full
    return min(full, max(QUICK_FLOOR, full // QUICK_SHARE))

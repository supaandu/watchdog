#!/bin/sh
# The full check: lint, then every test at its full property-test count, in parallel (30 s idle, up to ~2 min
# when the PC is busy).
# Runs before every commit through .githooks/pre-commit; run it by hand any time.
set -e
cd "$(dirname "$0")"
PY=.venv/Scripts/python.exe
"$PY" -m ruff check --no-cache --select F .  # pyflakes: undefined names, unused imports/variables
FOCUSAGENT_DEEP=1 "$PY" -m pytest -q -p no:cacheprovider -n 8  # 8 workers: about twice as fast as one per core when the PC is busy

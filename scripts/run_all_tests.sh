#!/usr/bin/env bash
# Runs every non-hardware test headless (xvfb) in ONE pytest process; extra args go to pytest.
# Usage: scripts/run_all_tests.sh [pytest args]   (prints pytest's own "N passed, M xfailed" summary; nonzero on any failure/crash)
# tests/conftest.py forces the EGL backend: mixing GLX and EGL contexts in one process segfaults (exit 139).
cd "$(dirname "$0")/.." || exit 2
export PYTHONDONTWRITEBYTECODE=1
exec xvfb-run -a .venv/bin/python -B -m pytest -p no:cacheprovider -m "not hardware" tests "$@"

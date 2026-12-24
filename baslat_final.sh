#!/bin/bash
# Runs MouseKontrol in the foreground, without the window (Ctrl+C stops it).

# MediaPipe fails under a tr_TR.UTF-8 locale (see src/mousekontrol/tracking.py).
export LC_ALL=C
export PROTOCOL_BUFFERS_PYTHON_IMPLEMENTATION=python

cd "$(dirname "$(readlink -f "$0")")" || exit 1
if [ ! -d ".venv" ]; then
    echo "ERROR: .venv not found. First run:"
    echo "  python3 -m venv .venv && .venv/bin/pip install -e ."
    exit 1
fi

exec ./.venv/bin/mousekontrol "$@"

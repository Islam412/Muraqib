#!/usr/bin/env bash
set -euo pipefail

cd "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# Pick a Python launcher that works across common Linux/macOS setups.
if command -v python3 >/dev/null 2>&1; then
  PY=python3
elif command -v python >/dev/null 2>&1; then
  PY=python
elif command -v py >/dev/null 2>&1; then
  exec py -3 run.py
else
  echo "Python 3.10+ is required but was not found. Please install Python and retry."
  exit 1
fi

exec "$PY" run.py

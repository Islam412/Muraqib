#!/usr/bin/env bash
set -euo pipefail

# macOS double-click runs from Finder; ensure we execute from script directory.
cd "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if command -v python3 >/dev/null 2>&1; then
  PY=python3
elif command -v python >/dev/null 2>&1; then
  PY=python
elif command -v py >/dev/null 2>&1; then
  exec py -3 run.py
else
  echo "Python 3.10+ is required but was not found. Please install Python and retry."
  read -r -p "Press Enter to close..."
  exit 1
fi

"$PY" run.py || {
  code=$?
  echo
  echo "Muraqib exited with error code $code."
  read -r -p "Press Enter to close..."
  exit $code
}

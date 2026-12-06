#!/usr/bin/env bash
cd "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
bash ./start.sh
status=$?
echo
echo "Exit code: $status"
read -r -p "Press Enter to close..."
exit $status

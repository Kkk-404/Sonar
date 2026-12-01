#!/bin/bash
cd "$(dirname "$0")"
if ! command -v python3 >/dev/null 2>&1; then
  echo "Python 3 is required. Install Python 3, then double-click start.command again."
  read -r -p "Press Enter to close... " _
  exit 1
fi
python3 launch.py
status=$?
if [ "$status" -ne 0 ]; then
  echo
  read -r -p "Press Enter to close... " _
fi
exit "$status"

#!/bin/bash
# macOS launcher: double-click to run the always-on-top Orbit desktop orb.
cd "$(dirname "$0")" || exit 1
./scripts/start.sh orb
status=$?
if [ "$status" -ne 0 ] && [ "$status" -ne 130 ]; then
  echo ""
  echo "Ultron Orbit did not start."
  echo "Check ~/.openjarvis/desktop.log."
  read -r -p "Press Return to close." || true
  exit "$status"
fi
exit "$status"

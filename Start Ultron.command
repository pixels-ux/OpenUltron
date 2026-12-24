#!/bin/bash
# macOS launcher: double-click to start Ultron with the tray icon, orb and HUD.
cd "$(dirname "$0")" || exit 1
./scripts/start.sh desktop
status=$?
if [ "$status" -ne 0 ] && [ "$status" -ne 130 ]; then
  echo ""
  echo "Ultron did not start."
  echo "Check ~/.openjarvis/desktop.log and ~/.openjarvis/desktop-services.log."
  read -r -p "Press Return to close." || true
  exit "$status"
fi
exit "$status"

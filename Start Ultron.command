#!/bin/bash
# macOS launcher: double-click to start Ultron with the tray icon and the orb.
# The Windows file next to it is Start Ultron.cmd.
cd "$(dirname "$0")" || exit 1
if [ ! -x .venv/bin/python ]; then
  echo "Ultron is not installed yet. See docs/getting-started/macos.md"
  read -r -p "Press Return to close."
  exit 1
fi
exec .venv/bin/python -m ultron.ultron_desktop --open

#!/usr/bin/env bash
# Shortcut: ./start.sh          starts the tray, orb and HUD
#           ./start.sh orb      starts the Orbit orb only (macOS)
exec "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/scripts/start.sh" "$@"

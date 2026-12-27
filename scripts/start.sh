#!/usr/bin/env bash
# One-command launcher for Ultron.
#   ./scripts/start.sh          # tray + orb + HUD
#   ./scripts/start.sh orb      # Orbit orb only (macOS)
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

MODE="${1:-desktop}"
if [ "$#" -gt 0 ]; then
  shift
fi
case "$MODE" in
  desktop|orb) ;;
  -h|--help)
    echo "Usage: ./scripts/start.sh [desktop|orb]"
    exit 0
    ;;
  *)
    echo "Unknown mode '$MODE'. Use 'desktop' or 'orb'." >&2
    exit 2
    ;;
esac

export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:$PATH"

export_needed() {
  if [ ! -x .venv/bin/python ]; then
    return 0
  fi
  if ! .venv/bin/python -c "import ultron.ultron_desktop, playwright, docx, pdfplumber, reportlab, openpyxl, pptx" >/dev/null 2>&1; then
    return 0
  fi
  return 1
}

if export_needed; then
  if ! command -v uv >/dev/null 2>&1; then
    echo "Ultron needs uv to install its packages."
    echo "Install it from https://docs.astral.sh/uv/getting-started/installation/"
    echo "Then run this launcher again."
    exit 1
  fi
  echo "Setting up Ultron for the first time..."
  uv sync --no-dev --extra desktop --extra ultron-desktop --extra browser --extra channel-twilio
fi

if [ "$MODE" = "desktop" ] && { ! command -v node >/dev/null 2>&1 || ! command -v npm >/dev/null 2>&1; }; then
  if [ -f src/ultron/server/static/index.html ]; then
    echo "Node.js is missing; using the built HUD with the local server."
  else
    echo "Note: Node.js 22+ is needed for the browser HUD. The orb and voice still work."
  fi
fi

case "$MODE" in
  desktop)
    exec .venv/bin/python -m ultron.ultron_desktop --open "$@"
    ;;
  orb)
    exec .venv/bin/python -m ultron.ultron_orbit "$@"
    ;;
esac

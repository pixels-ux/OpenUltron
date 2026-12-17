"""App-usage tracker for Ultron ("what apps did I use today?").

Works on Windows and macOS. Every 5 s, records which app is in the foreground,
unless the user has been idle for 2+ minutes. Only app names are stored (never
window titles: they can hold email subjects or document names that would then
reach the cloud model). Data stays in ~/.openjarvis/app_usage.db as seconds per
app per day.
"""

from __future__ import annotations

import logging
import sqlite3
import subprocess
import sys
import threading
import time
from datetime import date, timedelta
from typing import Any

from ultron.core.paths import get_config_dir
from ultron.power_mode import on_battery, profile

logger = logging.getLogger(__name__)

DB_PATH = get_config_dir() / "app_usage.db"
IDLE_LIMIT_S = 120

# Friendly names for common executables; anything else is title-cased.
_NAMES = {
    "msedge": "Microsoft Edge",
    "chrome": "Google Chrome",
    "firefox": "Firefox",
    "brave": "Brave",
    "code": "VS Code",
    "cursor": "Cursor",
    "devenv": "Visual Studio",
    "idea64": "IntelliJ IDEA",
    "pycharm64": "PyCharm",
    "windowsterminal": "Windows Terminal",
    "cmd": "Command Prompt",
    "powershell": "PowerShell",
    "pwsh": "PowerShell",
    "explorer": "File Explorer",
    "claude": "Claude",
    "winword": "Word",
    "excel": "Excel",
    "powerpnt": "PowerPoint",
    "outlook": "Outlook",
    "olk": "Outlook",
    "onenote": "OneNote",
    "teams": "Microsoft Teams",
    "ms-teams": "Microsoft Teams",
    "telegram": "Telegram",
    "whatsapp": "WhatsApp",
    "spotify": "Spotify",
    "vlc": "VLC",
    "notepad": "Notepad",
    "unity": "Unity",
    "slack": "Slack",
    "discord": "Discord",
    "zoom": "Zoom",
    "obs64": "OBS Studio",
    "photoshop": "Photoshop",
    "afterfx": "After Effects",
    "premiere": "Premiere Pro",
}
_IGNORE_MAC = {
    "loginwindow",
    "screensaverengine",
    "notificationcenter",
    "controlcenter",
    "dock",
}
_IGNORE = {
    "lockapp",
    "searchhost",
    "shellexperiencehost",
    "startmenuexperiencehost",
    "applicationframehost",
}

_started = False
_lock = threading.Lock()
_current = ""
_monitor_until = 0.0


def allow_monitoring(minutes: int = 30) -> None:
    """Allow activity monitoring on battery for a short time, when asked."""
    global _monitor_until
    _monitor_until = time.time() + max(1, int(minutes)) * 60


def monitoring_allowed() -> bool:
    """Background activity tracking is off on battery unless the user asked."""
    return not on_battery() or time.time() < _monitor_until


def _db() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB_PATH, timeout=10)
    con.execute(
        "CREATE TABLE IF NOT EXISTS usage (day TEXT, app TEXT, seconds INTEGER, PRIMARY KEY (day, app))"
    )
    return con


def _idle_seconds_mac() -> float:
    """Seconds since the last key press or click (macOS, via ioreg)."""
    try:
        r = subprocess.run(
            ["ioreg", "-c", "IOHIDSystem"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        for line in (r.stdout or "").splitlines():
            if "HIDIdleTime" in line:
                return int(line.rsplit("=", 1)[1].strip()) / 1e9
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return 0.0


def _foreground_app_mac() -> str | None:
    """Friendly name of the frontmost Mac app, or None if idle/locked/unknown."""
    if _idle_seconds_mac() > IDLE_LIMIT_S:
        return None
    try:
        r = subprocess.run(
            [
                "osascript",
                "-e",
                'tell application "System Events" to get name of first application process whose frontmost is true',
            ],
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    name = (r.stdout or "").strip()
    if not name:
        return None
    key = name.lower()
    if key in _IGNORE_MAC:
        return None
    return name


def _foreground_app() -> str | None:
    """Friendly name of the foreground app, or None if idle/locked/unknown."""
    if sys.platform == "darwin":
        return _foreground_app_mac()
    import ctypes
    import ctypes.wintypes as w

    import psutil

    user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32

    class LASTINPUTINFO(ctypes.Structure):
        _fields_ = [("cbSize", w.UINT), ("dwTime", w.DWORD)]

    info = LASTINPUTINFO(cbSize=ctypes.sizeof(LASTINPUTINFO))
    if user32.GetLastInputInfo(ctypes.byref(info)):
        if (kernel32.GetTickCount() - info.dwTime) / 1000 > IDLE_LIMIT_S:
            return None
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return None
    pid = w.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    try:
        exe = psutil.Process(pid.value).name()
    except (psutil.Error, ValueError):
        return None
    key = exe.lower().removesuffix(".exe")
    if key in _IGNORE:
        return None
    return _NAMES.get(key, key.replace("_", " ").title())


def _loop() -> None:
    global _current
    con = _db()
    while True:
        if not monitoring_allowed():
            _current = ""
            time.sleep(60)
            continue
        interval = int(profile()["app_tracker_s"])
        try:
            app = _foreground_app()
            _current = app or ""
            if app:
                con.execute(
                    "INSERT INTO usage VALUES (?, ?, ?) ON CONFLICT(day, app) DO UPDATE SET seconds = seconds + ?",
                    (date.today().isoformat(), app, interval, interval),
                )
                con.commit()
        except Exception:
            logger.debug("App tracker sample failed", exc_info=True)
        time.sleep(interval)


def start() -> None:
    """Start the background sampler once (Windows and macOS)."""
    global _started
    with _lock:
        if _started or sys.platform not in ("win32", "darwin"):
            return
        _started = True
    threading.Thread(target=_loop, name="ultron-app-tracker", daemon=True).start()


def usage(day: str = "today", top: int = 10) -> dict[str, Any]:
    """Minutes per app for 'today', 'yesterday' or an ISO date (YYYY-MM-DD)."""
    d = {"today": date.today(), "yesterday": date.today() - timedelta(days=1)}.get(
        str(day).lower().strip()
    )
    if d is None:
        try:
            d = date.fromisoformat(str(day).strip())
        except ValueError:
            d = date.today()
    with _db() as con:
        rows = con.execute(
            "SELECT app, seconds FROM usage WHERE day = ? ORDER BY seconds DESC LIMIT ?",
            (d.isoformat(), max(1, min(int(top or 10), 30))),
        ).fetchall()
    return {
        "day": d.isoformat(),
        "total_minutes": round(sum(s for _, s in rows) / 60),
        "apps": [{"app": a, "minutes": round(s / 60, 1)} for a, s in rows],
        "current_app": _current or None,
    }


if __name__ == "__main__":  # self-check: one sample, then today's totals
    print("foreground now:", _foreground_app())
    print(usage("today", 5))

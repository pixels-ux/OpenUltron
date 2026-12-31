"""Power modes for the desktop app and local server.

Modes only change passive background work and cache lifetime. Explicit
requests still work in every mode: saying "Ultron" wakes the microphone,
screen reading reads the screen, and quick actions run.

``auto`` uses Performance while the computer is on adapter power and
Balanced while it runs on battery. The three manual choices always win.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from typing import Any

from ultron.core.paths import get_config_dir

SETTINGS = get_config_dir() / "desktop.json"
MODES = ("balanced", "performance", "saver")
CHOICES = ("auto", *MODES)
DEFAULT_CHOICE = "auto"
DEFAULT_MODE = "balanced"
SETTINGS_VERSION = 2
LABELS = {
    "auto": "Automatic (adapter / battery)",
    "balanced": "Balanced",
    "performance": "Performance",
    "saver": "Battery saver",
}
PROFILES: dict[str, dict[str, Any]] = {
    "performance": {
        "events_sleep_s": 2.0,
        "orb_frame_s": 0.045,
        "app_tracker_s": 5,
        "tray_follow_s": 1.0,
        "power_check_s": 10.0,
        "vision_keep_alive": "-1",
        "warm_vision": True,
    },
    "balanced": {
        "events_sleep_s": 4.0,
        "orb_frame_s": 0.07,
        "app_tracker_s": 15,
        "tray_follow_s": 2.0,
        "power_check_s": 15.0,
        "vision_keep_alive": "0",
        "warm_vision": False,
    },
    "saver": {
        "events_sleep_s": 15.0,
        "orb_frame_s": 0.16,
        "app_tracker_s": 60,
        "tray_follow_s": 5.0,
        "power_check_s": 30.0,
        "vision_keep_alive": "0",
        "warm_vision": False,
    },
}


def normalize_choice(value: Any) -> str:
    choice = str(value or "").strip().lower()
    return choice if choice in CHOICES else DEFAULT_CHOICE


def migrate_settings(data: Any) -> dict[str, Any]:
    """Return desktop settings with current defaults applied.

    Version 2 turns White orb and Meeting mode off for older saved settings.
    Later user changes are kept because the saved record then has version 2.
    """
    if not isinstance(data, dict):
        return {}
    out = dict(data)
    try:
        version = int(out.get("settings_version") or 1)
    except (TypeError, ValueError):
        version = 1
    if version < SETTINGS_VERSION:
        out["meeting_mode"] = False
        out["transparent_orb"] = False
        out["settings_version"] = SETTINGS_VERSION
    return out


def reset_meeting_mode() -> bool:
    """Turn Meeting mode off when Ultron starts. Keep all other settings."""
    try:
        data = json.loads(SETTINGS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if not isinstance(data, dict) or not data.get("meeting_mode"):
        return False
    data["meeting_mode"] = False
    tmp = SETTINGS.with_name(
        f".{SETTINGS.name}.{os.getpid()}.{threading.get_ident()}.tmp"
    )
    try:
        SETTINGS.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
        os.replace(tmp, SETTINGS)
    except OSError:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        return False
    return True


def on_ac_power() -> bool | None:
    """True on adapter power, False on battery, None when unknown."""
    try:
        import psutil

        battery = psutil.sensors_battery()
    except Exception:
        battery = None
    if battery is not None and battery.power_plugged is not None:
        return bool(battery.power_plugged)
    if sys.platform == "darwin":
        try:
            r = subprocess.run(
                ["pmset", "-g", "batt"],
                capture_output=True,
                text=True,
                timeout=3,
            )
            if "AC Power" in (r.stdout or ""):
                return True
            if "Battery Power" in (r.stdout or ""):
                return False
        except (OSError, subprocess.SubprocessError):
            pass
    elif sys.platform == "win32":
        try:
            import ctypes

            class _Power(ctypes.Structure):
                _fields_ = [
                    ("ACLineStatus", ctypes.c_ubyte),
                    ("BatteryFlag", ctypes.c_ubyte),
                    ("BatteryLifePercent", ctypes.c_ubyte),
                    ("SystemStatusFlag", ctypes.c_ubyte),
                    ("BatteryLifeTime", ctypes.c_ulong),
                    ("BatteryFullLifeTime", ctypes.c_ulong),
                ]

            status = _Power()
            if ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(status)):
                if status.ACLineStatus == 1:
                    return True
                if status.ACLineStatus == 0:
                    return False
        except Exception:
            pass
    return None


def on_battery() -> bool:
    """True when the computer is running on battery power."""
    return on_ac_power() is False


def battery_percent() -> int | None:
    """Current battery charge 0-100, or None when unknown."""
    try:
        import psutil

        battery = psutil.sensors_battery()
    except Exception:
        battery = None
    if battery is not None and battery.percent is not None:
        return int(battery.percent)
    if sys.platform == "darwin":
        try:
            r = subprocess.run(
                ["pmset", "-g", "batt"],
                capture_output=True,
                text=True,
                timeout=3,
            )
            line = (r.stdout or "")
            if "InternalBattery" in line:
                for part in line.split():
                    if part.endswith("%"):
                        return int(part.rstrip("%"))
        except (OSError, subprocess.SubprocessError):
            pass
    return None


def mode_for_choice(choice: Any, plugged: bool | None = None) -> str:
    choice = normalize_choice(choice)
    if choice in MODES:
        return choice
    if plugged is None:
        plugged = on_ac_power()
    return "performance" if plugged is True else "balanced"


def normalize_mode(value: Any) -> str:
    return mode_for_choice(value)


def current_choice() -> str:
    try:
        data = json.loads(SETTINGS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return DEFAULT_CHOICE
    data = migrate_settings(data)
    return normalize_choice(data.get("power_mode"))


def current_mode() -> str:
    return mode_for_choice(current_choice())


def meeting_mode() -> bool:
    """True while the desktop app is in Meeting mode (text only)."""
    try:
        data = json.loads(SETTINGS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return bool(migrate_settings(data).get("meeting_mode"))


def profile(mode: Any = None) -> dict[str, Any]:
    effective = current_mode() if mode is None else mode_for_choice(mode)
    return PROFILES[effective]

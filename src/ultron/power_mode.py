"""Power modes for the desktop app and local server.

Modes only change passive background work and cache lifetime. Explicit
requests still work in every mode: saying "Ultron" wakes the microphone,
screen reading reads the screen, and quick actions run.
"""

from __future__ import annotations

import json
from typing import Any

from ultron.core.paths import get_config_dir

SETTINGS = get_config_dir() / "desktop.json"
MODES = ("balanced", "performance", "saver")
DEFAULT_MODE = "balanced"
LABELS = {
    "balanced": "Balanced",
    "performance": "Performance",
    "saver": "Battery saver",
}
PROFILES: dict[str, dict[str, Any]] = {
    "performance": {
        "events_sleep_s": 2.0,
        "orb_frame_s": 0.07,
        "app_tracker_s": 5,
        "tray_follow_s": 1.0,
        "vision_keep_alive": "-1",
        "warm_vision": True,
    },
    "balanced": {
        "events_sleep_s": 4.0,
        "orb_frame_s": 0.12,
        "app_tracker_s": 15,
        "tray_follow_s": 2.0,
        "vision_keep_alive": "10m",
        "warm_vision": True,
    },
    "saver": {
        "events_sleep_s": 15.0,
        "orb_frame_s": 0.25,
        "app_tracker_s": 60,
        "tray_follow_s": 5.0,
        "vision_keep_alive": "2m",
        "warm_vision": False,
    },
}


def normalize_mode(value: Any) -> str:
    mode = str(value or "").strip().lower()
    return mode if mode in PROFILES else DEFAULT_MODE


def current_mode() -> str:
    try:
        data = json.loads(SETTINGS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return DEFAULT_MODE
    return normalize_mode(data.get("power_mode") if isinstance(data, dict) else None)


def profile(mode: Any = None) -> dict[str, Any]:
    return PROFILES[current_mode() if mode is None else normalize_mode(mode)]

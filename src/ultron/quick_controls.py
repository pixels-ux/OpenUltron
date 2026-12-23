"""Shared Quick settings state for the HUD and the desktop app.

The desktop app stores its switches in ``desktop.json``. Both the tray and the
web/HUD Quick settings panel read and write that one record, so Meeting mode,
White orb, listening, and power mode stay in step everywhere.
"""

from __future__ import annotations

import json
import os
import threading
from typing import Any

from ultron import quick_actions
from ultron.core.paths import get_config_dir
from ultron.orb_render import ACCENTS, normalize_orb_settings
from ultron.power_mode import (
    CHOICES,
    LABELS,
    current_choice,
    meeting_mode,
    normalize_choice,
    on_battery,
)

SETTINGS = get_config_dir() / "desktop.json"
BOOL_KEYS = ("meeting_mode", "transparent_orb", "listening", "private_voice")


def _read() -> dict[str, Any]:
    try:
        data = json.loads(SETTINGS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write(data: dict[str, Any]) -> None:
    SETTINGS.parent.mkdir(parents=True, exist_ok=True)
    tmp = SETTINGS.with_name(
        f".{SETTINGS.name}.{os.getpid()}.{threading.get_ident()}.tmp"
    )
    try:
        tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
        os.replace(tmp, SETTINGS)
    except OSError:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def current_accent(data: dict[str, Any] | None = None) -> str:
    """The one accent shared by main Ultron and every floating orb."""
    data = _read() if data is None else data
    accent = data.get("accent")
    return str(accent) if isinstance(accent, str) and accent in ACCENTS else "ultron"


def state() -> dict[str, Any]:
    """Everything the Quick settings card needs to draw itself."""
    data = _read()
    return {
        "meeting_mode": meeting_mode(),
        "white_orb": bool(data.get("transparent_orb")),
        "listening": bool(data.get("listening", True)),
        "private_voice": bool(data.get("private_voice")),
        "power_mode": current_choice(),
        "on_battery": on_battery(),
        "accent": current_accent(data),
        "power_modes": [{"value": c, "label": LABELS[c]} for c in CHOICES],
        # The Quick settings row is always shown, like on the desktop orb hover card.
        "actions": quick_actions.actions_for_hud()
        + [
            {
                "label": quick_actions.SETTINGS_ACTION[0],
                "prompt": quick_actions.SETTINGS_ACTION[1],
            }
        ],
        "enabled": quick_actions.load_enabled(),
    }


def set_control(key: str, value: Any) -> dict[str, Any]:
    """Change one Quick settings switch and return the new state."""
    if key not in (*BOOL_KEYS, "power_mode", "accent"):
        raise ValueError(f"unknown quick setting: {key}")
    data = _read()
    if key == "accent":
        accent = str(value)
        if accent not in ACCENTS:
            raise ValueError(f"unknown accent: {accent}")
        data["accent"] = accent
        orb = data.get("orb") if isinstance(data.get("orb"), dict) else {}
        data["orb"] = normalize_orb_settings({**orb, "accent": accent})
    elif key == "power_mode":
        data[key] = normalize_choice(value)
    else:
        data[key] = bool(value)
    _write(data)
    return state()

"""Per-tool permissions: use one risky tool without Full access mode.

Full access mode stays the master switch. These choices let the user allow
one area at a time. They are saved on this PC and the model cannot change
them; only the user changes them in Settings.
"""

from __future__ import annotations

import json
import threading
from typing import Any

from ultron.core.paths import get_config_dir

STATE = get_config_dir() / "tool_permissions.json"
_LOCK = threading.RLock()

GROUPS: list[dict[str, str]] = [
    {
        "key": "shell",
        "label": "Run terminal commands",
        "description": (
            "Let run_shell run commands as your user without turning on Full "
            "access mode. That includes installs, file changes and network use."
        ),
    },
    {
        "key": "passwords",
        "label": "Use saved logins and passwords",
        "description": (
            "Let Ultron fill saved web logins, type saved passwords in desktop "
            "apps, and list, save or delete vault entries. Password values stay "
            "hidden from the cloud model and logs."
        ),
    },
    {
        "key": "risky_actions",
        "label": "Risky laptop actions without asking",
        "description": (
            "Quit apps, change startup apps, edit or delete files and power "
            "actions run without a yes/no question. Sending mail, paying and "
            "placing orders still need your approval."
        ),
    },
]
_KEYS = {g["key"] for g in GROUPS}


def load() -> dict[str, bool]:
    """Read saved choices. Missing or broken files mean everything is off."""
    data = {g["key"]: False for g in GROUPS}
    try:
        raw = json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return data
    if isinstance(raw, dict):
        for key in data:
            data[key] = raw.get(key) is True
    return data


def enabled(key: str) -> bool:
    """True when the user allowed this tool group."""
    return bool(load().get(key))


def set_enabled(key: str, value: bool) -> dict[str, Any]:
    """Turn one tool group on or off and return the new state."""
    if key not in _KEYS:
        raise ValueError(f"unknown tool permission: {key}")
    with _LOCK:
        data = load()
        data[key] = bool(value)
        STATE.parent.mkdir(parents=True, exist_ok=True)
        tmp = STATE.with_name(f".{STATE.name}.tmp")
        tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
        tmp.replace(STATE)
    return state()


def state() -> dict[str, Any]:
    """Groups with labels and their on/off choice."""
    data = load()
    return {
        "groups": [{**group, "enabled": data[group["key"]]} for group in GROUPS],
        "enabled": [group["key"] for group in GROUPS if data[group["key"]]],
    }

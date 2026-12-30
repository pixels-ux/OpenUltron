"""Per-tool permissions: use one risky tool without Full access mode.

Full access mode stays the master switch. These choices let the user allow
one area at a time. They are saved on this PC and the model cannot change
them; only the user changes them in Settings.
"""

from __future__ import annotations

import json
import threading
import time
from datetime import datetime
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
_TEMP_KEY = "passwords_until"


def _read_raw() -> dict[str, Any]:
    data: dict[str, Any] = {g["key"]: False for g in GROUPS}
    data[_TEMP_KEY] = 0.0
    try:
        raw = json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return data
    if isinstance(raw, dict):
        for key in _KEYS:
            data[key] = raw.get(key) is True
        try:
            data[_TEMP_KEY] = float(raw.get(_TEMP_KEY) or 0.0)
        except (TypeError, ValueError):
            data[_TEMP_KEY] = 0.0
    return data


def _write_raw(data: dict[str, Any]) -> None:
    STATE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE.with_name(f".{STATE.name}.tmp")
    tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    tmp.replace(STATE)


def _temporary_until() -> float:
    until = _read_raw()[_TEMP_KEY]
    return until if until > time.time() else 0.0


def load() -> dict[str, bool]:
    """Read saved choices. Missing or broken files mean everything is off."""
    raw = _read_raw()
    data = {key: raw[key] for key in _KEYS}
    if raw[_TEMP_KEY] > time.time():
        data["passwords"] = True
    return data


def enabled(key: str) -> bool:
    """True when the user allowed this tool group (or its timer is active)."""
    return bool(load().get(key))


def set_enabled(key: str, value: bool) -> dict[str, Any]:
    """Turn one tool group on or off and return the new state."""
    if key not in _KEYS:
        raise ValueError(f"unknown tool permission: {key}")
    with _LOCK:
        raw = _read_raw()
        raw[key] = bool(value)
        if key == "passwords":
            raw[_TEMP_KEY] = 0.0
        _write_raw(raw)
    return state()


def set_temporary(key: str, minutes: int = 15) -> dict[str, Any]:
    """Allow a tool group for a short time. Saved logins support this."""
    if key != "passwords":
        raise ValueError("Only saved logins can be allowed for a short time.")
    try:
        value = int(minutes)
    except (TypeError, ValueError) as exc:
        raise ValueError("Temporary time must be whole minutes.") from exc
    if value < 1 or value > 120:
        raise ValueError("Temporary time must be between 1 and 120 minutes.")
    with _LOCK:
        raw = _read_raw()
        raw[_TEMP_KEY] = time.time() + value * 60
        _write_raw(raw)
    return state()


def clear_temporary(key: str = "passwords") -> dict[str, Any]:
    if key not in _KEYS:
        raise ValueError(f"unknown tool permission: {key}")
    with _LOCK:
        raw = _read_raw()
        raw[_TEMP_KEY] = 0.0
        _write_raw(raw)
    return state()


def state() -> dict[str, Any]:
    """Groups with labels, their on/off choice and any temporary access."""
    raw = _read_raw()
    now = time.time()
    until = raw[_TEMP_KEY] if raw[_TEMP_KEY] > now else 0.0
    groups: list[dict[str, Any]] = []
    for group in GROUPS:
        active = bool(raw[group["key"]])
        item: dict[str, Any] = {**group, "enabled": active}
        if group["key"] == "passwords" and until:
            item["enabled"] = True
            item["temporary"] = True
            item["expires_at"] = datetime.fromtimestamp(until).isoformat(
                timespec="seconds"
            )
            item["remaining_seconds"] = max(0, int(until - now))
        groups.append(item)
    temporary: list[dict[str, Any]] = []
    if until:
        temporary.append(
            {
                "key": "passwords",
                "expires_at": datetime.fromtimestamp(until).isoformat(
                    timespec="seconds"
                ),
                "remaining_seconds": max(0, int(until - now)),
            }
        )
    return {
        "groups": groups,
        "enabled": [group["key"] for group in GROUPS if any(
            g["key"] == group["key"] and g["enabled"] for g in groups
        )],
        "temporary": temporary,
    }

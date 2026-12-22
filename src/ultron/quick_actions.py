"""Quick actions shown when the pointer rests on the floating orb.

Each item is (label, prompt). An empty prompt means hide the orb.
The prompt goes to Ultron as a normal question; the instant commands in
``ultron_brain`` answer most of them without a model call.

The action list can be changed in the HUD Settings panel. The enabled labels
are stored in ~/.openjarvis/quick_actions.json. The hover panel also always
shows a "Quick settings" row that opens that panel.
"""

from __future__ import annotations

import json
from typing import Any

from ultron.core.paths import get_config_dir

QUICK_ACTIONS = (
    ("System check", "Check my system status: battery, CPU, memory and disk."),
    ("What time is it?", "What time is it?"),
    ("Play / pause music", "Pause the music"),
    ("Mute sound", "Mute the sound"),
    ("Volume up", "Turn the volume up"),
    ("Volume down", "Turn the volume down"),
    ("Lock screen", "Lock my screen"),
    ("Hide orb", ""),
)

SETTINGS_PROMPT = "__settings__"
SETTINGS_ACTION = ("Quick settings", SETTINGS_PROMPT)
SETTINGS_FILE = get_config_dir() / "quick_actions.json"
_LABELS = [label for label, _prompt in QUICK_ACTIONS]


def load_enabled() -> list[str]:
    """Labels of the hover actions that are turned on (default: all)."""
    try:
        data: Any = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return list(_LABELS)
    if not isinstance(data, dict) or not isinstance(data.get("enabled"), list):
        return list(_LABELS)
    wanted = {str(x) for x in data["enabled"]}
    # Older settings may still list the removed "Where am I?" action.
    if "Where am I?" in wanted:
        wanted.add("System check")
    return [label for label in _LABELS if label in wanted]


def save_enabled(labels: list[str]) -> list[str]:
    """Save the enabled hover actions in the menu order."""
    wanted = {str(label) for label in labels}
    enabled = [label for label in _LABELS if label in wanted]
    try:
        SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
        SETTINGS_FILE.write_text(json.dumps({"enabled": enabled}, indent=1))
    except OSError:
        pass
    return enabled


def actions_for_hud() -> list[dict[str, str]]:
    return [{"label": label, "prompt": prompt} for label, prompt in QUICK_ACTIONS]


def hover_actions(include_settings: bool = True) -> list[tuple[str, str]]:
    """Enabled hover actions plus the fixed Quick settings row."""
    enabled = set(load_enabled())
    out = [(label, prompt) for label, prompt in QUICK_ACTIONS if label in enabled]
    if include_settings:
        out.append(SETTINGS_ACTION)
    return out

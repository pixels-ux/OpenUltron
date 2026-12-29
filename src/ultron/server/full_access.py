"""Full access mode: let Ultron act without asking and use saved passwords.

Off by default. The user turns it on in Settings > Full access mode after
reading the warning list. The AI model can never turn it on. While it is on:

- risky laptop actions (quit apps, delete or edit files, power actions) run
  without the usual yes/no question;
- the shell tool (``run_shell``) runs terminal commands;
- the vault tools read and save passwords in the encrypted vault.

The user can turn it off in Settings, or say "turn off full access mode".
"""

from __future__ import annotations

import contextvars
import json
import threading
from datetime import datetime
from typing import Any

from ultron.core import vault
from ultron.core.paths import get_config_dir

STATE = get_config_dir() / "full_access.json"
_LOCK = threading.RLock()
# True only while a local Ollama model is answering. Saved passwords are
# released to a local model only; the cloud model never sees them.
_LOCAL_MODEL: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "ultron_local_model", default=False
)

WARNINGS: list[str] = [
    "Runs terminal commands as your user with run_shell. That includes "
    "installing or removing apps, changing settings, reading, changing or "
    "deleting any file your user can reach, and sending data over the network.",
    "Does risky laptop actions without asking: quits apps, cleans temporary "
    "files, changes startup apps, edits, renames, moves and deletes files, and "
    "locks, sleeps, restarts or shuts down the laptop.",
    "Logs in for you with the logins you saved in the Ultron vault, on "
    "websites like Gmail, Outlook or Google Classroom and in desktop apps. It "
    "types the saved email or username and the saved password for you; the "
    "password value never goes to the cloud model or the action log.",
    "Acts in your logged-in apps and in the Ultron browser, including accounts "
    "that are already signed in.",
    "The AI model can see command output and files when it uses these tools. "
    "With a cloud model, that text goes to the model provider. With a local "
    "Ollama model, it stays on this laptop.",
    "Web pages, emails and documents can hold hidden instructions. In this "
    "mode Ultron can carry them out, so use sources you trust.",
    "Ultron still asks before sending email, placing orders and making "
    "payments. Say 'turn off full access mode' or use Settings to stop the "
    "mode at any time.",
]


def _audit(entry: str) -> None:
    log = STATE.with_name("full_access.log")
    try:
        with _LOCK, log.open("a", encoding="utf-8") as fh:
            fh.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} {entry}\n")
    except OSError:
        pass


def set_local_model(active: bool) -> None:
    _LOCAL_MODEL.set(bool(active))


def local_model_active() -> bool:
    return _LOCAL_MODEL.get()


def load() -> dict[str, Any]:
    """Read the saved mode. Missing or broken files mean the mode is off."""
    data: dict[str, Any] = {"enabled": False, "acknowledged_at": ""}
    try:
        raw = json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return data
    if isinstance(raw, dict):
        data["enabled"] = raw.get("enabled") is True
        at = raw.get("acknowledged_at")
        data["acknowledged_at"] = at if isinstance(at, str) else ""
    return data


def is_enabled() -> bool:
    return bool(load()["enabled"])


def vault_ready() -> bool:
    try:
        import cryptography  # noqa: F401

        return True
    except ImportError:
        return False


def state() -> dict[str, Any]:
    """Status, the full warning list and saved password names (never values)."""
    data = load()
    try:
        names = vault.vault_names()
        raw_entries = vault.vault_entries()
    except Exception:
        names = []
        raw_entries = []
    from ultron.server.login_recipes import for_site

    entries = []
    for entry in raw_entries:
        recipe = for_site(entry["name"], entry.get("site", ""))
        entries.append(
            {
                **entry,
                "recipe": recipe["label"] if recipe else "",
                "login_steps": list(recipe["steps"]) if recipe else [],
            }
        )
    return {
        "enabled": data["enabled"],
        "acknowledged_at": data["acknowledged_at"],
        "warnings": list(WARNINGS),
        "vault": names,
        "vault_entries": entries,
        "vault_ready": vault_ready(),
    }


def set_enabled(enabled: bool, acknowledge: bool = False) -> dict[str, Any]:
    """Turn the mode on (needs acknowledge=True) or off. Returns the new state."""
    with _LOCK:
        data = load()
        if enabled:
            if not acknowledge:
                raise ValueError(
                    "Read the warning list and tick the box before you turn "
                    "on Full access mode."
                )
            if not data["enabled"]:
                _audit("enabled (user acknowledged the warnings)")
            data["enabled"] = True
            data["acknowledged_at"] = datetime.now().isoformat(timespec="seconds")
        else:
            if data["enabled"]:
                _audit("disabled")
            data["enabled"] = False
        STATE.parent.mkdir(parents=True, exist_ok=True)
        tmp = STATE.with_name(f".{STATE.name}.tmp")
        tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
        tmp.replace(STATE)
    return state()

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
import time
from datetime import datetime
from typing import Any
from urllib.parse import urlparse

from ultron.core import vault
from ultron.core.paths import get_config_dir

STATE = get_config_dir() / "full_access.json"
_LOCK = threading.RLock()
_MONITOR_LOCK = threading.Lock()
_MONITOR_STARTED = False
DEFAULT_AUTO_LOCK_MINUTES = 15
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
    data: dict[str, Any] = {
        "enabled": False,
        "acknowledged_at": "",
        "auto_lock_minutes": DEFAULT_AUTO_LOCK_MINUTES,
        "last_used": 0.0,
        "always_ask_sites": [],
    }
    try:
        raw = json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return data
    if isinstance(raw, dict):
        data["enabled"] = raw.get("enabled") is True
        at = raw.get("acknowledged_at")
        data["acknowledged_at"] = at if isinstance(at, str) else ""
        try:
            minutes = int(raw.get("auto_lock_minutes", DEFAULT_AUTO_LOCK_MINUTES))
        except (TypeError, ValueError):
            minutes = DEFAULT_AUTO_LOCK_MINUTES
        data["auto_lock_minutes"] = max(0, min(minutes, 1440))
        try:
            data["last_used"] = float(raw.get("last_used") or 0.0)
        except (TypeError, ValueError):
            data["last_used"] = 0.0
        sites = raw.get("always_ask_sites")
        if isinstance(sites, list):
            data["always_ask_sites"] = [
                str(item) for item in sites if isinstance(item, str)
            ][:50]
    return data


def _save(data: dict[str, Any]) -> None:
    STATE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE.with_name(f".{STATE.name}.tmp")
    tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    tmp.replace(STATE)


def is_enabled() -> bool:
    data = load()
    if not data["enabled"]:
        return False
    now = time.time()
    if data["last_used"] <= 0:
        data["last_used"] = now
        _save(data)
        return True
    minutes = data["auto_lock_minutes"]
    if minutes > 0 and now - data["last_used"] >= minutes * 60:
        _audit(f"auto-disabled after {minutes} minutes without use")
        data["enabled"] = False
        data["last_used"] = 0.0
        _save(data)
        return False
    return True


def touch() -> None:
    """Reset the Full access idle timer when the user or a tool uses it."""
    data = load()
    if data["enabled"]:
        data["last_used"] = time.time()
        _save(data)


def vault_ready() -> bool:
    try:
        import cryptography  # noqa: F401

        return True
    except ImportError:
        return False


def state() -> dict[str, Any]:
    """Status, warnings and saved login names (never values)."""
    active = is_enabled()
    data = load()
    try:
        names = vault.vault_names()
        raw_entries = vault.vault_entries()
    except Exception:
        names = []
        raw_entries = []
    try:
        lock_state = vault.lock_state()
    except Exception:
        lock_state = {
            "locked": False,
            "auto_lock_minutes": vault.DEFAULT_AUTO_LOCK_MINUTES,
            "reason": "",
        }
    from ultron.core import login_fields
    from ultron.server.login_recipes import for_site

    entries = []
    for entry in raw_entries:
        recipe = for_site(entry["name"], entry.get("site", ""))
        try:
            labels = login_fields.get(entry.get("site", ""), entry["name"])
        except Exception:
            labels = {}
        entries.append(
            {
                **entry,
                "recipe": recipe["label"] if recipe else "",
                "login_steps": list(recipe["steps"]) if recipe else [],
                "field_labels": labels,
            }
        )
    return {
        "enabled": active,
        "acknowledged_at": data["acknowledged_at"],
        "warnings": list(WARNINGS),
        "vault": names,
        "vault_entries": entries,
        "vault_ready": vault_ready(),
        "auto_lock_minutes": data["auto_lock_minutes"],
        "always_ask_sites": list(data["always_ask_sites"]),
        "vault_locked": bool(lock_state.get("locked")),
        "vault_lock_auto_minutes": int(
            lock_state.get("auto_lock_minutes") or vault.DEFAULT_AUTO_LOCK_MINUTES
        ),
        "vault_lock_reason": str(lock_state.get("reason") or ""),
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
            data["last_used"] = time.time()
            data["acknowledged_at"] = datetime.now().isoformat(timespec="seconds")
        else:
            if data["enabled"]:
                _audit("disabled")
            data["enabled"] = False
            data["last_used"] = 0.0
        _save(data)
    return state()


def set_auto_lock_minutes(minutes: int) -> dict[str, Any]:
    try:
        value = int(minutes)
    except (TypeError, ValueError) as exc:
        raise ValueError("Auto-lock time must be a whole number of minutes.") from exc
    if value < 0 or value > 1440:
        raise ValueError("Auto-lock time must be between 0 and 1440 minutes.")
    with _LOCK:
        data = load()
        data["auto_lock_minutes"] = value
        if data["enabled"] and data["last_used"] <= 0:
            data["last_used"] = time.time()
        _save(data)
    return state()


def set_always_ask_sites(sites: list[str]) -> dict[str, Any]:
    cleaned: list[str] = []
    for raw in sites or []:
        item = " ".join(str(raw or "").split()).strip().lower()[:120]
        if item:
            if "://" in item:
                parsed = urlparse(item)
                host = (parsed.hostname or "").lower()
                if host:
                    item = host
            if item not in cleaned:
                cleaned.append(item)
        if len(cleaned) >= 50:
            break
    with _LOCK:
        data = load()
        data["always_ask_sites"] = cleaned
        _save(data)
    return state()


def is_always_ask_site(name: str = "", site: str = "") -> bool:
    """True for bank sites and any site the user added to the always-ask list."""
    from ultron.server import login_recipes

    recipe = login_recipes.for_site(name, site)
    if recipe and recipe.get("id") == "bank":
        return True
    site_text = str(site or "").strip()
    candidate = site_text if "://" in site_text else f"https://{site_text}"
    host = (urlparse(candidate).hostname or "").lower() if site_text else ""
    text = f"{name} {site_text} {host}".lower()
    for item in load()["always_ask_sites"]:
        if item and (item in text or (host and item == host)):
            return True
    return False


def start_auto_lock_monitor() -> None:
    """Turn Full access mode off after the idle timer, even without requests."""
    global _MONITOR_STARTED
    with _MONITOR_LOCK:
        if _MONITOR_STARTED:
            return
        _MONITOR_STARTED = True

    def _loop() -> None:
        while True:
            try:
                is_enabled()
            except Exception:
                pass
            time.sleep(10)

    threading.Thread(
        target=_loop, name="ultron-full-access-auto-lock", daemon=True
    ).start()

"""Local encrypted vault backups on a schedule.

Backups are encrypted files in a local folder. They use a random local key
stored with owner-only permissions, so no backup passphrase is typed for each
run. The last backup is verified by decrypting it in memory (a test restore)
without changing the live vault.
"""

from __future__ import annotations

import json
import secrets
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from ultron.core import vault
from ultron.core.paths import get_config_dir

DEFAULT_INTERVAL_DAYS = 7
_KEEP_FILES = 20
_LOCK = threading.RLock()
_SCHEDULER_LOCK = threading.Lock()
_SCHEDULER_STARTED = False


def _settings_path() -> Path:
    return get_config_dir() / "vault_backups.json"


def _key_path() -> Path:
    return get_config_dir() / ".vault_backup_key"


def _default_folder() -> Path:
    return get_config_dir() / "vault-backups"


def _key() -> str:
    """Return the local backup key, creating one on first use."""
    path = _key_path()
    if path.exists():
        value = path.read_text(encoding="utf-8").strip()
        if len(value) >= 24:
            return value
    value = secrets.token_urlsafe(32)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value, encoding="utf-8")
    try:
        path.chmod(0o600)
    except OSError:
        pass
    return value


def _load() -> dict[str, Any]:
    data: dict[str, Any] = {
        "enabled": False,
        "interval_days": DEFAULT_INTERVAL_DAYS,
        "last_backup_at": "",
        "last_result": "",
        "last_restore_test_at": "",
        "restore_test_ok": False,
    }
    try:
        raw = json.loads(_settings_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return data
    if not isinstance(raw, dict):
        return data
    data["enabled"] = raw.get("enabled") is True
    try:
        days = int(raw.get("interval_days", DEFAULT_INTERVAL_DAYS))
    except (TypeError, ValueError):
        days = DEFAULT_INTERVAL_DAYS
    data["interval_days"] = max(1, min(days, 90))
    for key in (
        "last_backup_at",
        "last_result",
        "last_restore_test_at",
    ):
        value = raw.get(key)
        data[key] = value if isinstance(value, str) else ""
    data["restore_test_ok"] = raw.get("restore_test_ok") is True
    return data


def _save(data: dict[str, Any]) -> None:
    path = _settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    tmp.replace(path)
    try:
        path.chmod(0o600)
    except OSError:
        pass


def _folder() -> Path:
    folder = _default_folder()
    folder.mkdir(parents=True, exist_ok=True)
    try:
        folder.chmod(0o700)
    except OSError:
        pass
    return folder


def _files() -> list[dict[str, Any]]:
    folder = _default_folder()
    if not folder.exists():
        return []
    items: list[dict[str, Any]] = []
    for path in folder.glob("*.uvault"):
        if not path.is_file():
            continue
        try:
            stat = path.stat()
        except OSError:
            continue
        items.append(
            {
                "name": path.name,
                "size": stat.st_size,
                "created_at": datetime.fromtimestamp(stat.st_mtime).isoformat(
                    timespec="seconds"
                ),
            }
        )
    return sorted(items, key=lambda item: item["created_at"], reverse=True)


def _prune() -> None:
    folder = _default_folder()
    if not folder.exists():
        return
    files = sorted(
        (p for p in folder.glob("*.uvault") if p.is_file()),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    for old in files[_KEEP_FILES:]:
        try:
            old.unlink()
        except OSError:
            pass


def state() -> dict[str, Any]:
    data = _load()
    files = _files()
    return {
        **data,
        "folder": str(_default_folder()),
        "files": files[:5],
        "file_count": len(files),
    }


def set_settings(
    enabled: bool | None = None, interval_days: int | None = None
) -> dict[str, Any]:
    with _LOCK:
        data = _load()
        if enabled is not None:
            data["enabled"] = bool(enabled)
        if interval_days is not None:
            try:
                days = int(interval_days)
            except (TypeError, ValueError) as exc:
                raise ValueError("Backup interval must be whole days.") from exc
            if days < 1 or days > 90:
                raise ValueError("Backup interval must be between 1 and 90 days.")
            data["interval_days"] = days
        _save(data)
    return state()


def _verify(data: bytes, passphrase: str) -> tuple[bool, list[str]]:
    summary = vault.backup_summary(data, passphrase)
    names = list(summary.get("names") or [])
    current = vault.vault_names()
    return names == current, names


def run_backup(now: datetime | None = None) -> dict[str, Any]:
    """Create one encrypted backup file, then test a restore in memory."""
    moment = now or datetime.now()
    with _LOCK:
        folder = _folder()
        stamp = moment.strftime("%Y%m%d-%H%M%S")
        target = folder / f"vault-backup-{stamp}.uvault"
        suffix = 2
        while target.exists():
            target = folder / f"vault-backup-{stamp}-{suffix}.uvault"
            suffix += 1
        key = _key()
        data = vault.export_backup(key)
        tmp = target.with_name(f".{target.name}.tmp")
        tmp.write_bytes(data)
        try:
            tmp.chmod(0o600)
        except OSError:
            pass
        tmp.replace(target)
        settings = _load()
        settings["last_backup_at"] = moment.isoformat(timespec="seconds")
        settings["last_result"] = f"ok: {target.name}"
        ok = False
        try:
            ok, names = _verify(data, key)
            plural = "s" if len(names) != 1 else ""
            settings["last_result"] += f" ({len(names)} login{plural})"
        except Exception as exc:
            settings["last_result"] += f"; restore test failed: {exc}"
        settings["last_restore_test_at"] = moment.isoformat(timespec="seconds")
        settings["restore_test_ok"] = ok
        _save(settings)
        _prune()
    return state()


def verify_latest() -> dict[str, Any]:
    """Test a restore from the newest backup without changing the live vault."""
    with _LOCK:
        files = _files()
        if not files:
            raise ValueError("There is no backup file to test yet.")
        path = _default_folder() / files[0]["name"]
        data = path.read_bytes()
        settings = _load()
        settings["last_restore_test_at"] = datetime.now().isoformat(timespec="seconds")
        try:
            ok, names = _verify(data, _key())
            settings["restore_test_ok"] = ok
            settings["last_result"] = (
                f"restore test ok: {files[0]['name']} ({len(names)} logins)"
                if ok
                else f"restore test found a mismatch in {files[0]['name']}"
            )
        except Exception as exc:
            settings["restore_test_ok"] = False
            settings["last_result"] = f"restore test failed: {exc}"
        _save(settings)
    return state()


def _due(settings: dict[str, Any], now: datetime) -> bool:
    if not settings.get("enabled"):
        return False
    last = str(settings.get("last_backup_at") or "")
    if not last:
        return True
    try:
        last_at = datetime.fromisoformat(last)
    except ValueError:
        return True
    return now - last_at >= timedelta(days=int(settings.get("interval_days") or 7))


def run_due(now: datetime | None = None) -> dict[str, Any] | None:
    """Run a scheduled backup when one is due. Returns None when not due."""
    moment = now or datetime.now()
    settings = _load()
    if not _due(settings, moment):
        return None
    return run_backup(moment)


def start_scheduler() -> None:
    """Start one background thread that checks for due backups."""
    global _SCHEDULER_STARTED
    with _SCHEDULER_LOCK:
        if _SCHEDULER_STARTED:
            return
        _SCHEDULER_STARTED = True

    def _loop() -> None:
        while True:
            try:
                run_due()
            except Exception:
                pass
            time.sleep(60)

    threading.Thread(target=_loop, name="ultron-vault-backup", daemon=True).start()

"""Encrypted credential vault shared by ``ultron vault`` and Full access mode.

Each entry stores a login like Apple Passwords or Google Password Manager:
the site or account name, the email/username, the password and an optional
site address. The vault is a Fernet-encrypted JSON map at
``~/.openjarvis/vault.enc``. The key lives next to it in ``.vault_key`` with
owner-only permissions. Both files stay on this PC.

Old vault files that map a name straight to a password still load: they get an
empty username and site.
"""

from __future__ import annotations

import base64
import csv
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import threading
import time
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from ultron.core.paths import get_config_dir

DEFAULT_AUTO_LOCK_MINUTES = 15
_OLD_PASSWORD_DAYS = 180
_LOCK_STATE_LOCK = threading.RLock()
_MONITOR_LOCK = threading.Lock()
_MONITOR_STARTED = False
_SCREEN_CACHE: dict[str, Any] = {"at": 0.0, "value": False}


def vault_paths() -> tuple[Path, Path]:
    """Return (data file, key file) for the current Ultron home."""
    base = get_config_dir()
    return base / "vault.enc", base / ".vault_key"


def _fernet() -> Any:
    try:
        from cryptography.fernet import Fernet
    except ImportError as exc:
        raise RuntimeError(
            "cryptography is not installed. Install it with: "
            "uv sync --extra security-signing"
        ) from exc
    data_file, key_file = vault_paths()
    if key_file.exists():
        key = key_file.read_bytes().strip()
    else:
        key = Fernet.generate_key()
        key_file.parent.mkdir(parents=True, exist_ok=True)
        key_file.write_bytes(key)
        try:
            key_file.chmod(0o600)
        except OSError:
            pass
    return Fernet(key)


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _normalize(raw: dict[str, Any]) -> dict[str, dict[str, str]]:
    """Make old (name -> password) and new (login record) files one shape."""
    out: dict[str, dict[str, str]] = {}
    for key, value in raw.items():
        name = str(key)
        if isinstance(value, dict):
            record = {
                "password": str(value.get("password") or ""),
                "username": str(value.get("username") or ""),
                "site": str(value.get("site") or ""),
                "updated_at": str(value.get("updated_at") or ""),
            }
        else:
            record = {
                "password": str(value or ""),
                "username": "",
                "site": "",
                "updated_at": "",
            }
        out[name] = record
    return out


def load_records() -> dict[str, dict[str, str]]:
    """Read and decrypt the vault as login records. Empty when unreadable."""
    data_file, _key_file = vault_paths()
    if not data_file.exists():
        return {}
    try:
        raw = _fernet().decrypt(data_file.read_bytes())
        data = json.loads(raw.decode())
    except Exception:
        return {}
    if not isinstance(data, dict):
        return {}
    return _normalize(data)


def load_vault() -> dict[str, str]:
    """Read the vault as name -> password, for callers that only need that."""
    return {name: record["password"] for name, record in load_records().items()}


def save_records(records: dict[str, dict[str, str]]) -> None:
    """Encrypt and save login records."""
    data_file, _key_file = vault_paths()
    data_file.parent.mkdir(parents=True, exist_ok=True)
    tmp = data_file.with_name(f".{data_file.name}.tmp")
    tmp.write_bytes(_fernet().encrypt(json.dumps(records).encode()))
    tmp.replace(data_file)
    try:
        data_file.chmod(0o600)
    except OSError:
        pass


def save_vault(data: dict[str, Any]) -> None:
    """Encrypt and save a name -> password map (old interface)."""
    records = _normalize(data)
    save_records(records)


def vault_set(name: str, value: str) -> None:
    """Set or change only the password of a login, keeping its username."""
    records = load_records()
    record = records.get(
        name, {"password": "", "username": "", "site": "", "updated_at": ""}
    )
    record["password"] = value
    record["updated_at"] = _now_iso()
    records[name] = record
    save_records(records)


def vault_set_login(
    name: str, username: str, password: str, site: str = ""
) -> None:
    """Save a full login: email or username, password and an optional site."""
    records = load_records()
    records[name] = {
        "password": password,
        "username": username,
        "site": site,
        "updated_at": _now_iso(),
    }
    save_records(records)


def vault_update_login(
    name: str,
    username: str | None = None,
    password: str | None = None,
    site: str | None = None,
) -> dict[str, str] | None:
    """Edit one saved login. Empty password keeps the current password."""
    records = load_records()
    record = records.get(name)
    if record is None:
        return None
    if username is not None:
        record["username"] = username
    if site is not None:
        record["site"] = site
    if password:
        record["password"] = password
    record["updated_at"] = _now_iso()
    records[name] = record
    save_records(records)
    return {"name": name, **record}


def vault_get(name: str) -> str | None:
    """Return the password for a saved login."""
    record = load_records().get(name)
    return None if record is None else record["password"]


def vault_entry(name: str) -> dict[str, str] | None:
    """Return one login record with name, username, password and site."""
    record = load_records().get(name)
    if record is None:
        return None
    return {
        "name": name,
        "password": record["password"],
        "username": record["username"],
        "site": record["site"],
    }


def vault_entries() -> list[dict[str, str]]:
    """List saved logins without their password values."""
    return [
        {
            "name": name,
            "username": record["username"],
            "site": record["site"],
        }
        for name, record in sorted(load_records().items())
    ]


def vault_names() -> list[str]:
    return sorted(load_records())


def vault_delete(name: str) -> bool:
    records = load_records()
    if name not in records:
        return False
    del records[name]
    save_records(records)
    return True


# -- password health ----------------------------------------------------------

def password_strength(password: str) -> str:
    """Simple strength label: weak, good or strong. Never returns the value."""
    value = str(password or "")
    if not value:
        return "none"
    classes = sum(
        (
            any(ch.islower() for ch in value),
            any(ch.isupper() for ch in value),
            any(ch.isdigit() for ch in value),
            any(not ch.isalnum() for ch in value),
        )
    )
    if len(value) < 12 or classes < 3:
        return "weak"
    if len(value) >= 16:
        return "strong"
    return "good"


def password_health() -> dict[str, Any]:
    """List weak, reused or old passwords. Password values never leave here."""
    records = load_records()
    counts = Counter(
        record["password"] for record in records.values() if record["password"]
    )
    now = datetime.now()
    entries: list[dict[str, Any]] = []
    for name, record in sorted(records.items()):
        issues: list[str] = []
        pw = record["password"]
        if not pw:
            issues.append("No password saved")
        else:
            if password_strength(pw) == "weak":
                issues.append("Weak password")
            if counts[pw] > 1:
                issues.append("Reused password")
        updated = record.get("updated_at", "")
        if updated:
            try:
                age = (now - datetime.fromisoformat(updated)).days
                if age > _OLD_PASSWORD_DAYS:
                    issues.append(f"Older than {_OLD_PASSWORD_DAYS} days")
            except ValueError:
                pass
        if issues:
            entries.append(
                {
                    "name": name,
                    "username": record["username"],
                    "site": record["site"],
                    "strength": password_strength(pw),
                    "issues": issues,
                }
            )
    return {"checked": len(records), "entries": entries}


# -- CSV import ---------------------------------------------------------------

_CSV_COLUMNS = {
    "name": ("name", "title", "label", "account", "login name", "site name"),
    "url": ("url", "website", "web site", "site", "site address", "login url"),
    "username": ("username", "email", "email address", "user", "login"),
    "password": ("password", "pass", "secret"),
}


def _header_key(cell: str) -> str:
    return re.sub(r"[^a-z0-9 ]+", "", str(cell or "").strip().lower())


def import_csv(text: str) -> dict[str, Any]:
    """Import Chrome, Apple Passwords or generic CSV text into the vault.

    The caller reads the CSV file locally and passes its text. This function
    does not save the CSV file. Password values are never returned.
    """
    raw = str(text or "")
    if len(raw.encode("utf-8", "ignore")) > 2_000_000:
        raise ValueError("The CSV file is too large (2 MB limit).")
    try:
        rows = list(csv.reader(io.StringIO(raw)))
    except csv.Error as exc:
        raise ValueError(f"The CSV file could not be read: {exc}") from exc
    nonempty = [row for row in rows if any(cell.strip() for cell in row)]
    if not nonempty:
        raise ValueError("The CSV file is empty.")
    header_index = -1
    columns: dict[str, int] = {}
    for index, row in enumerate(nonempty[:5]):
        keys = [_header_key(cell) for cell in row]
        found: dict[str, int] = {}
        for field, names in _CSV_COLUMNS.items():
            for col, key in enumerate(keys):
                if key in names:
                    found[field] = col
                    break
        if "password" in found:
            header_index = index
            columns = found
            break
    if header_index < 0 or "password" not in columns:
        raise ValueError(
            "The CSV needs a header row with a Password column. "
            "Chrome, Apple Passwords and generic CSV files work."
        )
    data_rows = nonempty[header_index + 1 :]
    if len(data_rows) > 2000:
        raise ValueError("The CSV has too many rows (2000 limit).")

    records = load_records()
    existing = set(records)
    imported: list[str] = []
    skipped = 0

    def cell(row: list[str], field: str) -> str:
        index = columns.get(field)
        if index is None or index >= len(row):
            return ""
        return str(row[index] or "").strip()

    for number, row in enumerate(data_rows, 1):
        password = cell(row, "password")
        if not password:
            skipped += 1
            continue
        url = cell(row, "url")[:300]
        username = cell(row, "username")[:200]
        base_name = cell(row, "name")[:80]
        if not base_name:
            host = ""
            if url:
                candidate = url if "://" in url else f"https://{url}"
                host = urlparse(candidate).hostname or ""
            base_name = host or f"Login {number}"
        name = base_name
        if name in existing:
            candidate = f"{base_name} ({username})" if username else base_name
            name = candidate[:80]
            suffix = 2
            while name in existing:
                tail = f" ({suffix})"
                name = base_name[: 80 - len(tail)] + tail
                suffix += 1
        records[name] = {
            "password": password,
            "username": username,
            "site": url,
            "updated_at": _now_iso(),
        }
        existing.add(name)
        imported.append(name)
    if imported:
        save_records(records)
    return {"imported": len(imported), "names": imported[:100], "skipped": skipped}


# -- backup / restore ---------------------------------------------------------

_BACKUP_MAGIC = b"ULTRONVAULT1\n"
_BACKUP_ITERATIONS = 200_000


def _backup_key(passphrase: str, salt: bytes) -> bytes:
    raw = hashlib.pbkdf2_hmac(
        "sha256", passphrase.encode("utf-8"), salt, _BACKUP_ITERATIONS
    )
    return base64.urlsafe_b64encode(raw)


def export_backup(passphrase: str) -> bytes:
    """Encrypt every login with a passphrase for a backup file."""
    from cryptography.fernet import Fernet

    passphrase = str(passphrase or "")
    if len(passphrase) < 8:
        raise ValueError("Use a backup passphrase of at least 8 characters.")
    salt = os.urandom(16)
    token = Fernet(_backup_key(passphrase, salt)).encrypt(
        json.dumps(load_records()).encode("utf-8")
    )
    return _BACKUP_MAGIC + salt + token


def _decode_backup(data: bytes, passphrase: str) -> dict[str, dict[str, str]]:
    from cryptography.fernet import Fernet, InvalidToken

    if not isinstance(data, (bytes, bytearray)) or not data.startswith(_BACKUP_MAGIC):
        raise ValueError("That file is not an Ultron vault backup.")
    body = bytes(data[len(_BACKUP_MAGIC) :])
    if len(body) < 17:
        raise ValueError("That backup file is damaged.")
    salt, token = body[:16], body[16:]
    try:
        raw = Fernet(_backup_key(str(passphrase or ""), salt)).decrypt(token)
    except (InvalidToken, ValueError) as exc:
        raise ValueError("Wrong passphrase or damaged backup file.") from exc
    data_obj = json.loads(raw.decode("utf-8"))
    if not isinstance(data_obj, dict):
        raise ValueError("That backup file is damaged.")
    return _normalize(data_obj)


def backup_summary(data: bytes, passphrase: str) -> dict[str, Any]:
    """Decrypt a backup in memory and return its login names, never values."""
    records = _decode_backup(data, passphrase)
    return {"count": len(records), "names": sorted(records)}


def import_backup(data: bytes, passphrase: str) -> int:
    """Merge a backup into the vault. Returns how many logins it read."""
    incoming = _decode_backup(data, passphrase)
    records = load_records()
    records.update(incoming)
    save_records(records)
    return len(incoming)


# -- lock state ---------------------------------------------------------------

def _lock_path() -> Path:
    return get_config_dir() / "vault_lock.json"


def _load_lock_state() -> dict[str, Any]:
    data: dict[str, Any] = {
        "locked": False,
        "last_used": 0.0,
        "auto_lock_minutes": DEFAULT_AUTO_LOCK_MINUTES,
        "reason": "",
    }
    try:
        raw = json.loads(_lock_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return data
    if not isinstance(raw, dict):
        return data
    data["locked"] = raw.get("locked") is True
    try:
        data["last_used"] = float(raw.get("last_used") or 0.0)
    except (TypeError, ValueError):
        data["last_used"] = 0.0
    try:
        minutes = int(raw.get("auto_lock_minutes", DEFAULT_AUTO_LOCK_MINUTES))
    except (TypeError, ValueError):
        minutes = DEFAULT_AUTO_LOCK_MINUTES
    data["auto_lock_minutes"] = max(0, min(minutes, 1440))
    reason = raw.get("reason")
    data["reason"] = reason if isinstance(reason, str) else ""
    return data


def _save_lock_state(data: dict[str, Any]) -> None:
    path = _lock_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    tmp.replace(path)
    try:
        path.chmod(0o600)
    except OSError:
        pass


def _plist_has_screen_lock(value: Any) -> bool | None:
    if isinstance(value, dict):
        if "CGSSessionScreenIsLocked" in value:
            return bool(value.get("CGSSessionScreenIsLocked"))
        for item in value.values():
            found = _plist_has_screen_lock(item)
            if found is not None:
                return found
    elif isinstance(value, list):
        for item in value:
            found = _plist_has_screen_lock(item)
            if found is not None:
                return found
    return None


def _screen_locked() -> bool:
    """Best-effort check whether the OS screen is locked."""
    now = time.monotonic()
    if now - float(_SCREEN_CACHE.get("at") or 0) < 2.0:
        return bool(_SCREEN_CACHE.get("value"))
    locked = False
    try:
        if sys.platform == "darwin":
            import plistlib

            proc = subprocess.run(
                ["/usr/sbin/ioreg", "-n", "Root", "-d1", "-a"],
                capture_output=True,
                timeout=3,
                check=False,
            )
            if proc.stdout:
                parsed = plistlib.loads(proc.stdout)
                locked = bool(_plist_has_screen_lock(parsed))
        elif sys.platform == "win32":
            import ctypes

            user32 = ctypes.windll.user32
            handle = user32.OpenInputDesktop(0, False, 0x0001)
            if handle:
                user32.CloseDesktop(handle)
            else:
                locked = True
    except Exception:
        locked = False
    _SCREEN_CACHE["at"] = now
    _SCREEN_CACHE["value"] = locked
    return locked


def check_auto_lock(now: float | None = None) -> bool:
    """Lock the vault when the screen locks or its idle timer expires."""
    moment = time.time() if now is None else float(now)
    with _LOCK_STATE_LOCK:
        state = _load_lock_state()
        if state["locked"]:
            return True
        reason = ""
        if _screen_locked():
            reason = "screen locked"
        elif state["auto_lock_minutes"] > 0 and state["last_used"] > 0:
            if moment - state["last_used"] >= state["auto_lock_minutes"] * 60:
                reason = "auto-lock timer"
        if reason:
            state["locked"] = True
            state["reason"] = reason
            _save_lock_state(state)
            return True
        return False


def is_locked() -> bool:
    return check_auto_lock()


def lock_state() -> dict[str, Any]:
    locked = check_auto_lock()
    state = _load_lock_state()
    return {
        "locked": locked,
        "auto_lock_minutes": state["auto_lock_minutes"],
        "last_used": state["last_used"],
        "reason": state["reason"] if locked else "",
        "lock_on_screen_lock": True,
    }


def lock_now() -> dict[str, Any]:
    with _LOCK_STATE_LOCK:
        state = _load_lock_state()
        state["locked"] = True
        state["reason"] = "locked by user"
        _save_lock_state(state)
    return lock_state()


def unlock() -> dict[str, Any]:
    with _LOCK_STATE_LOCK:
        state = _load_lock_state()
        state["locked"] = False
        state["reason"] = ""
        state["last_used"] = time.time()
        _save_lock_state(state)
    return lock_state()


def touch() -> None:
    """Record vault use while it is unlocked."""
    with _LOCK_STATE_LOCK:
        state = _load_lock_state()
        if not state["locked"]:
            state["last_used"] = time.time()
            _save_lock_state(state)


def set_auto_lock_minutes(minutes: int) -> dict[str, Any]:
    try:
        value = int(minutes)
    except (TypeError, ValueError) as exc:
        raise ValueError("Auto-lock time must be a whole number of minutes.") from exc
    if value < 0 or value > 1440:
        raise ValueError("Auto-lock time must be between 0 and 1440 minutes.")
    with _LOCK_STATE_LOCK:
        state = _load_lock_state()
        state["auto_lock_minutes"] = value
        if state["last_used"] <= 0 and not state["locked"]:
            state["last_used"] = time.time()
        _save_lock_state(state)
    return lock_state()


def start_lock_monitor() -> None:
    """Start one background thread that locks the vault on screen lock or idle."""
    global _MONITOR_STARTED
    with _MONITOR_LOCK:
        if _MONITOR_STARTED:
            return
        _MONITOR_STARTED = True

    def _loop() -> None:
        while True:
            try:
                check_auto_lock()
            except Exception:
                pass
            time.sleep(5)

    threading.Thread(target=_loop, name="ultron-vault-lock", daemon=True).start()


# -- login check --------------------------------------------------------------

def _probe_site(url: str) -> tuple[bool | None, str]:
    """Open a saved site without reading the body. Returns (reachable, issue)."""
    try:
        import httpx
    except ImportError:
        return None, "Could not check the site (httpx is missing)"
    try:
        with httpx.Client(
            follow_redirects=True,
            timeout=4.0,
            headers={"User-Agent": "UltronLoginCheck/1.0"},
        ) as client:
            with client.stream("GET", url) as response:
                code = response.status_code
        if code < 500:
            return True, ""
        return False, f"Site returned HTTP {code}"
    except Exception:
        return False, "Site did not answer"


def check_logins() -> list[dict[str, Any]]:
    """Check saved logins for missing fields and reachable sites.

    This never logs in. It checks the saved data and opens the site address
    without sending any login details. Password values never leave the vault.
    """
    from concurrent.futures import ThreadPoolExecutor

    from ultron.server.login_recipes import for_site

    prepared: list[dict[str, Any]] = []
    for name, record in sorted(load_records().items()):
        issues: list[str] = []
        if not record["password"]:
            issues.append("No password saved")
        if not record["username"]:
            issues.append("No email or username saved")
        site = record["site"].strip()
        url = ""
        if not site:
            issues.append("No site address saved")
        else:
            candidate = (
                site if re.match(r"^https?://", site, re.I) else f"https://{site}"
            )
            parsed = urlparse(candidate)
            if parsed.scheme not in ("http", "https") or not parsed.hostname:
                issues.append("Site address is not valid")
            else:
                url = candidate
        prepared.append(
            {
                "name": name,
                "record": record,
                "site": site,
                "issues": issues,
                "url": url,
            }
        )

    urls = list(dict.fromkeys(item["url"] for item in prepared if item["url"]))
    probes: dict[str, tuple[bool | None, str]] = {}
    if urls:
        # Site checks run in parallel so many saved logins do not take minutes.
        with ThreadPoolExecutor(max_workers=min(4, len(urls))) as pool:
            probes = dict(zip(urls, pool.map(_probe_site, urls)))

    results: list[dict[str, Any]] = []
    for item in prepared:
        name = item["name"]
        record = item["record"]
        issues = list(item["issues"])
        reachable: bool | None = None
        if item["url"]:
            reachable, issue = probes.get(item["url"], (False, "Site did not answer"))
            if issue:
                issues.append(issue)
        recipe = for_site(name, item["site"])
        results.append(
            {
                "name": name,
                "username": record["username"],
                "site": item["site"],
                "status": "ok" if not issues else "needs_attention",
                "issues": "; ".join(issues),
                "reachable": reachable,
                "recipe": recipe["label"] if recipe else "",
                "steps": list(recipe["steps"]) if recipe else [],
            }
        )
    return results

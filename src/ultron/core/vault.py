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

import json
from pathlib import Path
from typing import Any

from ultron.core.paths import get_config_dir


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
            }
        else:
            record = {"password": str(value or ""), "username": "", "site": ""}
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
    record = records.get(name, {"password": "", "username": "", "site": ""})
    record["password"] = value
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
    }
    save_records(records)


def vault_get(name: str) -> str | None:
    """Return the password for a saved login."""
    record = load_records().get(name)
    return None if record is None else record["password"]


def vault_entry(name: str) -> dict[str, str] | None:
    """Return one login record with name, username, password and site."""
    record = load_records().get(name)
    if record is None:
        return None
    return {"name": name, **record}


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

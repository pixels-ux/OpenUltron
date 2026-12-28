"""Encrypted credential vault shared by ``ultron vault`` and Full access mode.

The vault is a Fernet-encrypted JSON map of name -> value at
``~/.openjarvis/vault.enc``. The key lives next to it in ``.vault_key`` with
owner-only permissions. Both files stay on this PC.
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


def load_vault() -> dict[str, str]:
    """Read and decrypt the vault. Returns {} when it is missing or unreadable."""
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
    return {str(k): str(v) for k, v in data.items()}


def save_vault(data: dict[str, str]) -> None:
    """Encrypt and save the vault contents."""
    data_file, _key_file = vault_paths()
    data_file.parent.mkdir(parents=True, exist_ok=True)
    tmp = data_file.with_name(f".{data_file.name}.tmp")
    tmp.write_bytes(_fernet().encrypt(json.dumps(data).encode()))
    tmp.replace(data_file)
    try:
        data_file.chmod(0o600)
    except OSError:
        pass


def vault_set(name: str, value: str) -> None:
    data = load_vault()
    data[name] = value
    save_vault(data)


def vault_get(name: str) -> str | None:
    return load_vault().get(name)


def vault_names() -> list[str]:
    return sorted(load_vault())


def vault_delete(name: str) -> bool:
    data = load_vault()
    if name not in data:
        return False
    del data[name]
    save_vault(data)
    return True

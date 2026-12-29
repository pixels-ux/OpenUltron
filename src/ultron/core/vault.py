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
import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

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


def import_backup(data: bytes, passphrase: str) -> int:
    """Merge a backup into the vault. Returns how many logins it read."""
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
    incoming = _normalize(data_obj)
    records = load_records()
    records.update(incoming)
    save_records(records)
    return len(incoming)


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

"""Per-site field labels for saved logins (no secrets).

When a site uses unusual labels for its email box, password box or Next
button, the user can record them once in Settings. browser_login uses these
labels for that site after that.
"""

from __future__ import annotations

import json
import re
import threading
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from ultron.core.paths import get_config_dir

_LOCK = threading.RLock()


def _path() -> Path:
    return get_config_dir() / "login_fields.json"


def site_key(site: str = "", name: str = "") -> str:
    """A stable key for a site: its host (with port if any), or login name."""
    raw = str(site or "").strip()
    if raw:
        candidate = raw if "://" in raw else f"https://{raw}"
        parsed = urlparse(candidate)
        host = (parsed.hostname or "").lower()
        if host:
            port = f":{parsed.port}" if parsed.port else ""
            return f"{host}{port}"
    return str(name or "").strip().lower()


def _clean_labels(labels: dict[str, Any] | None) -> dict[str, str]:
    out: dict[str, str] = {}
    for key in ("username_field", "password_field", "next_button"):
        value = " ".join(str((labels or {}).get(key) or "").split())[:100]
        if value:
            out[key] = value
    return out


def load_all() -> dict[str, dict[str, str]]:
    try:
        raw = json.loads(_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}
    return {
        str(key): _clean_labels(value)
        for key, value in raw.items()
        if isinstance(value, dict)
    }


def get(site: str = "", name: str = "", page_url: str = "") -> dict[str, str]:
    """Return saved field labels for a page, saved site or login name."""
    data = load_all()
    keys: list[str] = []
    for candidate in (
        site_key(page_url),
        site_key(site),
        site_key("", name),
        site_key("", name) if not site_key(site) else "",
    ):
        if candidate and candidate not in keys:
            keys.append(candidate)
    for key in keys:
        labels = data.get(key)
        if labels:
            return labels
    return {}


def set_for(
    site: str = "",
    name: str = "",
    username_field: str = "",
    password_field: str = "",
    next_button: str = "",
) -> dict[str, str]:
    """Save field labels for a site. Empty labels clear the stored key."""
    key = site_key(site, name)
    if not key:
        return {}
    labels = _clean_labels(
        {
            "username_field": username_field,
            "password_field": password_field,
            "next_button": next_button,
        }
    )
    data = load_all()
    if labels:
        data[key] = labels
    else:
        data.pop(key, None)
    with _LOCK:
        path = _path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f".{path.name}.tmp")
        tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
        tmp.replace(path)
    return labels


def label_regex(label: str) -> re.Pattern[str]:
    """A case-insensitive regex for one custom button label."""
    escaped = re.escape(label.strip())
    return re.compile(rf"^\s*{escaped}(\s*[→>›»])?\s*$", re.I)

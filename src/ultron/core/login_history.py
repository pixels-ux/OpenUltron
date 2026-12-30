"""A small local log of login actions. It never stores password values."""

from __future__ import annotations

import json
import threading
from datetime import datetime, timedelta
from typing import Any

from ultron.core.paths import get_config_dir

HISTORY = get_config_dir() / "login_history.json"
_LOCK = threading.RLock()
_LIMIT = 50
_MAX_AGE_DAYS = 30


def _path():
    return HISTORY


def _read_items() -> list[dict[str, Any]]:
    try:
        raw = json.loads(_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(raw, list):
        return []
    return [i for i in raw if isinstance(i, dict)]


def _write_items(items: list[dict[str, Any]]) -> None:
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(
        json.dumps(items[-_LIMIT:], ensure_ascii=False, indent=1),
        encoding="utf-8",
    )
    tmp.replace(path)


def _fresh(
    items: list[dict[str, Any]], now: datetime | None = None
) -> list[dict[str, Any]]:
    """Drop entries older than 30 days and entries with a broken timestamp."""
    moment = now or datetime.now()
    cutoff = moment - timedelta(days=_MAX_AGE_DAYS)
    fresh: list[dict[str, Any]] = []
    for item in items:
        raw = item.get("at")
        if not isinstance(raw, str) or not raw:
            continue
        try:
            at = datetime.fromisoformat(raw)
        except ValueError:
            continue
        if at.tzinfo is not None:
            at = at.replace(tzinfo=None)
        if at >= cutoff:
            fresh.append(item)
    return fresh


def record(name: str, site: str, result: str, detail: str = "") -> None:
    """Add one login event to the local history."""
    site_text = str(site or "").strip()
    # Never keep query strings or fragments; they can hold sign-in tokens.
    site_text = site_text.split("#", 1)[0].split("?", 1)[0]
    entry = {
        "at": datetime.now().isoformat(timespec="seconds"),
        "name": str(name or "").strip()[:80],
        "site": site_text[:300],
        "result": str(result or "").strip()[:120],
        "detail": str(detail or "").strip()[:200],
    }
    with _LOCK:
        items = _fresh(_read_items())
        items.append(entry)
        _write_items(items)


def recent(limit: int = 20) -> list[dict[str, Any]]:
    """Newest login events first, with entries older than 30 days removed."""
    with _LOCK:
        items = _read_items()
        fresh = _fresh(items)
        if len(fresh) != len(items):
            try:
                _write_items(fresh)
            except OSError:
                pass
        items = fresh
    count = max(1, min(int(limit or 20), _LIMIT))
    return list(reversed(items))[:count]


def clear() -> None:
    """Delete all saved login activity."""
    with _LOCK:
        _write_items([])

"""A small local log of login actions. It never stores password values."""

from __future__ import annotations

import json
import threading
from datetime import datetime
from typing import Any

from ultron.core.paths import get_config_dir

HISTORY = get_config_dir() / "login_history.json"
_LOCK = threading.RLock()
_LIMIT = 50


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
        try:
            raw = json.loads(HISTORY.read_text(encoding="utf-8"))
            items = raw if isinstance(raw, list) else []
        except (OSError, ValueError):
            items = []
        items.append(entry)
        HISTORY.parent.mkdir(parents=True, exist_ok=True)
        tmp = HISTORY.with_name(f".{HISTORY.name}.tmp")
        tmp.write_text(
            json.dumps(items[-_LIMIT:], ensure_ascii=False, indent=1),
            encoding="utf-8",
        )
        tmp.replace(HISTORY)


def recent(limit: int = 20) -> list[dict[str, Any]]:
    """Newest login events first."""
    try:
        raw = json.loads(HISTORY.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(raw, list):
        return []
    items = [i for i in raw if isinstance(i, dict)]
    count = max(1, min(int(limit or 20), _LIMIT))
    return list(reversed(items))[:count]

"""Store several cloud API keys per provider in ``cloud-keys.env``.

Each provider has one base name (for example ``OPENAI_API_KEY``). Extra keys
use numbered names: ``OPENAI_API_KEY_2``, ``OPENAI_API_KEY_3``, and so on.
Only masked values leave this module. The values are never logged.
"""

from __future__ import annotations

import os
import re
import threading
from typing import Any

from ultron.core.paths import get_config_dir

PROVIDERS = {
    "OPENAI_API_KEY": "OpenAI",
    "ANTHROPIC_API_KEY": "Anthropic",
    "GEMINI_API_KEY": "Google Gemini",
    "OPENROUTER_API_KEY": "OpenRouter",
    "ATLASCLOUD_API_KEY": "Atlas Cloud",
    "MINIMAX_API_KEY": "MiniMax",
    "DEEPSEEK_API_KEY": "DeepSeek",
}

KEYS_FILE = get_config_dir() / "cloud-keys.env"
_LOCK = threading.Lock()
_SUFFIX = re.compile(r"_(\d+)$")


def _unquote(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and (
        (value.startswith('"') and value.endswith('"'))
        or (value.startswith("'") and value.endswith("'"))
    ):
        return value[1:-1]
    return value


def _read_entries() -> list[tuple[str, str]]:
    try:
        text = KEYS_FILE.read_text(encoding="utf-8")
    except OSError:
        return []
    out: list[tuple[str, str]] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        out.append((name.strip(), _unquote(value)))
    return out


def _read_lines() -> list[str]:
    try:
        return KEYS_FILE.read_text(encoding="utf-8").splitlines(keepends=True)
    except OSError:
        return []


def _provider_keys() -> dict[str, list[str]]:
    entries = _read_entries()
    result: dict[str, list[str]] = {name: [] for name in PROVIDERS}
    for provider in PROVIDERS:
        slots: dict[int, str] = {}
        for name, value in entries:
            if name == provider:
                slots[1] = value
            elif name.startswith(provider + "_"):
                match = _SUFFIX.fullmatch(name[len(provider) :])
                if match:
                    slots[int(match.group(1))] = value
        result[provider] = [slots[i] for i in sorted(slots) if slots[i]]
    return result


def _write_provider(provider: str, keys: list[str]) -> None:
    lines = _read_lines()
    kept = []
    for raw in lines:
        line = raw.strip()
        if line and not line.startswith("#") and "=" in line:
            name = line.split("=", 1)[0].strip()
            suffix = name[len(provider) :] if name.startswith(provider + "_") else ""
            if name == provider or (suffix and _SUFFIX.fullmatch(suffix)):
                continue
        kept.append(raw if raw.endswith("\n") else raw + "\n")
    for index, value in enumerate(keys, start=1):
        name = provider if index == 1 else f"{provider}_{index}"
        kept.append(f"{name}={value}\n")
    KEYS_FILE.parent.mkdir(parents=True, exist_ok=True)
    KEYS_FILE.write_text("".join(kept), encoding="utf-8")

    # Keep the in-process environment in step for code that reads env directly.
    os.environ.pop(provider, None)
    suffix = 2
    while f"{provider}_{suffix}" in os.environ:
        os.environ.pop(f"{provider}_{suffix}", None)
        suffix += 1
    if keys:
        os.environ[provider] = keys[0]
        for index, value in enumerate(keys[1:], start=2):
            os.environ[f"{provider}_{index}"] = value


def state() -> dict[str, Any]:
    """Return provider labels and masked keys. Secret values are never returned."""
    keys = _provider_keys()
    return {
        "providers": [
            {
                "id": provider,
                "label": label,
                "count": len(keys[provider]),
                "keys": [
                    {"index": index, "last4": value[-4:] if len(value) >= 4 else ""}
                    for index, value in enumerate(keys[provider])
                ],
            }
            for provider, label in PROVIDERS.items()
        ]
    }


def add(provider: str, value: str) -> dict[str, Any]:
    """Append one key to a provider. Duplicate keys are ignored."""
    if provider not in PROVIDERS:
        raise ValueError("unknown API key provider")
    key = str(value or "").strip()
    if not key:
        raise ValueError("API key is empty")
    if "\n" in key or "\r" in key:
        raise ValueError("API key must be one line")
    with _LOCK:
        keys = _provider_keys().get(provider, [])
        if key not in keys:
            keys.append(key)
            _write_provider(provider, keys)
    return state()


def remove(provider: str, index: int) -> dict[str, Any]:
    """Remove the key at a zero-based index for a provider."""
    if provider not in PROVIDERS:
        raise ValueError("unknown API key provider")
    with _LOCK:
        keys = _provider_keys().get(provider, [])
        if index < 0 or index >= len(keys):
            raise ValueError("API key not found")
        keys.pop(index)
        _write_provider(provider, keys)
    return state()


def candidates(provider: str) -> list[str]:
    """Return every saved key for one provider, in the order they were added."""
    return list(_provider_keys().get(provider, []))


__all__ = [
    "KEYS_FILE",
    "PROVIDERS",
    "add",
    "candidates",
    "remove",
    "state",
]

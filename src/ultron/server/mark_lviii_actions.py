"""Tool bridge for all non-UI actions ported from Mark-LVIII.

Existing Ultron tools keep their names and behavior. This module adds the
Mark-LVIII tools that Ultron did not already have, plus small support tools
(background monitor, hardware monitor, cameras, audio devices, undo).
"""
from __future__ import annotations

import inspect
import json
from pathlib import Path
from typing import Any

from ultron.mark_lviii.core import outcome
from ultron.mark_lviii.core.action_loader import discover_actions

# These names already exist in Ultron or in mark_tools. Keep Ultron's version.
_SKIP = {"open_app", "web_search", "window_control", "routines"}
_ACTIONS_DIR = Path(__file__).resolve().parent.parent / "mark_lviii" / "actions"

_TYPES = {
    "OBJECT": "object", "STRING": "string", "INTEGER": "integer",
    "NUMBER": "number", "BOOLEAN": "boolean", "ARRAY": "array",
    "object": "object", "string": "string", "integer": "integer",
    "number": "number", "boolean": "boolean", "array": "array",
}


def _schema(value: Any) -> Any:
    """Mark-LVIII uses uppercase JSON schema types; providers expect lowercase."""
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            if k == "type" and isinstance(v, str):
                out[k] = _TYPES.get(v, v.lower())
            elif k == "type" and isinstance(v, dict) and isinstance(v.get("type"), str):
                # Upstream typo: a nested type object in one property.
                out["type"] = _TYPES.get(v["type"], v["type"].lower())
                for extra, val in v.items():
                    if extra != "type":
                        out.setdefault(extra, _schema(val))
            else:
                out[k] = _schema(v)
        return out
    if isinstance(value, list):
        return [_schema(v) for v in value]
    return value


class _PlayerBridge:
    """Small adapter so ported actions can talk to Ultron's event queue."""

    def write_log(self, text: str) -> None:
        # Activity logs stay quiet here; tool results already go to the chat.
        return None

    def show_content(self, title: str, body: str) -> None:
        self._event("panel", f"{title}: {body}")

    def request_say(self, text: str) -> None:
        self._event("assistant", str(text))

    def set_state(self, *_args: Any, **_kwargs: Any) -> None:
        return None

    def _event(self, kind: str, text: str) -> None:
        try:
            from ultron.server import assistant_tools

            assistant_tools.push_event(kind, str(text)[:4000])
        except Exception:
            pass


_CTX = {"player": _PlayerBridge(), "speak": None, "response": None,
        "session_memory": None}


def _call_handler(fn, parameters: dict[str, Any]) -> Any:
    sig = inspect.signature(fn)
    has_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD
                     for p in sig.parameters.values())
    kwargs = {}
    for key in ("player", "speak", "response", "session_memory"):
        if has_var_kw or key in sig.parameters:
            kwargs[key] = _CTX.get(key)
    return fn(parameters=parameters, **kwargs)


def _tool(name: str, description: str, parameters: dict[str, Any], handler) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": parameters,
        },
        "_handler": handler,
    }


TOOLS: list[dict[str, Any]] = []
_HANDLERS: dict[str, Any] = {}
_NAMES: set[str] = set()


def _add(tool: dict[str, Any]) -> None:
    name = tool["function"]["name"]
    if name in _NAMES:
        return
    _HANDLERS[name] = tool.pop("_handler")
    _NAMES.add(name)
    TOOLS.append(tool)


def _discover() -> None:
    registry = discover_actions(_ACTIONS_DIR, logger=lambda _msg: None)
    for name in sorted(registry.names()):
        if name in _SKIP:
            continue
        rec = registry._actions.get(name)
        if rec is None or not rec.valid or rec.handler is None:
            continue
        _add(_tool(
            name,
            rec.description,
            _schema(rec.parameters),
            rec.handler,
        ))


def _extra_tools() -> None:
    def background_monitor(parameters: dict[str, Any]) -> str:
        from ultron.mark_lviii.actions import background_monitor as bm

        action = str((parameters or {}).get("action") or "list").lower()
        topic = str((parameters or {}).get("topic") or "")
        if action == "add":
            return bm.add_monitor(topic)
        if action == "remove":
            return bm.remove_monitor(topic)
        if action == "check":
            alerts = bm.check_all()
            return "\n".join(alerts) if alerts else "No new headlines."
        if action == "list":
            topics = bm.list_monitors()
            return "\n".join(topics) if topics else "No monitored topics."
        return outcome.failed("background_monitor", f"unknown action '{action}'")

    def system_monitor(parameters: dict[str, Any]) -> str:
        from ultron.mark_lviii.actions.system_monitor import get_system_status

        return json.dumps(get_system_status())

    def list_cameras(parameters: dict[str, Any]) -> str:
        from ultron.mark_lviii.core import cameras

        return json.dumps(cameras.list_cameras())

    def audio_devices(parameters: dict[str, Any]) -> str:
        from ultron.mark_lviii.core import audio_devices as ad

        action = str((parameters or {}).get("action") or "list").lower()
        kind = str((parameters or {}).get("kind") or "input").lower()
        if action == "measure":
            return json.dumps(ad.measure_input(str((parameters or {}).get("name") or "")))
        if action == "test_tone":
            return json.dumps(ad.play_tone(str((parameters or {}).get("name") or "")))
        if kind not in ("input", "output"):
            kind = "input"
        return json.dumps(ad.list_devices(kind, refresh=bool((parameters or {}).get("refresh"))))

    def capture_camera(parameters: dict[str, Any]) -> str:
        import time
        from ultron.core.paths import get_config_dir
        from ultron.mark_lviii.actions import screen_processor

        data, mime = screen_processor._capture_camera()
        ext = ".jpg" if "jpeg" in mime else ".png"
        folder = get_config_dir() / "mark_data" / "captures"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"camera_{int(time.time())}{ext}"
        path.write_bytes(data)
        return outcome.done("capture_camera", path=str(path), mime=mime, bytes=len(data))

    def undo_last(parameters: dict[str, Any]) -> str:
        from ultron.mark_lviii.core import undo

        return undo.undo_last()

    _add(_tool(
        "background_monitor",
        "Watch topics in the news. add = start watching a topic; remove = stop watching; "
        "list = show watched topics; check = check for new headlines now.",
        {"type": "object", "properties": {
            "action": {"type": "string", "enum": ["add", "remove", "list", "check"]},
            "topic": {"type": "string"},
        }},
        background_monitor,
    ))
    _add(_tool(
        "system_monitor",
        "Hardware monitor: CPU, RAM, CPU temperature, GPU load, uptime and process count.",
        {"type": "object", "properties": {}},
        system_monitor,
    ))
    _add(_tool(
        "list_cameras",
        "List cameras attached to this computer with their index and name.",
        {"type": "object", "properties": {}},
        list_cameras,
    ))
    _add(_tool(
        "audio_devices",
        "List or test microphone/speaker devices. action: list (default), measure (microphone "
        "level test), test_tone (speaker test). kind: input or output.",
        {"type": "object", "properties": {
            "action": {"type": "string", "enum": ["list", "measure", "test_tone"]},
            "kind": {"type": "string", "enum": ["input", "output"]},
            "name": {"type": "string"},
            "refresh": {"type": "boolean"},
        }},
        audio_devices,
    ))
    _add(_tool(
        "capture_camera",
        "Take one photo with the computer's camera and save it as an image file.",
        {"type": "object", "properties": {}},
        capture_camera,
    ))
    _add(_tool(
        "undo_last",
        "Undo the last reversible action done by the ported computer/file tools.",
        {"type": "object", "properties": {}},
        undo_last,
    ))


_discover()
_extra_tools()
NAMES = set(_NAMES)


def run(name: str, args: dict[str, Any], said: str = "") -> Any:
    fn = _HANDLERS.get(name)
    if fn is None:
        return outcome.failed(name, "this Mark-LVIII tool is not available")
    try:
        result = _call_handler(fn, args or {})
        if result is None:
            return "Done."
        return result if isinstance(result, str) else json.dumps(result, ensure_ascii=False, default=str)
    except Exception as e:
        return outcome.failed(name, f"{type(e).__name__}: {e}")

"""Tests for the Mark-LVIII non-UI action bridge."""
from __future__ import annotations

import json
from pathlib import Path

from ultron.mark_lviii.core.action_loader import discover_actions
from ultron.server import mark_lviii_actions as bridge


def _types(value):
    found = []
    if isinstance(value, dict):
        for k, v in value.items():
            if k == "type":
                found.append(v)
            found.extend(_types(v))
    elif isinstance(value, list):
        for item in value:
            found.extend(_types(item))
    return found


def test_mark_lviii_actions_discover():
    reg = discover_actions(Path("src/ultron/mark_lviii/actions"), logger=lambda _m: None)
    assert {"background_tasks", "file_controller", "weather_report",
            "youtube_video", "reminder", "send_message"} <= reg.names()
    assert all(rec.valid for rec in reg._all_records if rec.name in reg.names())


def test_bridge_registers_missing_tools_not_ultron_collisions():
    expected = {
        "background_tasks", "code_helper", "computer_control",
        "computer_settings", "desktop_control", "dev_agent", "file_controller",
        "file_processor", "flight_finder", "game_updater", "reminder",
        "send_message", "video_player", "weather_report", "youtube_video",
        "background_monitor", "system_monitor", "list_cameras",
        "audio_devices", "undo_last",
    }
    # browser_control only loads when Playwright is installed.
    import importlib.util

    if importlib.util.find_spec("playwright") is not None:
        expected.add("browser_control")
    assert expected <= bridge.NAMES
    # Existing Ultron tools keep their own implementations.
    assert not ({"open_app", "web_search", "window_control", "routines"} & bridge.NAMES)


def test_bridge_schemas_use_lowercase_json_types():
    for tool in bridge.TOOLS:
        schema = tool["function"]["parameters"]
        assert set(_types(schema)) <= {"object", "string", "integer", "number",
                                       "boolean", "array", "null"}, tool["function"]["name"]


def test_bridge_safe_tools():
    status = json.loads(bridge.run("system_monitor", {}))
    assert "cpu_percent" in status and "ram_percent" in status
    assert isinstance(bridge.run("undo_last", {}), str)
    assert "No monitored topics" in bridge.run("background_monitor", {"action": "list"})


def test_gemini_side_call_uses_ultron_chat(monkeypatch):
    from ultron.mark_lviii.core import gemini
    from ultron.server import ultron_brain

    monkeypatch.setattr(
        ultron_brain, "_chat",
        lambda messages, tools=False: {"content": "fallback answer"},
    )
    reply = gemini._ultron_call("hello")
    assert reply is not None and reply.text == "fallback answer"


def test_image_call_uses_ollama_vision(monkeypatch):
    from ultron.mark_lviii.core import gemini

    seen = {}

    def fake_vision(system, user, images):
        seen["images"] = images
        seen["user"] = user
        return "Red"

    monkeypatch.setattr(gemini, "_ollama_vision_call", fake_vision)
    reply = gemini._ultron_call([
        {"inline_data": {"mime_type": "image/png", "data": "YWJj"}},
        "What color?",
    ])
    assert reply is not None and reply.text == "Red"
    assert seen["images"] == ["YWJj"] and seen["user"] == "What color?"


def test_image_call_returns_none_when_vision_fails(monkeypatch):
    from ultron.mark_lviii.core import gemini

    def fail_vision(system, user, images):
        raise RuntimeError("no vision")

    monkeypatch.setattr(gemini, "_ollama_vision_call", fail_vision)
    assert gemini._ultron_call([
        {"inline_data": {"mime_type": "image/png", "data": "YWJj"}},
        "What color?",
    ]) is None


def test_audio_call_returns_none_without_local_model(monkeypatch):
    from ultron.mark_lviii.core import gemini
    from ultron.server import ultron_brain

    monkeypatch.setattr(
        ultron_brain, "_chat",
        lambda messages, tools=False: (_ for _ in ()).throw(AssertionError("must not ask text model")),
    )
    assert gemini._ultron_call([
        {"mime_type": "audio/wav", "data": b"RIFF"},
        "Transcribe this audio",
    ]) is None


def test_task_turn_uses_ollama_tools_when_cloud_fails(monkeypatch):
    import httpx
    from ultron.mark_lviii.core.tasks import brain

    calls = []

    class _Resp:
        def __init__(self, data):
            self._data = data

        def raise_for_status(self):
            return None

        def json(self):
            return self._data

    def fake_post(url, json=None, timeout=None):
        calls.append((url, json))
        if ":20128" in str(url) or "omni" in str(url).lower():
            raise RuntimeError("cloud down")
        return _Resp({"choices": [{"message": {
            "content": "",
            "tool_calls": [{"id": "c1", "type": "function", "function": {
                "name": "ping", "arguments": '{"value":"hello"}'}}],
        }}]})

    monkeypatch.setattr(httpx, "post", fake_post)
    decls = [{"name": "ping", "description": "ping",
              "parameters": {"type": "OBJECT", "properties": {"value": {"type": "STRING"}}}}]
    out = brain._ultron_ask("sys", [{"role": "user", "text": "call ping"}], decls)
    assert out["calls"][0]["name"] == "ping"
    local = [c for u, c in calls if not str(u).endswith("20128/v1/chat/completions")]
    assert local and local[-1]["tools"][0]["function"]["name"] == "ping"
    assert local[-1]["model"]


def test_ultron_tool_list_has_no_duplicate_names_and_includes_port():
    from ultron.server import ultron_brain

    names = [t["function"]["name"] for t in ultron_brain._tools()]
    assert len(names) == len(set(names))
    assert {"background_tasks", "desktop_control", "file_controller",
            "flight_finder", "reminder", "weather_report"} <= set(names)

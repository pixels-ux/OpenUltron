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
        "background_tasks", "browser_control", "code_helper", "computer_control",
        "computer_settings", "desktop_control", "dev_agent", "file_controller",
        "file_processor", "flight_finder", "game_updater", "reminder",
        "send_message", "video_player", "weather_report", "youtube_video",
        "background_monitor", "system_monitor", "list_cameras",
        "audio_devices", "undo_last",
    }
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


def test_ultron_tool_list_has_no_duplicate_names_and_includes_port():
    from ultron.server import ultron_brain

    names = [t["function"]["name"] for t in ultron_brain._tools()]
    assert len(names) == len(set(names))
    assert {"background_tasks", "desktop_control", "file_controller",
            "flight_finder", "reminder", "weather_report"} <= set(names)

"""Focused tests for features ported from Mark-LVIII."""

from __future__ import annotations

import time
from pathlib import Path

from ultron.mark_features import appidentity, installed_apps, outcome, weather_met
from ultron.mark_features import window_control as wc
from ultron.server import mark_tools


def test_outcome_formats_status_and_facts():
    assert outcome.done("open_app", app="Notepad", verified=True) == (
        "status=done action=open_app app=Notepad verified=true"
    )
    text = outcome.failed("window_control", "no window")
    assert text.startswith("status=failed action=window_control reason=")


def test_installed_apps_matching_scores_exact_and_typo():
    app = installed_apps.App(name="Calculator", launch="calc", kind="appid",
                             ids=["windowscalculator"])
    assert installed_apps.score("calculator", app) == 100
    assert installed_apps.score("CalculatorApp.exe", app) >= 60
    assert installed_apps.score("zzzz", app) == 0


def test_installed_apps_find_uses_catalog(monkeypatch):
    apps = [
        installed_apps.App(name="Spotify", launch="spotify", kind="bundle", ids=["spotify"]),
        installed_apps.App(name="Calculator", launch="calc", kind="appid",
                           ids=["windowscalculator"]),
    ]
    monkeypatch.setattr(installed_apps, "catalog", lambda refresh=False: apps)
    assert installed_apps.find("spotify").name == "Spotify"
    assert installed_apps.find("notepad") is None


def test_appidentity_fold_is_unicode_friendly():
    assert appidentity.fold("Gönder") == appidentity.fold("Gonder")


def test_window_control_rejects_unknown_action():
    text = wc.window_control({"action": "nope"})
    assert text.startswith("status=failed action=window_control")


def test_window_control_list_reports_platform_limit(monkeypatch):
    monkeypatch.setattr(wc, "_OS", "Darwin")
    text = wc.window_control({"action": "list"})
    assert text.startswith("status=failed action=window_control")


def test_weather_met_symbol_mapping():
    assert weather_met._symbol_sky("heavyrain") == "rain"
    assert weather_met._symbol_sky("clearsky_day") == "clear sky"
    assert weather_met._symbol_sky("snow") == "snow"


def test_mark_tools_registry_and_routines(tmp_path, monkeypatch):
    assert {"window_control", "routines", "list_installed_apps", "close_app_by_name"} <= mark_tools.NAMES
    monkeypatch.setattr(mark_tools, "get_config_dir", lambda: tmp_path)
    monkeypatch.setattr(mark_tools, "_ENGINE", None)
    added = mark_tools.run("routines", {
        "action": "add", "kind": "say", "text": "Drink water", "name": "Water",
        "every_minutes": 60, "between": "09:00-21:00",
    }, "remind me")
    assert "status=done" in added
    listed = mark_tools.run("routines", {"action": "list"}, "list routines")
    assert "Water" in listed
    quiet = mark_tools.run("routines", {"action": "quiet_hours", "between": "23:00-07:00"}, "")
    assert "quiet_hours=23:00-07:00" in quiet
    assert (tmp_path / "routines.json").exists()
    eng = mark_tools._ENGINE
    if eng is not None:
        eng.shutdown()
        mark_tools._ENGINE = None


def test_close_app_by_name_requires_user_request(monkeypatch):
    monkeypatch.setattr(time, "monotonic", time.monotonic)
    text = mark_tools.run("close_app_by_name", {"name": "Calculator"}, "open calculator")
    assert text.startswith("Only close an app")

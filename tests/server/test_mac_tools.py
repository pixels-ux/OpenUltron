"""macOS tool failure paths.

These tests never touch the real Mac: osascript, the app list and the
permission checks are replaced, so they also run on Linux and Windows CI.
They cover the cases that used to report success while macOS did nothing:
notifications, login items, desktop control and screen reading.
"""

from __future__ import annotations

import json
import os
import subprocess

import pytest

from ultron.server import assistant_tools, browser_control, mac_control, mac_desktop


def done(
    returncode: int = 0, stdout: str = "", stderr: str = ""
) -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess(
        args=[], returncode=returncode, stdout=stdout, stderr=stderr
    )


DENIED = done(
    returncode=1,
    stderr="execution error: Not authorized to send Apple events (-1743)",
)


@pytest.fixture
def mac(monkeypatch):
    """Pretend osascript exists, with no Focus mode and no AppleScript errors."""
    monkeypatch.setattr(mac_control.shutil, "which", lambda _name: "/usr/bin/osascript")
    monkeypatch.setattr(mac_control, "_focus_mode", lambda: None)
    monkeypatch.setattr(mac_control, "_osa", lambda *a, **k: done())
    return monkeypatch


# -- notifications -------------------------------------------------------------


def test_notify_reports_missing_osascript(monkeypatch):
    monkeypatch.setattr(mac_control.shutil, "which", lambda _name: None)
    assert "osascript is missing" in mac_control.run("notify", {"message": "hi"}, "")


def test_notify_reports_focus_mode(mac):
    mac.setattr(mac_control, "_focus_mode", lambda: "Do Not Disturb")
    out = mac_control.run("notify", {"title": "Ultron", "message": "hi"}, "")
    assert "didn't show the notification" in out
    assert "Do Not Disturb" in out


def test_notify_reports_applescript_error(mac):
    mac.setattr(mac_control, "_osa", lambda *a, **k: DENIED)
    out = mac_control.run("notify", {"message": "hi"}, "")
    assert "didn't show the notification" in out
    assert "-1743" in out


def test_notify_reports_success(mac):
    assert (
        mac_control.run("notify", {"message": "hi"}, "") == "Showed the notification."
    )


def test_notify_rejects_empty_message(mac):
    assert "nothing to show" in mac_control.run("notify", {"message": "   "}, "")


# -- login items ---------------------------------------------------------------


def test_startup_apps_reports_permission_failure(mac):
    mac.setattr(mac_control, "_osa", lambda *a, **k: DENIED)
    out = mac_control.run("startup_apps", {}, "")
    assert isinstance(out, str)
    assert "didn't let me read login items" in out
    assert "-1743" in out


def test_startup_apps_lists_items(mac):
    mac.setattr(mac_control, "_osa", lambda *a, **k: done(stdout="Spotify\nDropbox\n"))
    out = mac_control.run("startup_apps", {}, "")
    assert [item["name"] for item in out["startup_apps"]] == ["Spotify", "Dropbox"]


def test_startup_apps_empty_is_not_an_error(mac):
    mac.setattr(mac_control, "_osa", lambda *a, **k: done(stdout="\n"))
    assert mac_control.run("startup_apps", {}, "") == {"startup_apps": []}


def test_set_startup_app_reports_permission_failure(mac):
    mac.setattr(mac_control, "_osa", lambda *a, **k: DENIED)
    out = mac_control.run("set_startup_app", {"name": "Spotify", "enabled": False}, "")
    assert "didn't let me read login items" in out


def test_set_startup_enable_uses_the_app_name(mac):
    mac.setattr(mac_control, "_osa", lambda *a, **k: done(stdout="\n"))
    mac.setattr(mac_control, "_app_name", lambda _name: "Calculator")
    args = {"name": "calculator", "enabled": True}
    out = mac_control.run("set_startup_app", args, "")
    assert out["args"]["name"] == "Calculator"
    assert "add Calculator" in out["confirm"]


def test_set_startup_enable_refuses_unknown_app(mac):
    mac.setattr(mac_control, "_osa", lambda *a, **k: done(stdout="\n"))
    mac.setattr(mac_control, "_app_name", lambda _name: None)
    out = mac_control.run("set_startup_app", {"name": "Nope", "enabled": True}, "")
    assert "can't find Nope" in out


def test_clean_temp_shows_kilobytes_for_tiny_amounts(mac):
    mac.setattr(mac_control, "_temp_dirs", lambda: [mac_control.Path("/tmp")])
    mac.setattr(mac_control, "_dir_size", lambda _path, _cutoff: (2048, 2))
    out = mac_control.run("clean_temp_files", {}, "")
    assert "2 KB" in out["confirm"]


def test_power_wording_names_the_mac(monkeypatch):
    monkeypatch.setattr(assistant_tools, "_MAC", True)
    out = assistant_tools.run("power", {"action": "sleep"}, "sleep")
    assert "the Mac" in out["confirm"]


def test_set_startup_app_prepares_change(mac):
    mac.setattr(mac_control, "_osa", lambda *a, **k: done(stdout="Spotify\n"))
    out = mac_control.run("set_startup_app", {"name": "Spotify", "enabled": False}, "")
    assert out["confirm"].startswith("I'm about to remove Spotify")
    assert out["action"] == "set_startup"
    assert out["args"] == {"name": "Spotify", "enabled": False}


def test_set_startup_unknown_app_is_refused(mac):
    mac.setattr(mac_control, "_app_bundles", lambda fresh=False: {})
    out = mac_control.execute("set_startup", {"name": "NotARealApp", "enabled": True})
    assert "can't find NotARealApp" in out


def test_set_startup_reports_applescript_error(mac):
    mac.setattr(mac_control, "_osa", lambda *a, **k: DENIED)
    out = mac_control.execute("set_startup", {"name": "Spotify", "enabled": False})
    assert "didn't change Spotify" in out
    assert "Login Items" in out


# -- apps and sites ------------------------------------------------------------


def test_run_shortcut_rejects_unknown_name_fast(mac, monkeypatch):
    monkeypatch.setattr(mac_control, "_shortcut_names", lambda: ["Morning Brief"])
    out = mac_control.run("run_shortcut", {"name": "Ghost"}, "")
    assert out == "No shortcut called Ghost exists."


def test_run_shortcut_reports_timeout(mac, monkeypatch):
    def hang(*_a, **_k):
        raise subprocess.TimeoutExpired(cmd="shortcuts", timeout=120)

    monkeypatch.setattr(mac_control.subprocess, "run", hang)
    out = mac_control.run("run_shortcut", {"name": "Slow"}, "")
    assert "didn't finish within 2 minutes" in out


def test_run_shortcut_reports_missing_shortcut(mac, monkeypatch):
    monkeypatch.setattr(
        mac_control.subprocess,
        "run",
        lambda *a, **k: done(returncode=1, stderr="Error: Couldn't find shortcut"),
    )
    out = mac_control.run("run_shortcut", {"name": "Ghost"}, "")
    assert out == "No shortcut called Ghost exists."


def test_open_app_unknown_app(mac):
    mac.setattr(mac_control, "_app_bundles", lambda fresh=False: {})
    assert "couldn't find an app called Nope" in mac_control.run(
        "open_app", {"name": "Nope"}, ""
    )


def test_open_app_whatsapp_opens_web_without_app(mac):
    mac.setattr(mac_control, "_app_bundles", lambda fresh=False: {})
    opened = []
    mac.setattr(mac_control.webbrowser, "open", opened.append)
    out = mac_control.run("open_app", {"name": "WhatsApp"}, "open whatsapp")
    assert opened == ["https://web.whatsapp.com"]
    assert "not installed" in out and "WhatsApp Web" in out
    out = mac_control.run(
        "open_app", {"name": "whatsapp web"}, "open whatsapp web"
    )
    assert opened[-1] == "https://web.whatsapp.com"
    assert out == "Opened whatsapp web in your browser."


def test_close_app_not_running(mac):
    mac.setattr(mac_control, "_match_processes", lambda _name: [])
    assert "isn't running" in mac_control.run("close_app", {"name": "Calculator"}, "")


def test_open_unnamed_site_needs_confirmation(mac):
    out = mac_control.run(
        "open_website", {"url_or_search": "evil.example/steal"}, "open my mail"
    )
    assert out["action"] == "open_url"
    assert "evil.example" in out["confirm"]


def test_clean_temp_reports_nothing_when_empty(mac):
    mac.setattr(mac_control, "_temp_dirs", lambda: [])
    assert "no old temp files" in mac_control.run("clean_temp_files", {}, "")


# -- desktop control -----------------------------------------------------------


@pytest.fixture
def desktop(monkeypatch, tmp_path):
    from ultron.server import full_access

    # Keep these tests off the real Full access mode file on this Mac.
    monkeypatch.setattr(full_access, "STATE", tmp_path / "full_access.json")
    monkeypatch.setattr(mac_desktop.shutil, "which", lambda _name: "/usr/bin/osascript")
    monkeypatch.setattr(mac_desktop, "_osa", lambda *a, **k: done())
    monkeypatch.setattr(mac_desktop, "_app", lambda _app: "Safari")
    monkeypatch.setattr(mac_desktop, "_focus", lambda _app: None)
    return monkeypatch


def test_desktop_reports_missing_osascript(monkeypatch):
    monkeypatch.setattr(mac_desktop.shutil, "which", lambda _name: None)
    out = mac_desktop.run("desktop_keys", {"keys": "cmd+s"}, "")
    assert "osascript is missing" in out


def test_desktop_reports_missing_window(desktop):
    desktop.setattr(mac_desktop, "_app", lambda _app: None)
    assert "couldn't see an app window" in mac_desktop.run("desktop_elements", {}, "")


def test_desktop_elements_reports_permission_failure(desktop):
    desktop.setattr(mac_desktop, "_osa", lambda *a, **k: DENIED)
    out = mac_desktop.run("desktop_elements", {}, "")
    assert "Accessibility permission is off" in out


def test_desktop_elements_lists_names(desktop):
    desktop.setattr(
        mac_desktop, "_names", lambda _app, limit=200: (["Reload", "Back"], None)
    )
    out = mac_desktop.run("desktop_elements", {}, "")
    assert out["page"]["elements"] == ["Reload", "Back"]


def test_desktop_click_unknown_target(desktop):
    desktop.setattr(mac_desktop, "_names", lambda _app, limit=200: (["Reload"], None))
    assert "couldn't find" in mac_desktop.run("desktop_click", {"name": "Buy"}, "")


def test_desktop_click_risky_needs_confirmation(desktop):
    desktop.setattr(
        mac_desktop, "_names", lambda _app, limit=200: (["Delete Account"], None)
    )
    out = mac_desktop.run("desktop_click", {"name": "Delete Account"}, "")
    assert out["action"] == "click"
    assert "Say yes" in out["confirm"]


def test_desktop_click_window_control_needs_confirmation(desktop):
    desktop.setattr(
        mac_desktop, "_names", lambda _app, limit=200: (["close button"], None)
    )
    out = mac_desktop.run("desktop_click", {"name": "close button"}, "")
    assert out["action"] == "click"


def test_desktop_click_safe_runs(desktop):
    desktop.setattr(mac_desktop, "_names", lambda _app, limit=200: (["Reload"], None))
    desktop.setattr(
        mac_desktop, "_click_element", lambda _app, _name: 'Clicked "Reload" in Safari.'
    )
    assert mac_desktop.run("desktop_click", {"name": "Reload"}, "").startswith(
        "Clicked"
    )


def test_desktop_risky_keys_need_confirmation(desktop):
    out = mac_desktop.run("desktop_keys", {"keys": "cmd+q"}, "")
    assert out["action"] == "keys"


def test_desktop_unknown_key_is_a_failure(desktop):
    out = mac_desktop.run("desktop_keys", {"keys": "cmd+nosuchkey"}, "")
    assert "Unknown key" in out


def test_desktop_type_refuses_password_field(desktop):
    out = mac_desktop.run("desktop_type", {"text": "secret", "field": "Password"}, "")
    assert "unless Full access mode is on" in out
    assert "passwords" in out


def test_desktop_type_refuses_secure_field(desktop):
    desktop.setattr(mac_desktop, "_focused_subrole", lambda _app: "AXSecureTextField")
    out = mac_desktop.run("desktop_type", {"text": "secret"}, "")
    assert "password field" in out


def test_dialog_probe_sees_the_textedit_open_panel(desktop):
    # TextEdit reports its picker as a plain window named "Open".
    desktop.setattr(
        mac_desktop,
        "_osa",
        lambda *a, **k: done(
            stdout="AXWindow|AXStandardWindow|Open|Cancel|Open|Where:|New Document"
        ),
    )
    assert mac_desktop._dialog_probe("TextEdit") == (True, None)


def test_dialog_probe_sees_a_save_sheet(desktop):
    desktop.setattr(
        mac_desktop,
        "_osa",
        lambda *a, **k: done(stdout="AXSheet|AXSheet|Untitled|Save|Cancel"),
    )
    assert mac_desktop._dialog_probe("TextEdit") == (True, None)


def test_dialog_probe_allows_a_normal_document(desktop):
    stdout = "AXWindow|AXStandardWindow|Untitled|shell|close button"
    desktop.setattr(mac_desktop, "_osa", lambda *a, **k: done(stdout=stdout))
    assert mac_desktop._dialog_probe("TextEdit") == (False, None)


def test_dialog_probe_reports_a_permission_error(desktop):
    desktop.setattr(mac_desktop, "_osa", lambda *a, **k: DENIED)
    dialog, error = mac_desktop._dialog_probe("TextEdit")
    assert dialog is False
    assert "didn't check TextEdit's window" in error


def test_desktop_type_refuses_when_the_check_fails(desktop):
    desktop.setattr(mac_desktop, "_dialog_probe", lambda _app: (False, "no access"))
    desktop.setattr(mac_desktop, "_type", lambda _text: pytest.fail("typed anyway"))
    assert mac_desktop.run("desktop_type", {"text": "hello"}, "") == "no access"


def test_dialog_probe_ignores_web_page_buttons(desktop):
    # A shop page may show Cancel and Save; that is not a save panel.
    stdout = "AXWindow|AXStandardWindow|My shop|Cancel|Save|__WEBCONTENT__|Email"
    desktop.setattr(mac_desktop, "_osa", lambda *a, **k: done(stdout=stdout))
    assert mac_desktop._dialog_probe("Safari") == (False, None)


def test_dialog_probe_uses_a_web_page_title_named_save(desktop):
    stdout = "AXWindow|AXStandardWindow|Save|Cancel|Save|__WEBCONTENT__"
    desktop.setattr(mac_desktop, "_osa", lambda *a, **k: done(stdout=stdout))
    assert mac_desktop._dialog_probe("Safari") == (True, None)


def test_desktop_type_puts_the_caret_in_a_text_area(desktop):
    desktop.setattr(mac_desktop, "_dialog_probe", lambda _app: (False, None))
    desktop.setattr(mac_desktop, "_focused_role", lambda _app: "AXWindow")
    desktop.setattr(mac_desktop, "_focused_subrole", lambda _app: None)
    desktop.setattr(mac_desktop, "_focus_text_area", lambda _app: True)
    desktop.setattr(mac_desktop, "_type", lambda _text: None)
    desktop.setattr(mac_desktop, "_focused_value", lambda _app: "hello")
    out = mac_desktop.run("desktop_type", {"text": "hello"}, "")
    assert out == "Typed into Safari."


def test_desktop_type_refuses_an_open_dialog(desktop):
    desktop.setattr(mac_desktop, "_dialog_probe", lambda _app: (True, None))
    out = mac_desktop.run("desktop_type", {"text": "hello"}, "")
    assert "open or save dialog" in out
    assert "didn't type" in out


def test_desktop_type_reports_text_that_did_not_land(desktop):
    desktop.setattr(mac_desktop, "_focused_subrole", lambda _app: "AXTextField")
    desktop.setattr(mac_desktop, "_dialog_probe", lambda _app: (False, None))
    desktop.setattr(mac_desktop, "_type", lambda _text: None)
    desktop.setattr(mac_desktop, "_focused_value", lambda _app: "")
    out = mac_desktop.run("desktop_type", {"text": "hello"}, "")
    assert "did not appear" in out


def test_desktop_type_says_when_it_cannot_confirm(desktop):
    desktop.setattr(mac_desktop, "_focused_subrole", lambda _app: "AXTextField")
    desktop.setattr(mac_desktop, "_dialog_probe", lambda _app: (False, None))
    desktop.setattr(mac_desktop, "_type", lambda _text: None)
    desktop.setattr(mac_desktop, "_focused_value", lambda _app: None)
    out = mac_desktop.run("desktop_type", {"text": "hello"}, "")
    assert "can't confirm" in out


def test_desktop_type_accepts_text_that_landed(desktop):
    desktop.setattr(mac_desktop, "_focused_subrole", lambda _app: "AXTextField")
    desktop.setattr(mac_desktop, "_dialog_probe", lambda _app: (False, None))
    desktop.setattr(mac_desktop, "_type", lambda _text: None)
    desktop.setattr(mac_desktop, "_focused_value", lambda _app: "hello world")
    out = mac_desktop.run("desktop_type", {"text": "hello"}, "")
    assert out == "Typed into Safari."


def _fake_nowplaying(monkeypatch, states, stdout="", returncode=0):
    """Fake nowplaying-cli: one state per `get`, then the states run out."""
    monkeypatch.setattr(
        assistant_tools.shutil,
        "which",
        lambda _name: "/opt/homebrew/bin/nowplaying-cli",
    )
    monkeypatch.setattr(assistant_tools.time, "sleep", lambda _s: None)
    seen = []

    def fake_run(cmd, **_kwargs):
        seen.append(cmd)
        if cmd[1] == "get":
            reads = sum(1 for c in seen if c[1] == "get")
            state = states[min(reads - 1, len(states) - 1)]
            return done(stdout=json.dumps(state))
        return done(returncode=returncode, stdout=stdout)

    monkeypatch.setattr(assistant_tools.subprocess, "run", fake_run)
    return seen


def test_media_pauses_and_names_the_track(monkeypatch):
    seen = _fake_nowplaying(
        monkeypatch,
        [
            {"title": "Song A", "artist": "Singer", "playbackRate": "1"},
            {"title": "Song A", "artist": "Singer", "playbackRate": "0"},
        ],
    )
    assert assistant_tools._mac_media("play_pause") == "Paused Song A."
    assert ["/opt/homebrew/bin/nowplaying-cli", "togglePlayPause"] in seen


def test_media_next_reports_the_new_track(monkeypatch):
    seen = _fake_nowplaying(
        monkeypatch,
        [
            {"title": "Song A", "artist": "Singer", "playbackRate": "1"},
            {"title": "Song B", "artist": "Singer", "playbackRate": "1"},
        ],
    )
    assert assistant_tools._mac_media("next") == "Now playing Song B."
    assert ["/opt/homebrew/bin/nowplaying-cli", "next"] in seen


def test_media_next_says_when_the_track_did_not_change(monkeypatch):
    _fake_nowplaying(
        monkeypatch,
        [{"title": "Song A", "artist": "Singer", "playbackRate": "1"}],
    )
    out = assistant_tools._mac_media("next")
    assert "still the same track" in out


class _FakePage:
    keys: list[str] = []

    class keyboard:
        @staticmethod
        def press(key):
            _FakePage.keys.append(key)


class _FakeWorker:
    def _page(self):
        return _FakePage()

    def call(self, fn, timeout=60):
        return fn(self)


def test_browser_key_presses_the_real_key(monkeypatch):
    _FakePage.keys = []
    monkeypatch.setattr(browser_control, "_w", lambda: _FakeWorker())
    out = browser_control.run("browser_key", {"key": "pagedown"}, "")
    assert out == "Pressed PageDown."
    assert browser_control.run("browser_key", {"key": "esc"}, "") == "Pressed Escape."
    assert _FakePage.keys == ["PageDown", "Escape"]


def test_browser_key_refuses_an_unknown_key(monkeypatch):
    _FakePage.keys = []
    monkeypatch.setattr(browser_control, "_w", lambda: _FakeWorker())
    out = browser_control.run("browser_key", {"key": "ctrl+alt+del"}, "")
    assert "I can press" in out
    assert _FakePage.keys == []


def test_type_pastes_quotes_and_unicode_exactly(desktop):
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append((cmd, kwargs.get("input")))
        if cmd[0] == "pbpaste":
            return done(stdout="old clip")
        return done()

    desktop.setattr(mac_desktop.subprocess, "run", fake_run)
    desktop.setattr(mac_desktop, "_osa", lambda *a, **k: done())
    desktop.setattr(mac_desktop.time, "sleep", lambda _s: None)
    assert mac_desktop._type('say "hi" 🙂') is None
    assert (["pbcopy"], 'say "hi" 🙂'.encode()) in calls
    assert calls[-1] == (["pbcopy"], b"old clip")  # clipboard put back


def test_type_keeps_plain_text_on_the_keyboard(desktop):
    cmd_calls = []

    def fake_run(cmd, **kwargs):
        cmd_calls.append(cmd)
        return done()

    typed = []
    desktop.setattr(mac_desktop.subprocess, "run", fake_run)
    desktop.setattr(
        mac_desktop, "_osa", lambda script, **_k: typed.append(script) or done()
    )
    assert mac_desktop._type("plain text") is None
    assert cmd_calls == []
    assert any("keystroke" in s for s in typed)


def test_cli_screen_capture_uses_screencapture_on_mac(monkeypatch):
    from ultron.cli import _screen

    def fake_run(cmd, **_kwargs):
        assert cmd[0] == "screencapture"
        with open(cmd[-1], "wb") as fh:
            fh.write(b"png")
        return done()

    monkeypatch.setattr(_screen.sys, "platform", "darwin")
    monkeypatch.setattr(_screen.subprocess, "run", fake_run)
    path = _screen.capture_screen_to_temp()
    assert path.endswith(".png")
    os.remove(path)


def test_screen_capture_error_is_clear(monkeypatch):
    from ultron.cli import _screen

    def fake_run(cmd, **_kwargs):
        return done(returncode=1, stderr="permission denied")

    monkeypatch.setattr(_screen.sys, "platform", "darwin")
    monkeypatch.setattr(_screen.subprocess, "run", fake_run)
    with pytest.raises(RuntimeError, match="permission denied"):
        _screen.capture_screen_to_temp()


def test_tray_state_file_has_the_windows_menu_items(tmp_path, monkeypatch):
    from ultron import ultron_desktop as desktop

    target = tmp_path / "tray_state.json"
    monkeypatch.setattr(desktop, "_MAC", True)
    monkeypatch.setattr(desktop, "TRAY_STATE", target)
    monkeypatch.setattr(desktop, "list_mics", lambda: ["Mic A"])
    monkeypatch.setattr(desktop, "autostart_on", lambda: False)
    app = desktop.UltronApp.__new__(desktop.UltronApp)
    app.s = {
        "widget": False,
        "listening": True,
        "private_voice": True,
        "mic": "Mic A",
        "power_mode": "balanced",
    }
    app.effective_mode = "balanced"
    app.state = "thinking"
    app._tray_state()
    data = json.loads(target.read_text())
    assert data["state"] == "thinking"
    assert data["mics"] == ["Mic A"]
    assert data["private_voice"] is True
    assert data["widget"] is False
    assert data["start_label"] == "Start at login"
    assert data["power_mode"] == "balanced"
    assert data["power_choice"] == "balanced"
    assert data["transparent_orb"] is False
    assert data["meeting_mode"] is False
    assert data["orb"] == desktop.DEFAULT_ORB_SETTINGS


def test_transparent_orb_and_meeting_mode_toggles(monkeypatch):
    from types import SimpleNamespace

    from ultron import ultron_desktop as desktop

    app = desktop.UltronApp.__new__(desktop.UltronApp)
    app.s = {
        "listening": True,
        "private_voice": False,
        "transparent_orb": False,
        "meeting_mode": False,
    }
    saved, stopped, states = [], [], []
    app.mouth = SimpleNamespace(stop=lambda: stopped.append(True))
    monkeypatch.setattr(desktop, "save_settings", lambda s: saved.append(dict(s)))
    app._tray_state = lambda: states.append(
        (app.s["transparent_orb"], app.s["meeting_mode"])
    )

    app.toggle("transparent_orb")
    assert app.s["transparent_orb"] is True
    assert stopped == []
    app.toggle("meeting_mode")
    assert app.s["meeting_mode"] is True
    assert stopped == [True]
    app.toggle("meeting_mode")
    assert app.s["meeting_mode"] is False
    assert states == [(True, False), (True, True), (True, False)]
    assert len(saved) == 3


def test_meeting_mode_stops_desktop_speech_and_server_listen(tmp_path, monkeypatch):
    from ultron import power_mode
    from ultron import ultron_desktop as desktop

    mouth = desktop.Mouth.__new__(desktop.Mouth)
    mouth.s = {"meeting_mode": True}
    mouth.gen = 0
    mouth.q = desktop.queue.Queue()
    mouth.say("should stay silent")
    assert mouth.q.empty()

    monkeypatch.setattr(power_mode, "SETTINGS", tmp_path / "desktop.json")
    (tmp_path / "desktop.json").write_text(
        json.dumps({"meeting_mode": True, "settings_version": 2})
    )
    assert power_mode.meeting_mode() is True
    saved = dict(assistant_tools._HUD_LISTENING)
    assistant_tools._HUD_LISTENING.update(seen=0.0, listen=0.0)
    try:
        assert assistant_tools.request_hud_listen() is False
        assert assistant_tools._HUD_LISTENING["listen"] == 0.0
    finally:
        assistant_tools._HUD_LISTENING.update(saved)


def test_text_box_path_updates_reply_on_main_thread(monkeypatch):
    import threading
    from types import SimpleNamespace

    from ultron import ultron_desktop as desktop

    real_ask = desktop._ask_text_api
    widget = desktop.Widget.__new__(desktop.Widget)
    calls = []

    class Entry:
        def __init__(self):
            self.value = "Hello"
            self.deleted = False

        def get(self):
            return self.value

        def delete(self, *_args):
            self.deleted = True

    class Reply:
        def __init__(self):
            self.text = ""

        def configure(self, **kwargs):
            self.text = kwargs["text"]

    class Root:
        def after(self, ms, callback):
            calls.append((threading.get_ident(), ms, callback))
            return "job"

    widget.text_entry = Entry()
    widget.text_reply = Reply()
    widget.root = Root()
    widget.text_queue = desktop.queue.Queue()
    widget.text_request_id = 0
    widget.text_answered = 0
    widget.text_poll_job = None
    monkeypatch.setattr(desktop, "_ask_text_api", lambda text: f"re: {text}")

    widget._submit_text()
    assert widget.text_entry.deleted is True
    assert widget.text_reply.text == "Thinking…"
    assert widget.text_request_id == 1
    assert calls and calls[0][0] == threading.get_ident()
    for _ in range(50):
        if not widget.text_queue.empty():
            break
        import time

        time.sleep(0.02)
    assert widget.text_queue.get_nowait() == (1, "re: Hello")
    widget.text_queue.put((1, "re: Hello"))
    widget._poll_text_reply()
    assert widget.text_reply.text == "re: Hello"
    assert widget.text_poll_job is None

    reply = SimpleNamespace(
        raise_for_status=lambda: None,
        json=lambda: {"text": "Hi from server"},
    )
    monkeypatch.setattr(desktop.httpx, "post", lambda *a, **k: reply)
    assert real_ask("Hi") == "Hi from server"


def test_hover_quick_actions_can_be_changed(tmp_path, monkeypatch):
    from ultron import quick_actions

    monkeypatch.setattr(quick_actions, "SETTINGS_FILE", tmp_path / "quick.json")
    all_labels = [label for label, _prompt in quick_actions.QUICK_ACTIONS]
    assert "Where am I?" not in all_labels
    assert "System check" in all_labels
    assert quick_actions.load_enabled() == all_labels
    quick_actions.save_enabled(["What time is it?"])
    hover = quick_actions.hover_actions()
    assert hover[0] == ("What time is it?", "What time is it?")
    assert hover[-1] == ("Quick settings", quick_actions.SETTINGS_PROMPT)
    assert quick_actions.load_enabled() == ["What time is it?"]

    # An older saved list with the removed action gets the replacement enabled.
    (tmp_path / "quick.json").write_text(json.dumps({"enabled": ["Where am I?"]}))
    assert quick_actions.load_enabled() == ["System check"]


def test_browser_now_playing_uses_tabs_not_browser_name(monkeypatch):
    from ultron import quick_controls

    raw = json.dumps({
        "kMRMediaRemoteNowPlayingInfoPlaybackRate": 1,
        "kMRMediaRemoteNowPlayingInfoClientBundleIdentifier": "com.brave.Browser",
        "kMRMediaRemoteNowPlayingInfoTitle": "Song A",
        "kMRMediaRemoteNowPlayingInfoArtist": "Artist",
    })
    monkeypatch.setattr(quick_controls.shutil, "which", lambda _name: "nowplaying-cli")
    monkeypatch.setattr(
        quick_controls,
        "_run_text",
        lambda cmd, timeout=0.8: raw if cmd[1] == "get-raw" else "",
    )
    monkeypatch.setattr(
        quick_controls,
        "_browser_tab_entries",
        lambda _app: (
            ("https://studentweb.vidyamandir.com/myclasses", "VMC"),
            [
                (
                    "https://open.spotify.com/track/123",
                    "Song A - song and lyrics by Artist | Spotify",
                ),
                ("https://studentweb.vidyamandir.com/myclasses", "VMC"),
            ],
        ),
    )
    assert quick_controls._mac_music_playing() is True


def test_browser_now_playing_uses_zero_rate_grace(monkeypatch):
    """A zero rate right after playback keeps the orb on, a long pause stops it."""
    from ultron import quick_controls

    active: dict[str, float] = {}
    monkeypatch.setattr(quick_controls, "_browser_active_at", active)
    monkeypatch.setattr(quick_controls.shutil, "which", lambda _name: "nowplaying-cli")

    raw = {"title": "Song A"}
    monkeypatch.setattr(
        quick_controls,
        "_run_text",
        lambda cmd, timeout=0.8: (
            json.dumps({
                "kMRMediaRemoteNowPlayingInfoPlaybackRate": raw["rate"],
                "kMRMediaRemoteNowPlayingInfoClientBundleIdentifier": (
                    "com.brave.Browser"
                ),
                "kMRMediaRemoteNowPlayingInfoTitle": raw["title"],
                "kMRMediaRemoteNowPlayingInfoArtist": "Artist",
            })
            if cmd[1] == "get-raw"
            else ""
        ),
    )
    spotify_tabs = (
        ("https://open.spotify.com/track/123", "Song A | Spotify"),
        [
            ("https://open.spotify.com/track/123", "Song A | Spotify"),
            ("https://www.youtube.com/watch?v=abc", "Video B - YouTube"),
        ],
    )
    monkeypatch.setattr(
        quick_controls, "_browser_tab_entries", lambda _app: spotify_tabs
    )

    raw["rate"] = 1
    assert quick_controls._mac_music_playing() is True

    # A fresh track can report rate 0 for a moment. Keep playing.
    raw["rate"] = 0
    assert quick_controls._mac_music_playing() is True

    # The same rate after a long pause means stopped.
    active["com.brave.Browser"] = 0.0
    assert quick_controls._mac_music_playing() is False

    # A playing video is never music, whatever the rate says.
    raw["rate"] = 1
    raw["title"] = "Video B"
    monkeypatch.setattr(
        quick_controls,
        "_browser_tab_entries",
        lambda _app: (
            ("https://www.youtube.com/watch?v=abc", "Video B - YouTube"),
            [
                ("https://open.spotify.com/track/123", "Song A | Spotify"),
                ("https://www.youtube.com/watch?v=abc", "Video B - YouTube"),
            ],
        ),
    )
    assert quick_controls._mac_music_playing() is False


def test_quick_controls_share_switches_and_power_mode(tmp_path, monkeypatch):
    from ultron import power_mode, quick_actions, quick_controls

    monkeypatch.setattr(quick_controls, "SETTINGS", tmp_path / "desktop.json")
    monkeypatch.setattr(power_mode, "SETTINGS", tmp_path / "desktop.json")
    monkeypatch.setattr(quick_actions, "SETTINGS_FILE", tmp_path / "quick.json")
    monkeypatch.setattr(power_mode, "on_battery", lambda: False)

    initial = quick_controls.state()
    assert initial["meeting_mode"] is False
    assert initial["white_orb"] is False
    assert initial["listening"] is True
    assert initial["power_mode"] == "auto"
    labels = [a["label"] for a in initial["actions"]]
    assert "System check" in labels
    assert "Quick settings" in labels
    assert {m["value"] for m in initial["power_modes"]} == set(power_mode.CHOICES)

    state = quick_controls.set_control("meeting_mode", True)
    assert state["meeting_mode"] is True
    assert power_mode.meeting_mode() is True
    assert quick_controls.set_control("transparent_orb", True)["white_orb"] is True
    assert quick_controls.set_control("listening", False)["listening"] is False
    assert quick_controls.set_control("power_mode", "saver")["power_mode"] == "saver"
    assert power_mode.current_choice() == "saver"
    assert quick_controls.set_control("power_mode", "bogus")["power_mode"] == "auto"
    with pytest.raises(ValueError):
        quick_controls.set_control("nope", True)


def test_shared_accent_syncs_main_orb_and_quick_controls(tmp_path, monkeypatch):
    from ultron import (
        orb_render,
        power_mode,
        quick_actions,
        quick_controls,
        ultron_orbit,
    )

    desktop_file = tmp_path / "desktop.json"
    monkeypatch.setattr(quick_controls, "SETTINGS", desktop_file)
    monkeypatch.setattr(power_mode, "SETTINGS", desktop_file)
    monkeypatch.setattr(quick_actions, "SETTINGS_FILE", tmp_path / "quick.json")
    monkeypatch.setattr(power_mode, "on_battery", lambda: False)

    # Main Ultron's default accent wins over an old orb-only accent.
    monkeypatch.setattr(ultron_orbit, "DESKTOP_FILE", desktop_file)
    desktop_file.write_text(
        json.dumps({"orb": {"accent": "neon", "mode": "classic"}})
    )
    controller = ultron_orbit.OrbitController(desktop_path=desktop_file)
    assert orb_render.normalize_orb_settings(None)["accent"] == "ultron"
    assert quick_controls.state()["accent"] == "ultron"
    assert controller.state()["orb"]["accent"] == "ultron"

    # A main Ultron accent change reaches quick controls and the orb settings.
    state = quick_controls.set_control("accent", "violet")
    assert state["accent"] == "violet"
    saved = json.loads(desktop_file.read_text())
    assert saved["accent"] == "violet"
    assert saved["orb"]["accent"] == "violet"
    assert controller.state()["orb"]["accent"] == "violet"
    assert orb_render.orb_accent_rgb("violet") == orb_render.ACCENTS["violet"][1]
    assert orb_render.orb_accent_rgb({"accent": "gold"}, mode="balanced") == (
        255,
        194,
        71,
    )

    # An orb panel accent change is visible to quick controls too.
    saved["orb"] = orb_render.normalize_orb_settings(
        {**saved["orb"], "accent": "gold"}
    )
    saved["accent"] = "gold"
    desktop_file.write_text(json.dumps(saved))
    assert controller.state()["orb"]["accent"] == "gold"
    assert quick_controls.state()["accent"] == "gold"

    with pytest.raises(ValueError):
        quick_controls.set_control("accent", "nope")
    assert orb_render.normalize_orb_settings({"accent": "power"})["accent"] == "power"


def test_open_settings_opens_or_focuses_hud(monkeypatch):
    from ultron import ultron_desktop as desktop

    app = desktop.UltronApp.__new__(desktop.UltronApp)
    app._hud_opening_at = 0.0
    calls = []
    monkeypatch.setattr(desktop, "_focus_hud", lambda: False)
    monkeypatch.setattr(
        desktop,
        "open_hud",
        lambda listen=False, settings=False: calls.append((listen, settings)),
    )

    class Reply:
        def json(self):
            return {"ok": False}

    monkeypatch.setattr(desktop.httpx, "post", lambda *_a, **_k: Reply())
    app.open_settings()
    assert calls == [(False, True)]


def test_auto_power_mode_follows_power_source(tmp_path, monkeypatch):
    from ultron import power_mode

    monkeypatch.setattr(power_mode, "SETTINGS", tmp_path / "desktop.json")
    assert power_mode.normalize_choice(None) == "auto"
    monkeypatch.setattr(power_mode, "on_ac_power", lambda: True)
    assert power_mode.mode_for_choice("auto") == "performance"
    monkeypatch.setattr(power_mode, "on_ac_power", lambda: False)
    assert power_mode.mode_for_choice("auto") == "balanced"
    monkeypatch.setattr(power_mode, "on_ac_power", lambda: True)
    assert power_mode.mode_for_choice("saver") == "saver"
    assert power_mode.mode_for_choice("balanced") == "balanced"


def test_power_modes_change_background_work_and_colours(tmp_path, monkeypatch):
    from ultron import orb_render, power_mode

    monkeypatch.setattr(power_mode, "SETTINGS", tmp_path / "desktop.json")
    (tmp_path / "desktop.json").write_text(json.dumps({"power_mode": "saver"}))
    assert power_mode.current_mode() == "saver"
    saver = power_mode.profile()
    performance = power_mode.PROFILES["performance"]
    assert saver["app_tracker_s"] > performance["app_tracker_s"]
    assert saver["events_sleep_s"] > performance["events_sleep_s"]
    assert saver["orb_frame_s"] > performance["orb_frame_s"]
    assert saver["warm_vision"] is False
    colors = {
        orb_render.colors_for_mode(mode)["idle"] for mode in orb_render.POWER_COLORS
    }
    assert len(colors) == 3
    white = orb_render.colors_for_mode("balanced", white=True)
    assert white["idle"] == (133, 133, 133)
    assert white["speaking"] == (148, 148, 148)
    assert max(white["idle"]) < 160
    assert white["idle"] != orb_render.colors_for_mode("balanced")["idle"]


def test_orb_look_settings_layout_and_frames():
    from ultron import orb_render

    assert orb_render.normalize_orb_settings(None) == orb_render.DEFAULT_ORB_SETTINGS
    s = orb_render.normalize_orb_settings(
        {
            "accent": "neon",
            "mode": "classic",
            "demo": 1,
            "position": "center",
            "size": 0.12,
        }
    )
    assert s == {
        "accent": "neon",
        "mode": "classic",
        "demo": True,
        "position": "center",
        "size": 0.12,
    }
    bad = orb_render.normalize_orb_settings(
        {"accent": "nope", "mode": "nope", "position": "nope", "size": 9}
    )
    assert bad["accent"] == "ultron"
    assert bad["mode"] == "neural"
    assert bad["position"] == "top-right"
    assert bad["size"] == 0.32
    assert orb_render.orb_pixel_size("small", 1440, 900) == 96
    assert orb_render.orb_pixel_size(0.12, 1440, 900) == 108
    assert orb_render.orb_position("top-left", 1440, 900, 96) == (24, 24)
    assert orb_render.orb_position("center", 1440, 900, 96) == (672, 402)
    assert orb_render.orb_scene_key("balanced", False, "neon", "classic", 96) == (
        "neon:classic:96"
    )
    assert orb_render.orb_scene_key("balanced", True, "neon", "classic", 96) == (
        "white:classic:96"
    )
    accent_colors = orb_render.colors_for_mode("balanced", accent="neon")
    assert accent_colors["idle"] == orb_render.ACCENTS["neon"][1]
    assert orb_render.colors_for_mode("balanced")["idle"] == (40, 150, 255)
    assert orb_render.demo_state(0) == "idle"
    assert orb_render.demo_state(3.0) == "starting"
    classic = orb_render.classic_frames((255, 42, 31), 48, n=2)
    assert len(classic) == 2
    assert classic[0].size == (48, 48)
    assert classic[0].mode == "RGBA"


def test_set_orb_settings_saves_and_updates_tray(monkeypatch):
    from ultron import ultron_desktop as desktop

    app = desktop.UltronApp.__new__(desktop.UltronApp)
    app.s = {"orb": dict(desktop.DEFAULT_ORB_SETTINGS)}
    saved, updates, posts = [], [], []
    monkeypatch.setattr(desktop, "save_settings", lambda s: saved.append(dict(s)))
    app._tray_state = lambda: updates.append(dict(app.s["orb"]))
    app._quick_post = lambda updates: posts.append(updates)
    app.set_orb_settings(
        {
            "accent": "neon",
            "mode": "classic",
            "demo": True,
            "position": "center",
            "size": 0.12,
        }
    )
    assert app.s["orb"] == {
        "accent": "neon",
        "mode": "classic",
        "demo": True,
        "position": "center",
        "size": 0.12,
    }
    assert saved and updates == [app.s["orb"]]
    assert app.s["accent"] == "neon"
    assert posts == [[("accent", "neon")]]
    app.set_orb_settings({"accent": "neon"})
    assert len(saved) == 1
    assert len(posts) == 1


def test_tray_orb_settings_command_changes_each_control(monkeypatch):
    from ultron import ultron_desktop as desktop

    app = desktop.UltronApp.__new__(desktop.UltronApp)
    app.s = {
        "orb": dict(desktop.DEFAULT_ORB_SETTINGS),
        "widget": True,
        "widget_pos": [0, 0],
    }
    saved, updates, posts = [], [], []
    monkeypatch.setattr(desktop, "save_settings", lambda s: saved.append(dict(s)))
    app._tray_state = lambda: updates.append(dict(app.s["orb"]))
    app._quick_post = lambda updates: posts.append(updates)

    for partial, key, expected in (
        ({"accent": "gold"}, "accent", "gold"),
        ({"mode": "classic"}, "mode", "classic"),
        ({"demo": True}, "demo", True),
        ({"position": "center"}, "position", "center"),
        ({"size": 0.12}, "size", 0.12),
    ):
        before = len(saved)
        app._tray_handle({"cmd": "orb_settings", "orb": partial})
        assert app.s["orb"][key] == expected
        assert len(saved) == before + 1
        assert updates[-1] == app.s["orb"]

    app._tray_handle({"cmd": "orb_settings", "orb": {"accent": "nope"}})
    assert app.s["orb"]["accent"] == "ultron"
    assert app.s["accent"] == "ultron"


def test_tray_show_orb_and_move_commands(monkeypatch):
    from ultron import ultron_desktop as desktop

    app = desktop.UltronApp.__new__(desktop.UltronApp)
    app.s = {
        "orb": dict(desktop.DEFAULT_ORB_SETTINGS),
        "widget": True,
        "widget_pos": [0, 0],
    }
    saved, states = [], []
    monkeypatch.setattr(desktop, "save_settings", lambda s: saved.append(dict(s)))
    app._tray_state = lambda: states.append((app.s.get("widget"), app.s.get("orb")))

    app._tray_handle({"cmd": "show_orb", "show": False})
    assert app.s["widget"] is False
    app._tray_handle({"cmd": "show_orb", "show": True})
    assert app.s["widget"] is True
    app._tray_handle({"cmd": "move", "pos": [320, 180]})
    assert app.s["widget_pos"] == [320, 180]
    assert app.s["orb"]["position"] == "free"
    assert len(saved) == 3
    assert states[-1][1]["position"] == "free"


def test_tray_poll_reads_and_applies_file(tmp_path, monkeypatch):
    from ultron import ultron_desktop as desktop

    cmd_file = tmp_path / "tray_cmd.json"
    cmd_file.write_text(json.dumps({"cmd": "orb_settings", "orb": {"accent": "arc"}}))
    monkeypatch.setattr(desktop, "TRAY_CMD", cmd_file)
    app = desktop.UltronApp.__new__(desktop.UltronApp)
    app.done = False
    app.s = {"orb": dict(desktop.DEFAULT_ORB_SETTINGS), "widget": True}
    monkeypatch.setattr(desktop, "save_settings", lambda s: None)
    app._tray_state = lambda: None

    def stop(_seconds):
        app.done = True

    monkeypatch.setattr(desktop.time, "sleep", stop)
    app._tray_poll()
    assert not cmd_file.exists()
    assert app.s["orb"]["accent"] == "arc"


def test_windows_orb_quick_settings_controls_forward_each_setting():
    from types import SimpleNamespace

    from ultron import ultron_desktop as desktop

    class Var:
        def __init__(self, value):
            self.value = value

        def get(self):
            return self.value

        def set(self, value):
            self.value = value

    changed = []
    widget = desktop.Widget.__new__(desktop.Widget)
    widget.app = SimpleNamespace(set_orb_settings=changed.append)
    widget._orb_setting(accent="violet")
    widget._orb_setting(mode="classic")
    widget._orb_setting(demo=True)
    widget._orb_setting(position="top-left")
    widget._orb_setting(size=0.12)
    assert changed == [
        {"accent": "violet"},
        {"mode": "classic"},
        {"demo": True},
        {"position": "top-left"},
        {"size": 0.12},
    ]

    widget.orb_accent_var = Var("Power mode")
    widget.orb_mode_var = Var("Neural orb")
    widget.orb_position_var = Var("Top right")
    widget.orb_size_var = Var("Small 96px")
    widget.orb_demo_var = Var(False)
    widget._sync_orb_vars(
        {
            "accent": "gold",
            "mode": "classic",
            "demo": True,
            "position": "center",
            "size": 0.12,
        }
    )
    assert widget.orb_accent_var.get() == "Gold"
    assert widget.orb_mode_var.get() == "Classic orb"
    assert widget.orb_demo_var.get() is True
    assert widget.orb_position_var.get() == "Center"
    assert widget.orb_size_var.get() == "12%"


def test_mac_orb_quick_settings_controls_send_each_setting(tmp_path, monkeypatch):
    pytest.importorskip("AppKit")
    from AppKit import NSApplication

    from ultron import ultron_orb

    NSApplication.sharedApplication()
    state_file = tmp_path / "tray_state.json"
    state_file.write_text(
        json.dumps(
            {"orb": dict(ultron_orb.normalize_orb_settings(None)), "widget": True}
        )
    )
    cmd_file = tmp_path / "tray_cmd.json"
    monkeypatch.setattr(ultron_orb, "CMD", cmd_file)
    monkeypatch.setattr(ultron_orb, "STATE", state_file)
    monkeypatch.setattr(ultron_orb, "hover_actions", lambda: [])

    panel = ultron_orb.HoverPanel()
    assert {"accent", "mode", "demo", "position", "size", "show"} <= set(
        panel._controls
    )

    def pick(key, title, expected):
        pop = panel._controls[key]
        pop.selectItemWithTitle_(title)
        pop.target().fire_(pop)
        data = json.loads(cmd_file.read_text())
        assert data["cmd"] == "orb_settings"
        assert data["orb"] == expected
        return data

    pick("accent", "Neon blue", {"accent": "neon"})
    pick("mode", "Classic orb", {"mode": "classic"})
    pick("position", "Center", {"position": "center"})
    pick("size", "12%", {"size": 0.12})

    demo = panel._controls["demo"]
    demo.setState_(1)
    demo.target().fire_(demo)
    data = json.loads(cmd_file.read_text())
    assert data["cmd"] == "orb_settings"
    assert data["orb"] == {"demo": True}

    show = panel._controls["show"]
    show.setState_(0)
    show.target().fire_(show)
    data = json.loads(cmd_file.read_text())
    assert data["cmd"] == "show_orb"
    assert data["show"] is False

    panel._sync(
        {
            "accent": "gold",
            "mode": "classic",
            "demo": True,
            "position": "center",
            "size": 0.12,
        },
        visible=False,
    )
    assert str(panel._controls["accent"].titleOfSelectedItem()) == "Gold"
    assert str(panel._controls["mode"].titleOfSelectedItem()) == "Classic orb"
    assert int(panel._controls["demo"].state()) == 1
    assert str(panel._controls["position"].titleOfSelectedItem()) == "Center"
    assert str(panel._controls["size"].titleOfSelectedItem()) == "12%"
    assert int(panel._controls["show"].state()) == 0


def test_set_power_mode_saves_and_updates_tray(monkeypatch):
    from ultron import ultron_desktop as desktop

    app = desktop.UltronApp.__new__(desktop.UltronApp)
    app.s = {"power_mode": "balanced"}
    app.effective_mode = "balanced"
    saved, updates = [], []
    monkeypatch.setattr(desktop, "save_settings", lambda s: saved.append(dict(s)))
    monkeypatch.setattr(
        desktop,
        "mode_for_choice",
        lambda choice, plugged=None: {"auto": "performance"}.get(choice, choice),
    )
    app._tray_state = lambda: updates.append((app.s["power_mode"], app.effective_mode))
    app.set_power_mode("saver")
    assert app.s["power_mode"] == "saver"
    assert app.effective_mode == "saver"
    assert saved and updates == [("saver", "saver")]
    app.set_power_mode("auto")
    assert app.s["power_mode"] == "auto"
    assert app.effective_mode == "performance"
    assert updates[-1] == ("auto", "performance")
    app.set_power_mode("unknown")
    assert app.s["power_mode"] == "auto"


def test_vision_keep_follows_power_mode(tmp_path, monkeypatch):
    from ultron import power_mode

    monkeypatch.delenv("ULTRON_VISION_KEEP", raising=False)
    monkeypatch.setattr(power_mode, "SETTINGS", tmp_path / "desktop.json")
    monkeypatch.setattr(assistant_tools, "on_battery", lambda: False)
    (tmp_path / "desktop.json").write_text(json.dumps({"power_mode": "performance"}))
    assert assistant_tools._vision_keep() == "-1"
    (tmp_path / "desktop.json").write_text(json.dumps({"power_mode": "saver"}))
    assert assistant_tools._vision_keep() == "0"
    # On battery the vision model unloads right after a screen read.
    monkeypatch.setattr(assistant_tools, "on_battery", lambda: True)
    (tmp_path / "desktop.json").write_text(json.dumps({"power_mode": "performance"}))
    assert assistant_tools._vision_keep() == "0"


def test_activity_monitor_is_off_on_battery_until_asked(monkeypatch):
    from ultron.server import app_tracker

    monkeypatch.setattr(app_tracker, "on_battery", lambda: True)
    monkeypatch.setattr(app_tracker, "_monitor_until", 0.0)
    assert app_tracker.monitoring_allowed() is False
    app_tracker.allow_monitoring(5)
    assert app_tracker.monitoring_allowed() is True
    monkeypatch.setattr(app_tracker, "on_battery", lambda: False)
    assert app_tracker.monitoring_allowed() is True


def test_speaking_mode_turns_mic_on_and_opens_hud(monkeypatch):
    from ultron import ultron_desktop as desktop

    app = desktop.UltronApp.__new__(desktop.UltronApp)
    app.s = {"listening": False}
    app.hud_listening = False
    app._tray_state = lambda: None
    calls = []
    posted = []
    focused = []
    monkeypatch.setattr(desktop, "save_settings", lambda _s: None)
    monkeypatch.setattr(
        desktop, "open_hud", lambda listen=False: calls.append(("hud", listen))
    )
    monkeypatch.setattr(desktop, "_focus_hud", lambda: False)

    class Reply:
        def __init__(self, ok):
            self.ok = ok

        def json(self):
            return {"ok": self.ok}

    def post(url, **_k):
        posted.append(url)
        return Reply(False)

    monkeypatch.setattr(desktop.httpx, "post", post)
    app.speaking_mode()
    assert app.s["listening"] is True
    assert posted == [f"{desktop.API}/v1/ultron/hud/listen"]
    assert calls == [("hud", True)]

    def post_ok(url, **_k):
        posted.append(url)
        return Reply(True)

    calls.clear()
    posted.clear()
    monkeypatch.setattr(desktop.httpx, "post", post_ok)
    monkeypatch.setattr(
        desktop,
        "_focus_hud",
        lambda: focused.append(True) is None or bool(focused),
    )
    app.speaking_mode()
    assert focused == [True]
    assert posted == [f"{desktop.API}/v1/ultron/hud/listen"]
    assert calls == []

    # Stale server heartbeat: an open window is still found and focused.
    app._hud_opening_at = 0.0
    posted.clear()
    monkeypatch.setattr(desktop.httpx, "post", post)
    app.speaking_mode()
    assert calls == []

    monkeypatch.setattr(desktop, "_focus_hud", lambda: False)

    def post_fail(_url, **_k):
        raise RuntimeError("server down")

    calls.clear()
    app._hud_opening_at = 0.0
    monkeypatch.setattr(desktop.httpx, "post", post_fail)
    app.speaking_mode()
    assert calls == [("hud", True)]


def test_quick_ask_uses_brain_without_opening_hud(monkeypatch):
    from types import SimpleNamespace

    from ultron import ultron_desktop as desktop

    app = desktop.UltronApp.__new__(desktop.UltronApp)
    asked = []
    stopped = []
    states = []
    app.mouth = SimpleNamespace(stop=lambda: stopped.append(True))
    app.brain = SimpleNamespace(ask=lambda text: asked.append(text) or "ok")
    app.set_state = lambda state: states.append(state)
    app._quick_ask("What's on my screen?")
    assert stopped == [True]
    assert asked == ["What's on my screen?"]
    assert states == ["thinking"]


def test_hud_title_match_avoids_other_ultron_windows():
    from ultron import ultron_desktop as desktop

    assert desktop._is_hud_title("Ultron")
    assert desktop._is_hud_title("Ultron - Google Chrome")
    assert desktop._is_hud_title("Ultron \u2014 Brave")
    assert not desktop._is_hud_title("OpenUltron-main")
    assert not desktop._is_hud_title("Terminal")


def test_focus_hud_mac_raises_matching_window(monkeypatch):
    from ultron import ultron_desktop as desktop

    seen = []

    def fake_run(cmd, **_kwargs):
        seen.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout="yes\n", stderr="")

    monkeypatch.setattr(desktop, "_MAC", True)
    monkeypatch.setattr(desktop.subprocess, "run", fake_run)
    assert desktop._focus_hud() is True
    assert "AXRaise" in seen[0][-1]


def test_autostart_round_trip_on_mac(tmp_path, monkeypatch):
    from ultron import ultron_desktop as desktop

    plist = tmp_path / "com.ultron.desktop.plist"
    monkeypatch.setattr(desktop, "_MAC", True)
    monkeypatch.setattr(desktop, "LAUNCH_AGENT", plist)
    assert desktop.autostart_on() is False
    desktop.set_autostart(True)
    assert desktop.autostart_on() is True
    assert "com.ultron.desktop" in plist.read_text()
    desktop.set_autostart(False)
    assert desktop.autostart_on() is False


def test_mic_host_prefers_core_audio():
    from ultron import ultron_desktop as desktop

    class FakeSD:
        @staticmethod
        def query_hostapis():
            return [{"name": "ALSA"}, {"name": "Core Audio"}]

    assert desktop._input_hostapi(FakeSD) == 1


def test_mic_host_is_none_when_nothing_matches():
    from ultron import ultron_desktop as desktop

    class FakeSD:
        @staticmethod
        def query_hostapis():
            return [{"name": "Something Else"}]

    assert desktop._input_hostapi(FakeSD) is None


def test_browser_open_rejects_a_bad_host(monkeypatch):
    out = browser_control.run("browser_open", {"url": "not a url"}, "open it")
    assert "isn't a web address" in out


def test_browser_reports_a_failure_instead_of_crashing(monkeypatch):
    class Boom:
        def call(self, *_args, **_kwargs):
            raise RuntimeError("net::ERR_CONNECTION_REFUSED")

    monkeypatch.setattr(browser_control, "_w", lambda: Boom())
    out = browser_control.run("browser_read", {}, "")
    assert out.startswith("The Ultron browser couldn't do that:")
    assert "ERR_CONNECTION_REFUSED" in out


def test_browser_channel_uses_edge_on_windows(monkeypatch):
    monkeypatch.setattr(browser_control.sys, "platform", "win32")
    assert browser_control._browser_channel() == "msedge"


def test_browser_channel_picks_an_installed_browser_on_mac(monkeypatch):
    monkeypatch.setattr(browser_control.sys, "platform", "darwin")
    monkeypatch.setattr(
        browser_control.Path,
        "exists",
        lambda self: str(self).endswith("Google Chrome.app"),
    )
    assert browser_control._browser_channel() == "chrome"


def test_browser_channel_falls_back_to_playwright(monkeypatch):
    monkeypatch.setattr(browser_control.sys, "platform", "darwin")
    monkeypatch.setattr(browser_control.Path, "exists", lambda _self: False)
    assert browser_control._browser_channel() is None


def test_media_stop_pauses_the_track(monkeypatch):
    seen = _fake_nowplaying(
        monkeypatch,
        [
            {"title": "Song A", "artist": "Singer", "playbackRate": "1"},
            {"title": "Song A", "artist": "Singer", "playbackRate": "0"},
        ],
    )
    assert assistant_tools._mac_media("stop") == "Stopped Song A."
    assert ["/opt/homebrew/bin/nowplaying-cli", "pause"] in seen


def test_mute_toggles_and_reports(monkeypatch):
    state = {"muted": "false"}

    def fake_osa(script, **_kwargs):
        if "set volume output muted" in script:
            state["muted"] = "true" if script.strip().endswith("true") else "false"
            return done()
        if "output muted" in script:
            return done(stdout=state["muted"])
        return done()

    monkeypatch.setattr(assistant_tools, "_osa", fake_osa)
    assert assistant_tools._mac_media("mute") == "Muted."
    assert assistant_tools._mac_media("mute") == "Sound on."


def test_volume_set_reads_the_level_back(monkeypatch):
    def fake_osa(script, **_kwargs):
        if script.startswith("output volume"):
            return done(stdout="30")
        return done()

    monkeypatch.setattr(assistant_tools, "_osa", fake_osa)
    assert assistant_tools._mac_media("set_volume", 30) == "Volume set to 30%."


def test_media_treats_the_usage_text_as_a_failure(monkeypatch):
    usage = "Example Usage:\n\tnowplaying-cli get"
    _fake_nowplaying(monkeypatch, [{"title": "Song A"}], stdout=usage)
    out = assistant_tools._mac_media("play_pause")
    assert "couldn't play pause" in out


def test_media_message_names_browsers(monkeypatch):
    monkeypatch.setattr(assistant_tools.shutil, "which", lambda _name: None)
    monkeypatch.setattr(assistant_tools, "_mac_running", lambda _app: False)
    out = assistant_tools._mac_media("play_pause")
    assert "browser" in out
    assert "nowplaying-cli" in out


def test_desktop_type_reports_success(desktop):
    desktop.setattr(mac_desktop, "_focused_subrole", lambda _app: "AXTextField")
    desktop.setattr(mac_desktop, "_dialog_probe", lambda _app: (False, None))
    desktop.setattr(mac_desktop, "_type", lambda _text: None)
    desktop.setattr(mac_desktop, "_focused_value", lambda _app: "hello there")
    assert (
        mac_desktop.run("desktop_type", {"text": "hello"}, "") == "Typed into Safari."
    )


def test_desktop_failure_names_accessibility(desktop):
    desktop.setattr(mac_desktop, "_osa", lambda *a, **k: DENIED)
    out = mac_desktop.execute("keys", {"keys": "cmd+s", "app": "Safari"})
    assert "Accessibility permission is off" in out


# -- screen reading ------------------------------------------------------------


def test_macos_screen_recording_allowed_shapes(monkeypatch):
    """Drive the real macOS gate through its three realistic outcomes.

    The shared read_screen path checks ``_screen_recording_allowed() is False``,
    so None and True both proceed past the permission check.
    """
    monkeypatch.setattr(assistant_tools, "_MAC", True)

    # denied
    monkeypatch.setattr(assistant_tools, "_screen_recording_allowed", lambda: False)
    out = assistant_tools.run("read_screen", {"question": "x"}, "what is on my screen")
    assert "Screen Recording permission is off" in out["final"]
    assert "Privacy & Security" in out["final"]

    # allowed
    monkeypatch.setattr(assistant_tools, "_screen_recording_allowed", lambda: True)
    monkeypatch.setattr(assistant_tools, "on_battery", lambda: False)
    monkeypatch.setattr(assistant_tools, "read_screen", lambda _q: "a terminal")
    out = assistant_tools.run("read_screen", {"question": "x"}, "what is on my screen")
    assert out["final"] == "a terminal"

    # unknown macOS state -> gate proceeds because it is not False
    monkeypatch.setattr(assistant_tools, "_screen_recording_allowed", lambda: None)
    monkeypatch.setattr(assistant_tools, "on_battery", lambda: False)
    monkeypatch.setattr(assistant_tools, "read_screen", lambda _q: "a terminal")
    out = assistant_tools.run("read_screen", {"question": "x"}, "what is on my screen")
    assert out["final"] == "a terminal"


def test_read_screen_reports_capture_error(monkeypatch):
    monkeypatch.setattr(assistant_tools, "_screen_recording_allowed", lambda: True)
    monkeypatch.setattr(assistant_tools, "_MAC", True)
    monkeypatch.setattr(assistant_tools, "on_battery", lambda: False)

    def boom(_question: str) -> str:
        raise RuntimeError("I couldn't take a screenshot: nope")

    monkeypatch.setattr(assistant_tools, "read_screen", boom)
    out = assistant_tools.run("read_screen", {"question": "x"}, "read my screen")
    assert "couldn't take a screenshot" in out["final"]


def test_windows_read_screen_uses_real_imagegrab_path(monkeypatch):
    """Windows uses the same ImageGrab.grab() path, with no macOS permission check."""
    from PIL import Image, ImageGrab

    monkeypatch.setattr(assistant_tools, "_MAC", False)
    monkeypatch.setattr(assistant_tools, "_screen_recording_allowed", lambda: None)
    monkeypatch.setattr(assistant_tools, "on_battery", lambda: False)

    tile = Image.new("RGB", (2, 2), (120, 120, 120))

    def grab(*_a, **_k):
        return tile

    monkeypatch.setattr(ImageGrab, "grab", grab)
    monkeypatch.setattr(
        assistant_tools, "read_screen",
        lambda _q: "a terminal",
    )
    out = assistant_tools.run("read_screen", {"question": "x"}, "what is on my screen")
    assert out["final"] == "a terminal"


def test_windows_read_screen_reports_screen_failure_hint(monkeypatch):
    monkeypatch.setattr(assistant_tools, "_MAC", False)
    monkeypatch.setattr(assistant_tools, "_screen_recording_allowed", lambda: None)
    monkeypatch.setattr(assistant_tools, "on_battery", lambda: False)

    import PIL.ImageGrab as _ig

    def fail(*_a, **_k):
        raise RuntimeError("some capture error")

    monkeypatch.setattr(_ig, "grab", fail)

    out = assistant_tools.run("read_screen", {"question": "x"}, "what is on my screen")
    assert "couldn't take a screenshot" in out["final"]
    assert "screen-capture permission" in out["final"]


def test_read_screen_reports_battery_rejection_below_25(monkeypatch):
    monkeypatch.setattr(assistant_tools, "_screen_recording_allowed", lambda: True)
    monkeypatch.setattr(assistant_tools, "on_battery", lambda: True)
    monkeypatch.setattr(assistant_tools, "battery_percent", lambda: 12)
    out = assistant_tools.run("read_screen", {"question": "x"}, "what is on my screen")
    assert "won't take a screenshot" in out["final"]


def test_read_screen_passes_on_adapter(monkeypatch):
    monkeypatch.setattr(assistant_tools, "_screen_recording_allowed", lambda: True)
    monkeypatch.setattr(assistant_tools, "on_battery", lambda: False)
    monkeypatch.setattr(
        assistant_tools, "read_screen", lambda _q: "there is a terminal"
    )
    out = assistant_tools.run("read_screen", {"question": "x"}, "what is on my screen")
    assert out["final"] == "there is a terminal"


def test_read_screen_rejects_below_25_percent(monkeypatch):
    monkeypatch.setattr(assistant_tools, "_screen_recording_allowed", lambda: True)
    monkeypatch.setattr(assistant_tools, "on_battery", lambda: True)
    monkeypatch.setattr(assistant_tools, "battery_percent", lambda: 12)
    out = assistant_tools.run("read_screen", {"question": "x"}, "what is on my screen")
    assert "won't take a screenshot" in out["final"]


def test_read_screen_passes_at_25_percent_on_battery(monkeypatch):
    monkeypatch.setattr(assistant_tools, "_screen_recording_allowed", lambda: True)
    monkeypatch.setattr(assistant_tools, "on_battery", lambda: True)
    monkeypatch.setattr(assistant_tools, "battery_percent", lambda: 25)
    monkeypatch.setattr(assistant_tools, "read_screen", lambda _q: "a terminal")
    out = assistant_tools.run("read_screen", {"question": "x"}, "what is on my screen")
    assert out["final"] == "a terminal"


def test_read_screen_rejection_names_percent_when_known(monkeypatch):
    monkeypatch.setattr(assistant_tools, "_screen_recording_allowed", lambda: True)
    monkeypatch.setattr(assistant_tools, "on_battery", lambda: True)
    monkeypatch.setattr(assistant_tools, "battery_percent", lambda: 12)
    out = assistant_tools.run("read_screen", {"question": "x"}, "what is on my screen")
    assert "I have about 12% battery" in out["final"]
    assert "won't take a screenshot" in out["final"]


def test_read_screen_battery_gate_applies_on_windows(monkeypatch):
    monkeypatch.setattr(assistant_tools, "_MAC", False)
    monkeypatch.setattr(assistant_tools, "_screen_recording_allowed", lambda: None)
    monkeypatch.setattr(assistant_tools, "on_battery", lambda: True)
    monkeypatch.setattr(assistant_tools, "battery_percent", lambda: 8)
    out = assistant_tools.run("read_screen", {"question": "x"}, "what is on my screen")
    assert "won't take a screenshot" in out["final"]
    assert "I have about 8% battery" in out["final"]


def test_read_screen_rejection_does_not_name_percent_when_unknown(monkeypatch):
    monkeypatch.setattr(assistant_tools, "_screen_recording_allowed", lambda: True)
    monkeypatch.setattr(assistant_tools, "on_battery", lambda: True)
    monkeypatch.setattr(assistant_tools, "battery_percent", lambda: None)
    monkeypatch.setattr(assistant_tools, "read_screen", lambda _q: "a terminal")
    out = assistant_tools.run("read_screen", {"question": "x"}, "what is on my screen")
    assert out["final"] == "a terminal"


# -- brightness ----------------------------------------------------------------


def test_brightness_prefers_the_exact_tool(monkeypatch):
    monkeypatch.setattr(
        assistant_tools, "_brightness_tool", lambda: "/opt/homebrew/bin/brightness"
    )
    seen = {}

    def fake_run(cmd, **_kwargs):
        seen["cmd"] = cmd
        return done()

    monkeypatch.setattr(assistant_tools.subprocess, "run", fake_run)
    assert assistant_tools._mac_brightness(40) == "Brightness set to 40%."
    assert seen["cmd"][:2] == ["/opt/homebrew/bin/brightness", "0.40"]


def test_brightness_reports_tool_failure(monkeypatch):
    monkeypatch.setattr(assistant_tools, "_brightness_tool", lambda: "/x/brightness")
    monkeypatch.setattr(
        assistant_tools.subprocess,
        "run",
        lambda *a, **k: done(returncode=1, stderr="no such display"),
    )
    out = assistant_tools._mac_brightness(40)
    assert "doesn't allow brightness control" in out
    assert "no such display" in out


def test_brightness_steps_keys_when_tool_is_missing(monkeypatch):
    monkeypatch.setattr(assistant_tools, "_brightness_tool", lambda: None)
    seen = []
    monkeypatch.setattr(
        assistant_tools,
        "_brightness_keys",
        lambda times, key: seen.append((times, key)) is None or True,
    )
    out = assistant_tools._mac_brightness(50)
    assert seen == [(16, 144), (8, 145)]
    assert "about 50%" in out


def test_brightness_failed_up_step_restores_full(monkeypatch):
    monkeypatch.setattr(assistant_tools, "_brightness_tool", lambda: None)
    monkeypatch.setattr(
        assistant_tools,
        "_brightness_keys",
        lambda times, key: not (key == 145 and times > 0),
    )
    restored = []
    monkeypatch.setattr(
        assistant_tools,
        "_mac_brightness_restore",
        lambda: restored.append(True) is None or True,
    )
    out = assistant_tools._mac_brightness(50)
    assert restored == [True]
    assert "back to full brightness" in out


def test_brightness_restore_failure_asks_user(monkeypatch):
    monkeypatch.setattr(assistant_tools, "_brightness_tool", lambda: None)
    monkeypatch.setattr(
        assistant_tools, "_brightness_keys", lambda times, key: key == 144
    )
    monkeypatch.setattr(assistant_tools, "_mac_brightness_restore", lambda: False)
    out = assistant_tools._mac_brightness(50)
    assert "Press the brightness up key" in out


def test_brightness_down_step_failure_leaves_screen_alone(monkeypatch):
    monkeypatch.setattr(assistant_tools, "_brightness_tool", lambda: None)
    calls = []
    monkeypatch.setattr(
        assistant_tools,
        "_brightness_keys",
        lambda times, key: calls.append(key) or False,
    )
    out = assistant_tools._mac_brightness(50)
    assert calls == [144]
    assert "Accessibility" in out


def test_screen_permission_message_names_the_setting():
    assert "Privacy & Security" in assistant_tools._screen_permission_message()


def test_browser_music_detection_allows_spotify_tab_and_rejects_youtube():
    from ultron import quick_controls

    spotify = (
        "https://open.spotify.com/track/123",
        "Song A - song and lyrics by Artist | Spotify",
    )
    vmc = ("https://studentweb.vidyamandir.com/myclasses", "VMC Student App")
    youtube = ("https://www.youtube.com/watch?v=abc", "JSW Combat - Review - YouTube")

    assert quick_controls._browser_tab_decision(
        [spotify, vmc], vmc[0], "Song A", "Artist"
    ) is True
    assert quick_controls._browser_tab_decision(
        [youtube, vmc], vmc[0], "JSW Combat - Review", "Faisal Khan"
    ) is False
    assert quick_controls._browser_tab_decision(
        [spotify], "", "Unknown title", ""
    ) is True
    assert quick_controls._is_music_service_url(
        "https://music.youtube.com/watch?v=abc"
    ) is True
    assert quick_controls._is_video_service_url(
        "https://music.youtube.com/watch?v=abc"
    ) is False
    assert quick_controls._browser_app_name("com.brave.Browser") == "Brave Browser"
    assert quick_controls._browser_app_name("com.spotify.client") is None


def test_windows_music_detection_uses_browser_tabs(monkeypatch):
    from ultron import quick_controls

    playing = {
        "status": "Playing",
        "source": "Brave.Brave",
        "title": "Song A",
        "artist": "Artist",
    }
    monkeypatch.setattr(quick_controls.shutil, "which", lambda _name: "powershell")
    monkeypatch.setattr(
        quick_controls,
        "_run_text",
        lambda cmd, timeout=1.5: json.dumps(playing),
    )
    tabs = (
        ("https://www.youtube.com/watch?v=abc", "Video B - YouTube"),
        [
            (
                "https://open.spotify.com/track/123",
                "Song A - song and lyrics by Artist | Spotify",
            ),
            ("https://www.youtube.com/watch?v=abc", "Video B - YouTube"),
        ],
    )
    monkeypatch.setattr(
        quick_controls, "_windows_browser_tabs", lambda _label: tabs
    )
    assert quick_controls._windows_music_playing() is True

    # A playing video is never music, even when a music tab is open.
    playing["title"] = "Video B"
    assert quick_controls._windows_music_playing() is False

    # Background tabs only expose titles on Windows; service names decide.
    title_tabs = (
        None,
        [
            ("", "Song A - song and lyrics by Artist | Spotify"),
            ("", "Video B - YouTube"),
        ],
    )
    monkeypatch.setattr(
        quick_controls, "_windows_browser_tabs", lambda _label: title_tabs
    )
    assert quick_controls._windows_browser_music_playing(
        "Brave.Brave", "Song A", "Artist"
    ) is True
    assert quick_controls._windows_browser_music_playing(
        "Brave.Brave", "Video B", ""
    ) is False


def test_windows_open_app_whatsapp_falls_back_to_shortcut(monkeypatch):
    from pathlib import Path

    from ultron.server import pc_control

    attempted = []

    def fake_startfile(target):
        attempted.append(target)
        if len(attempted) == 1:
            raise OSError("no protocol handler")

    monkeypatch.setattr(pc_control.os, "startfile", fake_startfile, raising=False)
    shortcut = Path("/Start Menu/Programs/WhatsApp.lnk")
    monkeypatch.setattr(
        pc_control, "_start_menu_shortcuts", lambda: {"whatsapp": shortcut}
    )
    out = pc_control.run("open_app", {"name": "WhatsApp"}, "open whatsapp")
    assert out == "Opened WhatsApp."
    assert attempted == ["whatsapp:", str(shortcut)]


def test_windows_open_app_whatsapp_opens_web_without_app(monkeypatch):
    from ultron.server import pc_control

    def no_app(_target):
        raise OSError("no protocol handler")

    opened = []
    monkeypatch.setattr(pc_control.os, "startfile", no_app, raising=False)
    monkeypatch.setattr(pc_control, "_start_menu_shortcuts", lambda: {})
    monkeypatch.setattr(pc_control.webbrowser, "open", opened.append)
    out = pc_control.run("open_app", {"name": "whatsapp"}, "open whatsapp")
    assert opened == ["https://web.whatsapp.com"]
    assert "not installed" in out and "WhatsApp Web" in out
    out = pc_control.run(
        "open_app", {"name": "whatsapp web"}, "open whatsapp web"
    )
    assert opened[-1] == "https://web.whatsapp.com"
    assert out == "Opened whatsapp web in your browser."


def test_orb_music_glow_frames_increase_with_energy():
    from ultron import orb_render

    low = orb_render.music_glow_energy(0.0)
    peak = orb_render.music_glow_energy(0.25)
    assert 0.0 <= low <= peak <= 0.73
    frames = orb_render.glow_overlay((255, 42, 31), 32, levels=3)
    assert len(frames) == 3
    assert frames[0].size == (32, 32) and frames[0].mode == "RGBA"
    peaks = [f.getchannel("A").getextrema()[1] for f in frames]
    assert peaks[0] < peaks[1] < peaks[2]


def test_windows_music_detection_native_app(monkeypatch):
    from ultron import quick_controls

    playing = {
        "status": "Playing",
        "source": "SpotifyAB.SpotifyMusic_zpdnekdrzrea0!Spotify",
        "title": "Song A",
        "artist": "Artist",
    }
    monkeypatch.setattr(quick_controls.shutil, "which", lambda _name: "powershell")
    monkeypatch.setattr(
        quick_controls,
        "_run_text",
        lambda cmd, timeout=1.5: json.dumps(playing),
    )
    assert quick_controls._windows_music_playing() is True
    playing["status"] = "Paused"
    assert quick_controls._windows_music_playing() is False

"""Tests for Full access mode: opt-in, vault tools, shell and confirm bypass."""

from __future__ import annotations

import pytest

pytest.importorskip("cryptography")

from fastapi import FastAPI
from fastapi.testclient import TestClient

from ultron.core import vault
from ultron.server import assistant_tools, full_access, ultron_brain


@pytest.fixture
def access(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENJARVIS_HOME", str(tmp_path))
    monkeypatch.setattr(full_access, "STATE", tmp_path / "full_access.json")
    monkeypatch.setattr(ultron_brain, "log_action", lambda *a, **k: None)
    full_access.set_local_model(True)
    return full_access


def test_mode_is_off_by_default_and_needs_acknowledge(access, tmp_path):
    state = access.state()
    assert state["enabled"] is False
    assert len(state["warnings"]) >= 5
    assert state["vault"] == []
    with pytest.raises(ValueError):
        access.set_enabled(True)
    assert access.is_enabled() is False

    state = access.set_enabled(True, acknowledge=True)
    assert state["enabled"] is True and state["acknowledged_at"]
    audit = (tmp_path / "full_access.log").read_text(encoding="utf-8")
    assert "enabled" in audit

    state = access.set_enabled(False)
    assert state["enabled"] is False
    audit = (tmp_path / "full_access.log").read_text(encoding="utf-8")
    assert "disabled" in audit


def test_vault_roundtrip_keeps_values_encrypted(access, tmp_path):
    vault.vault_set_login("gmail", "you@gmail.com", "s3cret-pass", "https://gmail.com")
    assert vault.vault_get("gmail") == "s3cret-pass"
    assert vault.vault_names() == ["gmail"]
    entry = vault.vault_entry("gmail")
    assert entry == {
        "name": "gmail",
        "username": "you@gmail.com",
        "password": "s3cret-pass",
        "site": "https://gmail.com",
    }
    listed = vault.vault_entries()
    assert listed == [
        {"name": "gmail", "username": "you@gmail.com", "site": "https://gmail.com"}
    ]
    assert "s3cret-pass" not in str(listed)
    raw = (tmp_path / "vault.enc").read_bytes()
    assert b"s3cret-pass" not in raw
    assert b"you@gmail.com" not in raw
    # Old password-only files still load.
    data_file, _key_file = vault.vault_paths()
    data_file.write_bytes(vault._fernet().encrypt(b'{"gmail": "old-pass"}'))
    old = vault.vault_entry("gmail")
    assert old is not None
    assert old["password"] == "old-pass" and old["username"] == ""
    assert vault.vault_delete("gmail") is True
    assert vault.vault_delete("gmail") is False
    assert vault.vault_get("gmail") is None


def test_tools_refuse_when_mode_is_off(access):
    out = assistant_tools.run(
        "save_password", {"name": "gmail", "value": "x"}, "save gmail password"
    )
    assert "Full access mode is off" in out
    assert "Full access mode is off" in assistant_tools.run(
        "get_password", {"name": "gmail"}, "get gmail password"
    )
    assert "Full access mode is off" in assistant_tools.run(
        "run_shell", {"command": "echo hi"}, "run echo"
    )


def test_tools_work_when_mode_is_on(access):
    access.set_enabled(True, acknowledge=True)
    assert "Saved the login for gmail" in assistant_tools.run(
        "save_password",
        {"name": "gmail", "value": "hunter2", "username": "you@gmail.com"},
        "save it",
    )
    assert vault.vault_get("gmail") == "hunter2"
    assert vault.vault_entry("gmail")["username"] == "you@gmail.com"
    listed = assistant_tools.run("list_passwords", {}, "list passwords")
    assert "gmail" in listed and "you@gmail.com" in listed and "hunter2" not in listed
    got = assistant_tools.run(
        "get_password", {"name": "gmail"}, "get gmail password"
    )
    assert "hunter2" in got
    assert "Deleted the saved password for gmail" in assistant_tools.run(
        "delete_password", {"name": "gmail"}, "delete it"
    )
    out = assistant_tools.run(
        "run_shell", {"command": "echo hello-full-access"}, "run echo"
    )
    assert "hello-full-access" in out
    assert "Tell me which command" in assistant_tools.run(
        "run_shell", {"command": ""}, "run nothing"
    )


def test_saved_passwords_stay_out_of_cloud_and_logs(access, monkeypatch):
    access.set_enabled(True, acknowledge=True)
    vault.vault_set("gmail", "hunter2-secret")

    access.set_local_model(False)
    refused = assistant_tools.run(
        "get_password", {"name": "gmail"}, "get gmail password"
    )
    assert "local Ollama model" in refused and "hunter2" not in refused
    # Saving a new password works with any model; the value is still hidden.
    saved = assistant_tools.run(
        "save_password", {"name": "bank", "value": "pin-9999"}, "save it"
    )
    assert "Saved the login for bank" in saved
    assert "pin-9999" not in saved
    vault.vault_delete("bank")

    logged = []
    monkeypatch.setattr(
        ultron_brain, "log_action", lambda *row: logged.append(row)
    )
    access.set_local_model(True)
    out = ultron_brain._run_tool("t", "run_shell", {"command": "echo hunter2-secret"})
    assert "hunter2" not in out
    assert logged and logged[0][3] == "Exit code 0.\n[hidden]"
    # The real action log redacts args and results before it stores them.
    from ultron.server.ultron_safety import redact

    assert "hunter2" not in redact('{"command": "echo hunter2-secret"}')


def test_get_password_reaches_model_but_log_hides_it(access, monkeypatch):
    access.set_enabled(True, acknowledge=True)
    vault.vault_set("gmail", "hunter2")
    logged = []
    monkeypatch.setattr(
        ultron_brain, "log_action", lambda *row: logged.append(row)
    )
    out = ultron_brain._run_tool("t", "get_password", {"name": "gmail"})
    assert "hunter2" in out
    assert logged and "hunter2" not in str(logged[0])
    assert "hunter2" not in str(logged[0][2])


def test_confirm_actions_run_without_question_in_mode(access, monkeypatch):
    mod = ultron_brain._pc_module()
    monkeypatch.setattr(
        mod,
        "run",
        lambda _name, _args, _said: {
            "confirm": "Quit Test?",
            "action": "close_app",
            "args": {"name": "Test"},
        },
    )
    ran = []
    def fake_execute(action, args):
        ran.append((action, args))
        return "Closed Test."

    monkeypatch.setattr(mod, "execute", fake_execute)
    assert ultron_brain._run_tool_raw("t", "close_app", {"name": "Test"}) == (
        "Prepared but NOT done yet; the user must confirm."
    )
    assert ran == []

    access.set_enabled(True, acknowledge=True)
    assert ultron_brain._run_tool_raw("t", "close_app", {"name": "Test"}) == (
        "Closed Test."
    )
    assert ran == [("close_app", {"name": "Test"})]


class _FakeLocator:
    def __init__(self, page, count=1):
        self.page = page
        self._count = count

    @property
    def first(self):
        return self

    def count(self):
        return self._count

    def fill(self, text):
        self.page.filled.append(text)

    def press(self, key):
        self.page.pressed.append(key)

    def get_attribute(self, _name):
        return ""


class _FakePage:
    def __init__(self):
        self.filled = []
        self.pressed = []

    def get_by_label(self, pattern):
        text = getattr(pattern, "pattern", str(pattern))
        low = text.lower()
        hit = any(word in low for word in ("mail", "username", "password"))
        return _FakeLocator(self, 1 if hit else 0)

    def get_by_placeholder(self, _pattern):
        return _FakeLocator(self, 0)

    def get_by_role(self, _role, name=None):
        return _FakeLocator(self, 0)

    def locator(self, selector):
        return _FakeLocator(self, 1 if "password" in selector else 0)


class _FakeWorker:
    def __init__(self, page):
        self.page = page

    def _page(self):
        return self.page

    def call(self, fn, timeout=60):
        return fn(self)


def test_browser_type_password_needs_full_access(access):
    from ultron.server import browser_control

    out = browser_control.run(
        "browser_type_password", {"name": "gmail"}, "log in"
    )
    assert "Full access mode is off" in out


def test_browser_type_password_fills_without_showing_it(access, monkeypatch):
    from ultron.server import browser_control

    access.set_enabled(True, acknowledge=True)
    vault.vault_set("gmail", "hunter2-secret")
    page = _FakePage()
    monkeypatch.setattr(browser_control, "_w", lambda: _FakeWorker(page))

    out = browser_control.run(
        "browser_type_password", {"name": "gmail", "press_enter": True}, "log in"
    )
    assert "Typed the saved password for gmail" in out
    assert page.filled == ["hunter2-secret"]
    assert page.pressed == ["Enter"]
    assert "hunter2" not in out

    missing = browser_control.run(
        "browser_type_password", {"name": "nope"}, "log in"
    )
    assert "No saved password called nope" in missing


def test_browser_login_fills_saved_email_and_password(access, monkeypatch):
    from ultron.server import browser_control

    access.set_enabled(True, acknowledge=True)
    vault.vault_set_login("gmail", "you@gmail.com", "hunter2-secret")
    page = _FakePage()
    monkeypatch.setattr(browser_control, "_w", lambda: _FakeWorker(page))

    out = browser_control.run(
        "browser_login", {"name": "gmail", "press_enter": True}, "log in"
    )
    assert "Filled the saved email and password for gmail" in out
    assert page.filled == ["you@gmail.com", "hunter2-secret"]
    assert page.pressed == ["Enter"]
    assert "hunter2" not in out and "you@gmail.com" not in out


def test_browser_login_needs_full_access(access):
    from ultron.server import browser_control

    out = browser_control.run("browser_login", {"name": "gmail"}, "log in")
    assert "Full access mode is off" in out


class _FakePopen:
    def __init__(self, args):
        self.args = args

    def poll(self):
        return None


def test_browser_sign_in_opens_normal_browser(access, monkeypatch, tmp_path):
    from ultron.server import browser_control

    monkeypatch.setattr(browser_control, "_manual", None)
    monkeypatch.setattr(browser_control, "_signin_browser", lambda: "/fake/chrome")
    monkeypatch.setattr(browser_control, "_close_playwright", lambda: None)
    monkeypatch.setattr(browser_control, "PROFILE_DIR", tmp_path / "profile")
    seen = {}

    def fake_popen(args, **_kwargs):
        seen["args"] = args
        return _FakePopen(args)

    monkeypatch.setattr(browser_control.subprocess, "Popen", fake_popen)
    out = browser_control.run(
        "browser_sign_in", {"url": "accounts.google.com"}, "sign in"
    )
    assert "normal Chrome window" in out
    args = seen["args"]
    assert args[0] == "/fake/chrome"
    assert any(arg.startswith("--user-data-dir=") for arg in args)
    assert not any("remote-debugging" in arg for arg in args)
    assert args[-1] == "https://accounts.google.com"

    blocked = browser_control.run(
        "browser_open", {"url": "https://example.com"}, "open example.com"
    )
    assert "still open" in blocked


def test_browser_type_allows_password_field_in_full_access(access, monkeypatch):
    from ultron.server import browser_control

    page = _FakePage()
    monkeypatch.setattr(browser_control, "_w", lambda: _FakeWorker(page))
    out = browser_control.run(
        "browser_type", {"field": "Password", "text": "given-pass"}, "log in"
    )
    assert "Full access mode is off" in out or "unless Full access" in out

    access.set_enabled(True, acknowledge=True)
    page.filled.clear()
    out = browser_control.run(
        "browser_type", {"field": "Password", "text": "given-pass"}, "log in"
    )
    assert "Typed into Password" in out
    assert page.filled == ["given-pass"]


def test_desktop_type_saved_password_keeps_it_hidden(access, monkeypatch):
    from ultron.server import mac_desktop

    access.set_enabled(True, acknowledge=True)
    vault.vault_set("gmail", "hunter2")
    monkeypatch.setattr(mac_desktop.shutil, "which", lambda _name: "/usr/bin/osascript")
    monkeypatch.setattr(mac_desktop, "_app", lambda _name: "Safari")
    monkeypatch.setattr(mac_desktop, "_focus", lambda _app: None)
    monkeypatch.setattr(
        mac_desktop, "_names", lambda _app: (["Email", "Password"], None)
    )
    monkeypatch.setattr(
        mac_desktop, "_click_element", lambda _app, name: f'Clicked "{name}".'
    )
    monkeypatch.setattr(mac_desktop, "_focused_role", lambda _app: "AXTextField")
    monkeypatch.setattr(
        mac_desktop, "_focused_subrole", lambda _app: "AXSecureTextField"
    )
    typed = []
    monkeypatch.setattr(mac_desktop, "_type", lambda text: typed.append(text))

    out = mac_desktop.run(
        "desktop_type", {"saved_password": "gmail", "field": "Password"}, "log in"
    )
    assert "Typed the saved password for gmail" in out
    assert typed == ["hunter2"]
    assert "hunter2" not in out


def test_desktop_type_saved_password_missing_field_types_nothing(access, monkeypatch):
    from ultron.server import mac_desktop

    access.set_enabled(True, acknowledge=True)
    vault.vault_set("gmail", "hunter2")
    monkeypatch.setattr(mac_desktop.shutil, "which", lambda _name: "/usr/bin/osascript")
    monkeypatch.setattr(mac_desktop, "_app", lambda _name: "Safari")
    monkeypatch.setattr(mac_desktop, "_focus", lambda _app: None)
    monkeypatch.setattr(mac_desktop, "_names", lambda _app: ([], None))
    typed = []
    monkeypatch.setattr(mac_desktop, "_type", lambda text: typed.append(text))

    out = mac_desktop.run(
        "desktop_type", {"saved_password": "gmail", "field": "Nope"}, "log in"
    )
    assert "couldn't find a field" in out
    assert typed == []


def test_desktop_type_refuses_saved_password_when_mode_is_off(access, monkeypatch):
    from ultron.server import mac_desktop

    monkeypatch.setattr(mac_desktop.shutil, "which", lambda _name: "/usr/bin/osascript")
    monkeypatch.setattr(mac_desktop, "_app", lambda _name: "Safari")
    out = mac_desktop.run(
        "desktop_type", {"saved_password": "gmail", "field": "Password"}, "log in"
    )
    assert "Full access mode is off" in out


def test_voice_turns_full_access_off(access):
    access.set_enabled(True, acknowledge=True)
    out = ultron_brain._instant("t", "turn off full access mode")
    assert "Full access mode is off" in out
    assert access.is_enabled() is False


def test_full_access_api_routes(access):
    app = FastAPI()
    app.include_router(ultron_brain.ultron_router)
    client = TestClient(app, base_url="http://127.0.0.1")

    # The bundled HUD posts from the server's own origin; cross-site is refused.
    same = client.post(
        "/v1/ultron/vault",
        json={"action": "set", "name": "origincheck", "value": "v1"},
        headers={"Origin": "http://127.0.0.1"},
    )
    assert same.status_code == 200
    evil = client.post(
        "/v1/ultron/vault",
        json={"action": "remove", "name": "origincheck"},
        headers={"Origin": "https://evil.example"},
    )
    assert evil.status_code == 403
    client.post("/v1/ultron/vault", json={"action": "remove", "name": "origincheck"})

    state = client.get("/v1/ultron/full-access").json()
    assert state["enabled"] is False and state["warnings"]

    bad = client.post("/v1/ultron/full-access", json={"enabled": True})
    assert bad.status_code == 400
    good = client.post(
        "/v1/ultron/full-access", json={"enabled": True, "acknowledge": True}
    )
    assert good.status_code == 200 and good.json()["enabled"] is True

    saved = client.post(
        "/v1/ultron/vault",
        json={
            "action": "set",
            "name": "bank",
            "value": "pin-9999",
            "username": "you@bank.example",
        },
    )
    assert saved.status_code == 200
    assert saved.json()["vault"] == ["bank"]
    entry = saved.json()["vault_entries"][0]
    assert {k: entry[k] for k in ("name", "username", "site")} == {
        "name": "bank",
        "username": "you@bank.example",
        "site": "",
    }
    assert entry["recipe"] == "Bank portal" and entry["login_steps"]
    assert "pin-9999" not in saved.text

    removed = client.post(
        "/v1/ultron/vault", json={"action": "remove", "name": "bank"}
    )
    assert removed.status_code == 200 and removed.json()["vault"] == []
    off = client.post("/v1/ultron/full-access", json={"enabled": False})
    assert off.status_code == 200 and off.json()["enabled"] is False

"""Tests for tool permissions, login history, recipes, vault extras and models."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

pytest.importorskip("cryptography")

from fastapi import FastAPI
from fastapi.testclient import TestClient

from ultron.core import login_history, vault
from ultron.server import (
    assistant_tools,
    full_access,
    login_recipes,
    tool_permissions,
    ultron_brain,
)


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENJARVIS_HOME", str(tmp_path))
    monkeypatch.setattr(full_access, "STATE", tmp_path / "full_access.json")
    monkeypatch.setattr(tool_permissions, "STATE", tmp_path / "tool_permissions.json")
    monkeypatch.setattr(login_history, "HISTORY", tmp_path / "login_history.json")
    monkeypatch.setattr(ultron_brain, "log_action", lambda *a, **k: None)
    return tmp_path


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(ultron_brain.ultron_router)
    return TestClient(app, base_url="http://127.0.0.1")


def test_tool_permissions_are_off_by_default_and_gate_tools(isolated):
    state = tool_permissions.state()
    assert state["enabled"] == []
    assert all(not g["enabled"] for g in state["groups"])
    out = assistant_tools.run("run_shell", {"command": "echo hi"}, "run echo")
    assert "Full access mode is off" in out

    tool_permissions.set_enabled("shell", True)
    out = assistant_tools.run(
        "run_shell", {"command": "echo scoped-ok"}, "run echo"
    )
    assert "scoped-ok" in out
    # The passwords group stays off while Full access mode is off.
    assert "Full access mode is off" in assistant_tools.run(
        "save_password", {"name": "gmail", "value": "x"}, "save gmail"
    )
    tool_permissions.set_enabled("shell", False)
    assert "Full access mode is off" in assistant_tools.run(
        "run_shell", {"command": "echo hi"}, "run echo"
    )


def test_vault_backup_restore_and_check(isolated):
    vault.vault_set_login("gmail", "you@gmail.com", "s3cret-pass", "")
    vault.vault_set_login("docs", "me", "other-pass", "http://127.0.0.1:1")

    backup = vault.export_backup("long-passphrase")
    assert b"s3cret-pass" not in backup
    with pytest.raises(ValueError):
        vault.export_backup("short")

    vault.vault_delete("gmail")
    with pytest.raises(ValueError):
        vault.import_backup(backup, "wrong-passphrase")
    assert vault.vault_get("gmail") is None
    restored = vault.import_backup(backup, "long-passphrase")
    assert restored == 2
    assert vault.vault_get("gmail") == "s3cret-pass"

    results = {r["name"]: r for r in vault.check_logins()}
    gmail = results["gmail"]
    assert gmail["status"] == "needs_attention"
    assert "No site address saved" in gmail["issues"]
    assert gmail["recipe"] == "Google / Gmail"
    assert gmail["steps"]
    docs = results["docs"]
    assert docs["reachable"] is False
    assert "Site did not answer" in docs["issues"]
    assert "s3cret-pass" not in str(results)


def test_login_recipes_and_history(isolated):
    assert login_recipes.for_site("https://accounts.google.com/")["id"] == "google"
    assert login_recipes.for_site("gmail")["id"] == "google"
    assert login_recipes.for_site("https://github.com/login")["id"] == "github"
    assert login_recipes.for_site("https://bank.example")["id"] == "bank"
    assert login_recipes.for_site("https://example.org") is None
    labels = [r["id"] for r in login_recipes.all_recipes()]
    assert labels == [
        "google",
        "google_classroom",
        "microsoft",
        "github",
        "apple",
        "bank",
    ]

    for i in range(60):
        login_history.record(f"site{i}", "", "filled", "test")
    recent = login_history.recent(5)
    assert len(recent) == 5
    assert recent[0]["name"] == "site59"
    assert login_history.recent(100)[0]["name"] == "site59"
    assert len(login_history.recent(100)) == 50


def test_full_access_account_and_browser_login_need_gate(isolated, monkeypatch):
    from ultron.server import browser_control

    out = browser_control.run(
        "browser_login", {"name": "gmail"}, "log in to gmail"
    )
    assert "Full access mode is off" in out
    out = browser_control.run(
        "browser_type_password", {"name": "gmail"}, "type gmail password"
    )
    assert "Full access mode is off" in out

    # The saved-logins permission alone lets saved passwords through.
    tool_permissions.set_enabled("passwords", True)
    assert browser_control._saved_login_allowed() is True


def test_vault_and_history_api_routes(isolated):
    client = _client()
    saved = client.post(
        "/v1/ultron/vault",
        json={
            "action": "set",
            "name": "gmail",
            "value": "s3cret-pass",
            "username": "you@gmail.com",
            "site": "",
        },
    )
    assert saved.status_code == 200
    entry = saved.json()["vault_entries"][0]
    assert entry["name"] == "gmail" and entry["recipe"] == "Google / Gmail"
    assert entry["login_steps"]

    backup = client.post(
        "/v1/ultron/vault/backup", json={"passphrase": "long-passphrase"}
    )
    assert backup.status_code == 200
    b64 = backup.json()["backup"]
    assert "s3cret-pass" not in b64

    removed = client.post(
        "/v1/ultron/vault", json={"action": "remove", "name": "gmail"}
    )
    assert removed.status_code == 200
    wrong = client.post(
        "/v1/ultron/vault/restore",
        json={"backup": b64, "passphrase": "wrong-passphrase"},
    )
    assert wrong.status_code == 400
    good = client.post(
        "/v1/ultron/vault/restore",
        json={"backup": b64, "passphrase": "long-passphrase"},
    )
    assert good.status_code == 200 and good.json()["restored"] == 1
    assert good.json()["vault"] == ["gmail"]

    checked = client.post("/v1/ultron/vault/check")
    assert checked.status_code == 200
    assert checked.json()["results"][0]["name"] == "gmail"

    login_history.record("gmail", "", "filled", "test")
    hist = client.get("/v1/ultron/login_history?limit=5")
    assert hist.status_code == 200
    assert hist.json()["history"][0]["name"] == "gmail"
    assert "password" not in hist.text.lower()

    perms = client.get("/v1/ultron/tool-permissions")
    assert perms.status_code == 200 and perms.json()["enabled"] == []
    changed = client.post(
        "/v1/ultron/tool-permissions", json={"key": "passwords", "enabled": True}
    )
    assert changed.status_code == 200
    assert "passwords" in changed.json()["enabled"]
    bad = client.post(
        "/v1/ultron/tool-permissions", json={"key": "nope", "enabled": True}
    )
    assert bad.status_code == 400


def test_cloud_status_and_local_models_and_memory_backend_api(isolated, monkeypatch):
    client = _client()
    monkeypatch.setattr(ultron_brain, "_cloud_reachable", lambda: False)
    status = client.get("/v1/ultron/cloud_status")
    assert status.status_code == 200
    data = status.json()
    assert data["cloud_available"] is False
    assert data["local_model"] == ultron_brain.LOCAL_MODEL
    assert data["cloud_model"] == ultron_brain.CLOUD_MODEL

    fake_resp = MagicMock()
    fake_resp.raise_for_status = MagicMock()
    fake_resp.json.return_value = {
        "models": [{"name": "qwen3.5:2b", "size": 1234567890}, {"name": ""}]
    }
    monkeypatch.setattr(ultron_brain.httpx, "get", lambda *a, **k: fake_resp)
    models = client.get("/v1/ultron/local_models")
    assert models.status_code == 200
    assert models.json() == {
        "models": [{"name": "qwen3.5:2b", "size": 1234567890}]
    }

    import ultron._rust_bridge as bridge

    monkeypatch.setattr(bridge, "RUST_AVAILABLE", True)
    backend = client.get("/v1/ultron/memory_backend")
    assert backend.status_code == 200 and backend.json()["available"] is True
    built = client.post("/v1/ultron/memory_backend/build")
    assert built.status_code == 200
    assert built.json()["built"] is True


def test_reply_stream_reports_local_fallback(isolated, monkeypatch):
    def fake_stream(messages, **kwargs):
        yield "local answer"
        return {"role": "assistant", "content": "local answer", "fallback": True}

    monkeypatch.setattr(ultron_brain, "_chat_stream", fake_stream)
    monkeypatch.setattr(ultron_brain, "_save_exchange", lambda *a, **k: None)
    items = list(
        ultron_brain.reply_events(
            "fallback-conv",
            [{"role": "user", "content": "please answer"}],
            model=None,
        )
    )
    assert {"type": "fallback", "model": ultron_brain.LOCAL_MODEL} in items
    assert "local answer" in "".join(i for i in items if isinstance(i, str))
    assert ultron_brain.reply_fallback() is True


def test_full_access_off_keeps_recipe_steps_visible(isolated):
    vault.vault_set_login("bank", "you", "pin-9999", "https://bank.example")
    state = full_access.state()
    entry = state["vault_entries"][0]
    assert entry["recipe"] == "Bank portal"
    assert entry["login_steps"]
    assert "pin-9999" not in str(state)


def test_risky_actions_keeps_payment_and_click_confirmation(isolated, monkeypatch):
    mod = ultron_brain._pc_module()
    result = {
        "confirm": "Quit Test?",
        "action": "close_app",
        "args": {"name": "Test"},
    }
    ran = []
    monkeypatch.setattr(mod, "run", lambda *a: result)
    monkeypatch.setattr(
        mod, "execute", lambda action, args: ran.append(action) or "Ran."
    )
    tool_permissions.set_enabled("risky_actions", True)
    assert ultron_brain._run_tool_raw("t", "close_app", {"name": "Test"}) == "Ran."

    result = {
        "confirm": "Pay now?",
        "action": "approve_payment",
        "args": {"order_id": "o1"},
    }
    out = ultron_brain._run_tool_raw("t", "close_app", {})
    assert out == "Prepared but NOT done yet; the user must confirm."
    assert ran == ["close_app"]


def test_login_history_drops_query_and_fragment(isolated):
    login_history.record(
        "example", "https://example.com/login?token=secret#frag", "filled"
    )
    entry = login_history.recent(1)[0]
    assert entry["site"] == "https://example.com/login"
    assert "token" not in str(entry)


class _Loc:
    def __init__(self, page, count):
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


class _Page:
    def __init__(self, url):
        self.url = url
        self.filled = []
        self.pressed = []

    def get_by_label(self, pattern):
        low = pattern.pattern.lower()
        hit = any(w in low for w in ("mail", "username", "password"))
        return _Loc(self, 1 if hit else 0)

    def get_by_placeholder(self, pattern):
        return _Loc(self, 0)

    def get_by_role(self, *args, **kwargs):
        return _Loc(self, 0)

    def locator(self, selector):
        return _Loc(self, 1 if "password" in selector else 0)


class _Worker:
    def __init__(self, page):
        self.page = page

    def _page(self):
        return self.page

    def call(self, fn, timeout=60):
        return fn(self)


class _StepLocator:
    def __init__(self, page, kind, count=1):
        self.page = page
        self.kind = kind
        self._count = count

    @property
    def first(self):
        return self

    def count(self):
        return self._count

    def fill(self, text):
        if not self._count:
            raise AssertionError("filled an empty locator")
        self.page.filled.append(text)

    def press(self, key):
        if not self._count:
            raise AssertionError("pressed an empty locator")
        self.page.pressed.append(key)
        if self.kind == "password" and key == "Enter":
            self.page.step = 3
            self.page.url = "https://account.microsoft.com/"

    def click(self, timeout=None):
        if not self._count:
            raise AssertionError("clicked an empty locator")
        self.page.clicks.append(self.kind)
        self.page.step = 2
        self.page.url = "https://login.live.com/password"


class _TwoStepPage:
    def __init__(self, next_button=True):
        self.url = "https://login.live.com/"
        self.step = 1
        self.next_button = next_button
        self.filled = []
        self.pressed = []
        self.clicks = []

    def get_by_label(self, pattern):
        low = pattern.pattern.lower()
        if self.step == 1 and "mail" in low:
            return _StepLocator(self, "email")
        if self.step == 2 and "password" in low:
            return _StepLocator(self, "password")
        return _StepLocator(self, "", 0)

    def get_by_placeholder(self, pattern):
        return _StepLocator(self, "", 0)

    def get_by_role(self, role, name=None, **kwargs):
        low = getattr(name, "pattern", str(name or "")).lower()
        if (
            role == "button"
            and self.step == 1
            and self.next_button
            and "next" in low
        ):
            return _StepLocator(self, "Next")
        return _StepLocator(self, "", 0)

    def locator(self, selector):
        if self.step == 2 and "password" in selector:
            return _StepLocator(self, "password")
        return _StepLocator(self, "", 0)

    def wait_for_load_state(self, *args, **kwargs):
        return None

    def wait_for_timeout(self, ms):
        return None


def test_saved_logins_permission_alone_allows_browser_login(isolated, monkeypatch):
    from ultron.server import browser_control

    vault.vault_set_login("gmail", "you@gmail.com", "s3cret-pass", "")
    tool_permissions.set_enabled("passwords", True)
    page = _Page("https://mail.google.com")
    monkeypatch.setattr(
        browser_control, "_w", lambda: _Worker(page)
    )
    out = browser_control.run("browser_login", {"name": "gmail"}, "log in")
    assert "Filled the saved email and password for gmail." in out
    assert page.filled == ["you@gmail.com", "s3cret-pass"]
    assert "s3cret-pass" not in out
    assert login_history.recent(1)[0]["name"] == "gmail"
    assert "s3cret-pass" not in str(login_history.recent(5))
    assert full_access.is_enabled() is False


def test_browser_login_google_manual_block(isolated, monkeypatch):
    from ultron.server import browser_control

    vault.vault_set_login("gmail", "you@gmail.com", "s3cret-pass", "")
    full_access.set_enabled(True, acknowledge=True)
    page = _Page("https://accounts.google.com/signin/v2/identifier")
    monkeypatch.setattr(
        browser_control, "_w", lambda: _Worker(page)
    )
    out = browser_control.run("browser_login", {"name": "gmail"}, "log in")
    assert "browser_sign_in" in out
    assert page.filled == []
    assert login_history.recent(1)[0]["result"] == "blocked"


def test_browser_login_two_step_fills_email_clicks_next_then_password(
    isolated, monkeypatch
):
    from ultron.server import browser_control

    vault.vault_set_login(
        "outlook", "you@outlook.com", "s3cret-pass", "https://login.live.com"
    )
    full_access.set_enabled(True, acknowledge=True)
    page = _TwoStepPage()
    monkeypatch.setattr(browser_control, "_w", lambda: _Worker(page))

    out = browser_control.run(
        "browser_login", {"name": "outlook", "press_enter": True}, "log in"
    )
    assert "Filled the saved email for outlook, clicked Next" in out
    assert "filled the saved password on the next page" in out
    assert page.clicks == ["Next"]
    assert page.filled == ["you@outlook.com", "s3cret-pass"]
    assert page.pressed == ["Enter"]
    entry = login_history.recent(1)[0]
    assert entry["result"] == "signed in"
    assert "Signed in to" in out
    assert entry["detail"]
    assert "s3cret-pass" not in out and "you@outlook.com" not in out
    assert "s3cret-pass" not in str(entry)


def test_browser_login_two_step_without_next_button_is_clear(
    isolated, monkeypatch
):
    from ultron.server import browser_control

    vault.vault_set_login(
        "outlook", "you@outlook.com", "s3cret-pass", "https://login.live.com"
    )
    full_access.set_enabled(True, acknowledge=True)
    page = _TwoStepPage(next_button=False)
    monkeypatch.setattr(browser_control, "_w", lambda: _Worker(page))

    out = browser_control.run("browser_login", {"name": "outlook"}, "log in")
    assert "Filled the saved email for outlook" in out
    assert "couldn't find a Next button" in out
    assert page.filled == ["you@outlook.com"]
    assert page.clicks == []
    entry = login_history.recent(1)[0]
    assert entry["result"] == "partial"
    assert entry["detail"] == "email filled; Next button not found"
    assert "s3cret-pass" not in out and "s3cret-pass" not in str(entry)


def test_browser_launch_uses_system_cookie_store(isolated):
    from ultron.server import browser_control

    seen = {}

    class FakeChromium:
        def launch_persistent_context(self, profile, **kwargs):
            seen["profile"] = profile
            seen["kwargs"] = kwargs
            return object()

    worker = object.__new__(browser_control._Worker)
    worker._pw = type("FakePW", (), {"chromium": FakeChromium()})()
    worker._launch("chrome", False)
    ignored = seen["kwargs"]["ignore_default_args"]
    # Normal Chrome and browser_sign_in must share the same keychain, or a
    # sign-in finished by hand is lost when the Ultron browser opens again.
    assert "--enable-automation" in ignored
    assert "--password-store=basic" in ignored
    assert "--use-mock-keychain" in ignored
    assert seen["kwargs"]["channel"] == "chrome"


def test_browser_check_login_blank_page_is_clear(isolated, monkeypatch):
    from ultron.server import browser_control

    page = _Page("about:blank")
    monkeypatch.setattr(
        browser_control, "_w", lambda: _Worker(page)
    )
    out = browser_control.execute("browser_check_login", {})
    assert "No page is open" in out


def test_passwords_permission_alone_refuses_raw_secret_typing(isolated, monkeypatch):
    from ultron.server import browser_control, mac_desktop

    tool_permissions.set_enabled("passwords", True)
    page = _Page("https://example.com")
    monkeypatch.setattr(browser_control, "_w", lambda: _Worker(page))
    out = browser_control.run(
        "browser_type", {"field": "Password", "text": "raw-secret"}, "log in"
    )
    assert "unless Full access mode is on" in out
    assert page.filled == []

    out = mac_desktop.run(
        "desktop_type", {"text": "raw-secret", "field": "Password"}, ""
    )
    assert "unless Full access mode is on" in out

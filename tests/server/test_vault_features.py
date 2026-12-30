"""Tests for saved-login editing, health, locks, labels, imports and backups."""

from __future__ import annotations

import time
from datetime import datetime, timedelta

import pytest

pytest.importorskip("cryptography")

from fastapi import FastAPI
from fastapi.testclient import TestClient

from ultron.core import login_fields, login_history, vault, vault_backups
from ultron.server import (
    assistant_tools,
    browser_control,
    full_access,
    mac_desktop,
    tool_permissions,
    ultron_brain,
)

SECRET = "Zeta-Secret-9!xQ"


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENJARVIS_HOME", str(tmp_path))
    monkeypatch.setattr(full_access, "STATE", tmp_path / "full_access.json")
    monkeypatch.setattr(tool_permissions, "STATE", tmp_path / "tool_permissions.json")
    monkeypatch.setattr(login_history, "HISTORY", tmp_path / "login_history.json")
    monkeypatch.setattr(ultron_brain, "log_action", lambda *a, **k: None)
    monkeypatch.setattr(browser_control, "PROFILE_DIR", tmp_path / "profile")
    monkeypatch.setattr(browser_control, "_worker", None)
    monkeypatch.setattr(browser_control, "_manual", None)
    monkeypatch.setattr(vault, "_screen_locked", lambda: False)
    return tmp_path


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(ultron_brain.ultron_router)
    return TestClient(app, base_url="http://127.0.0.1")


class _Loc:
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
        self.page.filled.append(text)

    def press(self, key):
        self.page.pressed.append(key)
        if self.kind == "password" and key == "Enter":
            self.page.after_submit()

    def click(self, timeout=None):
        self.page.clicks.append(self.kind)
        self.page.after_click()


class _LabelPage:
    """Single-page form with unusual labels and a Proceed button."""

    def __init__(self):
        self.url = "https://custom.example/login"
        self.filled = []
        self.pressed = []
        self.clicks = []

    def after_submit(self):
        return None

    def after_click(self):
        return None

    def get_by_label(self, pattern):
        low = pattern.pattern.lower().replace("\\", "")
        if "work email" in low:
            return _Loc(self, "email")
        if "secret code" in low:
            return _Loc(self, "password")
        return _Loc(self, "", 0)

    def get_by_placeholder(self, pattern):
        return _Loc(self, "", 0)

    def get_by_role(self, role, name=None):
        low = getattr(name, "pattern", str(name or "")).lower()
        if role == "button" and "proceed" in low:
            return _Loc(self, "Next")
        return _Loc(self, "", 0)

    def locator(self, selector):
        return _Loc(self, "password") if "password" in selector else _Loc(self, "", 0)


class _BankPage:
    def __init__(self):
        self.url = "https://hdfcbank.example/login"
        self.filled = []
        self.pressed = []
        self.clicks = []

    def after_submit(self):
        return None

    def after_click(self):
        return None

    def get_by_label(self, pattern):
        low = pattern.pattern.lower()
        if any(word in low for word in ("customer id", "user id", "username")):
            return _Loc(self, "email")
        if "password" in low:
            return _Loc(self, "password")
        return _Loc(self, "", 0)

    def get_by_placeholder(self, pattern):
        return _Loc(self, "", 0)

    def get_by_role(self, role, name=None):
        return _Loc(self, "", 0)

    def locator(self, selector):
        return _Loc(self, "password") if "password" in selector else _Loc(self, "", 0)


class _Worker:
    def __init__(self, page):
        self.page = page

    def _page(self):
        return self.page

    def call(self, fn, timeout=60):
        return fn(self)


class _OutcomePage:
    """A fake sign-in page that changes after the password is submitted."""

    def __init__(self, mode):
        self.mode = mode
        self.submitted = False
        self.url = "https://example.test/login"
        self.filled = []
        self.pressed = []
        self.clicks = []

    def title(self):
        return "Dashboard" if self.mode == "signed in" else "Example Login"

    def inner_text(self, selector, timeout=None):
        if self.mode == "wrong password":
            return "Wrong password. Try again."
        if self.mode == "verification needed":
            return "Enter the verification code from your authenticator."
        return "Welcome to your dashboard."

    def after_submit(self):
        self.submitted = True
        if self.mode == "signed in":
            self.url = "https://example.test/dashboard"

    def after_click(self):
        return None

    def get_by_label(self, pattern):
        low = pattern.pattern.lower()
        if "mail" in low or "user" in low:
            return _Loc(self, "email")
        if "password" in low:
            return _Loc(self, "password")
        return _Loc(self, "", 0)

    def get_by_placeholder(self, pattern):
        return _Loc(self, "", 0)

    def get_by_role(self, role, name=None):
        return _Loc(self, "", 0)

    def locator(self, selector):
        if "password" not in selector:
            return _Loc(self, "", 0)
        if self.mode == "wrong password" or not self.submitted:
            return _Loc(self, "password")
        return _Loc(self, "", 0)

    def wait_for_load_state(self, *args, **kwargs):
        return None

    def wait_for_timeout(self, ms):
        return None


def test_saved_login_update_multiple_accounts_and_labels(home, monkeypatch):
    vault.vault_set_login(
        "gmail work", "work@example.test", SECRET, "https://mail.google.com"
    )
    vault.vault_set_login(
        "gmail personal", "me@example.test", "Other-Pass-8!z", "https://mail.google.com"
    )
    assert vault.vault_names() == ["gmail personal", "gmail work"]

    vault.vault_update_login("gmail work", username="new@example.test")
    entry = vault.vault_entry("gmail work")
    assert entry["username"] == "new@example.test"
    assert entry["password"] == SECRET
    assert entry["site"] == "https://mail.google.com"
    assert vault.load_records()["gmail work"]["updated_at"]

    client = _client()
    updated = client.post(
        "/v1/ultron/vault",
        json={
            "action": "update",
            "name": "gmail work",
            "username": "newer@example.test",
            "site": "https://mail.google.com",
            "value": "",
        },
    )
    assert updated.status_code == 200
    assert vault.vault_get("gmail work") == SECRET
    assert vault.vault_entry("gmail work")["username"] == "newer@example.test"
    missing = client.post(
        "/v1/ultron/vault", json={"action": "update", "name": "not there"}
    )
    assert missing.status_code == 404

    login_fields.set_for(
        "https://custom.example",
        "custom login",
        username_field="Work email",
        password_field="Secret code",
        next_button="Proceed",
    )
    labels = login_fields.get("", "custom login", "https://custom.example/login")
    assert labels["username_field"] == "Work email"
    assert labels["password_field"] == "Secret code"
    assert labels["next_button"] == "Proceed"

    full_access.set_enabled(True, acknowledge=True)
    vault.vault_set_login(
        "custom login", "you@example.test", SECRET, "https://custom.example"
    )
    page = _LabelPage()
    monkeypatch.setattr(browser_control, "_w", lambda: _Worker(page))
    out = browser_control.run(
        "browser_login", {"name": "custom login", "press_enter": False}, "log in"
    )
    assert "Filled the saved email and password for custom login" in out
    assert page.filled == ["you@example.test", SECRET]
    assert SECRET not in out


def test_password_strength_health_and_old_password(home):
    vault.vault_set_login("weak", "u", "Tiny!9", "https://a.example")
    vault.vault_set_login("dup one", "u", "Same-Pass-12345!", "https://b.example")
    vault.vault_set_login("dup two", "u", "Same-Pass-12345!", "https://c.example")
    vault.vault_set_login("old", "u", "Long-Pass-12345!z", "https://d.example")
    records = vault.load_records()
    old_at = (datetime.now() - timedelta(days=200)).isoformat(timespec="seconds")
    records["old"]["updated_at"] = old_at
    vault.save_records(records)

    assert vault.password_strength("Tiny!9") == "weak"
    assert vault.password_strength("Long-Pass-12345!z") == "strong"
    health = vault.password_health()
    by_name = {item["name"]: item for item in health["entries"]}
    assert "Weak password" in by_name["weak"]["issues"]
    assert "Reused password" in by_name["dup one"]["issues"]
    assert "Reused password" in by_name["dup two"]["issues"]
    assert "Older than 180 days" in by_name["old"]["issues"]
    assert SECRET not in str(health)
    assert "Same-Pass-12345!" not in str(health)

    client = _client()
    response = client.get("/v1/ultron/vault/health")
    assert response.status_code == 200
    assert response.json()["checked"] == 4
    assert "Same-Pass-12345!" not in response.text


def test_csv_import_chrome_apple_generic_and_route(home):
    chrome = (
        "name,url,username,password\n"
        "Chrome One,https://one.example,user1,Chrome-Secret-1!\n"
        ",https://two.example,user2,Chrome-Secret-2!\n"
        "Skipped,https://skip.example,user3,\n"
    )
    result = vault.import_csv(chrome)
    assert result["imported"] == 2
    assert result["skipped"] == 1
    assert "Chrome One" in result["names"]
    assert "two.example" in result["names"]
    assert "Chrome-Secret-1!" not in str(result)

    apple = (
        "Title,URL,Username,Password\n"
        "Apple One,https://apple.example,auser,Apple-Secret-1!\n"
    )
    assert vault.import_csv(apple)["imported"] == 1
    generic = (
        "Account,Login Name,Website,Password\n"
        "Generic One,guser,https://generic.example,Generic-Secret-1!\n"
    )
    assert vault.import_csv(generic)["imported"] == 1

    again = vault.import_csv(chrome)
    assert again["imported"] == 2
    assert "Chrome One (user1)" in again["names"]
    assert all(
        "Chrome-Secret" not in str(item)
        for item in vault.password_health()["entries"]
    )

    client = _client()
    response = client.post(
        "/v1/ultron/vault/import",
        json={"content": "name,url,username,password\nRoute Login,https://route.example,ru,Route-Secret-9!\n"},
    )
    assert response.status_code == 200
    assert response.json()["imported"] == 1
    assert "Route-Secret-9!" not in response.text
    bad = client.post("/v1/ultron/vault/import", json={"content": "no header"})
    assert bad.status_code == 400


def test_vault_lock_blocks_password_tools_and_auto_locks(home, monkeypatch):
    vault.vault_set_login("gmail", "you@example.test", SECRET, "https://mail.example")
    full_access.set_enabled(True, acknowledge=True)
    vault.lock_now()
    assert vault.is_locked() is True
    assert "vault is locked" in browser_control.run(
        "browser_login", {"name": "gmail"}, "log in"
    )
    assert "vault is locked" in browser_control.run(
        "browser_type_password", {"name": "gmail"}, "type password"
    )
    assert "vault is locked" in mac_desktop.run(
        "desktop_type", {"saved_password": "gmail", "field": "Password"}, "log in"
    )
    assert "vault is locked" in assistant_tools.run(
        "list_passwords", {}, "list passwords"
    )

    vault.unlock()
    assert vault.is_locked() is False
    vault.set_auto_lock_minutes(1)
    vault.touch()
    assert vault.check_auto_lock(time.time() + 61) is True
    assert vault.lock_state()["reason"] == "auto-lock timer"
    vault.unlock()

    monkeypatch.setattr(vault, "_screen_locked", lambda: True)
    assert vault.check_auto_lock() is True
    assert vault.lock_state()["reason"] == "screen locked"
    monkeypatch.setattr(vault, "_screen_locked", lambda: False)
    vault.unlock()
    assert vault.is_locked() is False


def test_full_access_auto_lock_and_always_ask_sites(home, monkeypatch):
    data = full_access.load()
    data["enabled"] = True
    data["last_used"] = 1000.0
    data["auto_lock_minutes"] = 15
    full_access._save(data)
    real_time = full_access.time.time
    monkeypatch.setattr(full_access.time, "time", lambda: 1000.0 + 16 * 60)
    assert full_access.is_enabled() is False
    assert full_access.load()["enabled"] is False

    monkeypatch.setattr(full_access.time, "time", real_time)
    full_access.set_enabled(True, acknowledge=True)
    full_access.set_always_ask_sites(["example.org", "https://MyBank.example/login"])
    assert full_access.is_always_ask_site("example", "https://example.org") is True
    assert (
        full_access.is_always_ask_site("bank login", "https://mybank.example")
        is True
    )
    assert full_access.is_always_ask_site("docs", "https://docs.example") is False

    vault.vault_set_login(
        "hdfc bank", "customer", SECRET, "https://hdfcbank.example/login"
    )
    page = _BankPage()
    monkeypatch.setattr(browser_control, "_w", lambda: _Worker(page))
    prepared = browser_control.run("browser_login", {"name": "hdfc bank"}, "log in")
    assert isinstance(prepared, dict)
    assert prepared["action"] == "browser_login"
    assert prepared["always_confirm"] is True
    assert page.filled == []

    out = browser_control.execute("browser_login", prepared["args"])
    assert "Filled the saved email and password for hdfc bank" in out
    assert page.filled == ["customer", SECRET]
    assert SECRET not in out
    assert login_history.recent(1)[0]["name"] == "hdfc bank"


def test_browser_login_reports_outcome_and_google_next_step(home, monkeypatch):
    full_access.set_enabled(True, acknowledge=True)
    vault.vault_set_login("local", "you@example.test", SECRET, "https://example.test")
    for mode, expected in (
        ("wrong password", "Wrong password"),
        ("signed in", "Signed in to"),
        ("verification needed", "code or approval"),
    ):
        page = _OutcomePage(mode)
        monkeypatch.setattr(browser_control, "_w", lambda page=page: _Worker(page))
        out = browser_control.run("browser_login", {"name": "local"}, "log in")
        assert expected in out
        assert page.pressed == ["Enter"]
        assert SECRET not in out
        result = login_history.recent(1)[0]
        assert result["result"] == mode
        assert SECRET not in str(result)

    page = _OutcomePage("signed in")
    monkeypatch.setattr(browser_control, "_w", lambda: _Worker(page))
    out = browser_control.run(
        "browser_login",
        {"name": "local", "press_enter": False},
        "fill the login",
    )
    assert "Filled the saved email and password for local" in out
    assert page.pressed == []
    assert login_history.recent(1)[0]["result"] == "filled"

    blocked = browser_control._google_next_step(
        "https://accounts.google.com/v3/signin",
        "This browser or app may not be secure",
    )
    code = browser_control._google_next_step(
        "https://accounts.google.com/v3/signin",
        "Enter the verification code from your authenticator",
    )
    email = browser_control._google_next_step(
        "https://accounts.google.com/v3/signin", "Email or phone"
    )
    password = browser_control._google_next_step(
        "https://accounts.google.com/v3/signin", "", has_password=True
    )
    for message in (blocked, code, email, password):
        assert "browser_sign_in" in message
    assert browser_control._google_next_step("https://example.com", "code") == ""


def test_temporary_permission_expires_and_clears(home, monkeypatch):
    clock = {"now": 1000.0}
    monkeypatch.setattr(tool_permissions.time, "time", lambda: clock["now"])
    state = tool_permissions.set_temporary("passwords", 15)
    assert "passwords" in state["enabled"]
    group = next(g for g in state["groups"] if g["key"] == "passwords")
    assert group["temporary"] is True
    assert group["remaining_seconds"] == 900
    assert state["temporary"][0]["key"] == "passwords"

    clock["now"] = 1000.0 + 15 * 60 + 1
    expired = tool_permissions.state()
    assert "passwords" not in expired["enabled"]
    assert expired["temporary"] == []

    tool_permissions.set_temporary("passwords", 15)
    cleared = tool_permissions.set_enabled("passwords", False)
    assert "passwords" not in cleared["enabled"]
    assert cleared["temporary"] == []
    with pytest.raises(ValueError):
        tool_permissions.set_temporary("shell", 15)

    client = _client()
    response = client.post(
        "/v1/ultron/tool-permissions", json={"key": "passwords", "minutes": 15}
    )
    assert response.status_code == 200
    assert response.json()["temporary"]


def test_login_history_clears_after_30_days_and_route(home):
    old = (datetime.now() - timedelta(days=31)).isoformat(timespec="seconds")
    new = datetime.now().isoformat(timespec="seconds")
    old_row = (
        f'{{"at": "{old}", "name": "old", "site": "", '
        '"result": "filled", "detail": ""}'
    )
    new_row = (
        f'{{"at": "{new}", "name": "new", "site": "", '
        '"result": "filled", "detail": ""}'
    )
    login_history.HISTORY.write_text(
        f"[{old_row}, {new_row}]", encoding="utf-8"
    )
    recent = login_history.recent(10)
    assert [item["name"] for item in recent] == ["new"]
    assert "old" not in login_history.HISTORY.read_text(encoding="utf-8")

    client = _client()
    login_history.record("one", "", "filled")
    assert client.post("/v1/ultron/login_history/clear", json={}).status_code == 200
    assert client.get("/v1/ultron/login_history").json()["history"] == []


def test_scheduled_encrypted_backups_and_restore_test(home):
    vault.vault_set_login("gmail", "you@example.test", SECRET, "https://mail.example")
    settings = vault_backups.set_settings(enabled=True, interval_days=7)
    assert settings["enabled"] is True
    first = vault_backups.run_backup(datetime(2026, 1, 1, 12, 0, 0))
    assert first["restore_test_ok"] is True
    assert first["file_count"] == 1
    assert "1 login" in first["last_result"]

    backup_dir = home / "vault-backups"
    files = list(backup_dir.glob("*.uvault"))
    assert len(files) == 1
    raw = files[0].read_bytes()
    assert SECRET.encode() not in raw
    key = (home / ".vault_backup_key").read_text(encoding="utf-8").strip()
    summary = vault.backup_summary(raw, key)
    assert summary == {"count": 1, "names": ["gmail"]}
    assert vault_backups.verify_latest()["restore_test_ok"] is True
    assert vault_backups.run_due(datetime(2026, 1, 2)) is None
    assert vault_backups.run_due(datetime(2026, 1, 9)) is not None
    assert vault.vault_get("gmail") == SECRET

    client = _client()
    state = client.get("/v1/ultron/vault/backups")
    assert state.status_code == 200
    assert state.json()["file_count"] == 2
    assert SECRET not in state.text
    changed = client.post("/v1/ultron/vault/backups", json={"enabled": False})
    assert changed.status_code == 200 and changed.json()["enabled"] is False
    ran = client.post("/v1/ultron/vault/backups/run", json={})
    assert ran.status_code == 200 and ran.json()["restore_test_ok"] is True
    tested = client.post("/v1/ultron/vault/backups/verify", json={})
    assert tested.status_code == 200 and tested.json()["restore_test_ok"] is True


def test_settings_test_login_sessions_and_reset_routes(home, monkeypatch):
    vault.vault_set_login("gmail", "you@example.test", SECRET, "https://mail.example")
    client = _client()
    def fake_test(name):
        if not name:
            raise ValueError("name is required")
        return {
            "result": "signed in",
            "at": "2026-01-01T00:00:00",
            "reply": f"Signed in to {name}.",
        }

    monkeypatch.setattr(browser_control, "test_saved_login", fake_test)
    tested = client.post("/v1/ultron/vault/test", json={"name": "gmail"})
    assert tested.status_code == 200
    assert tested.json()["result"] == "signed in"
    assert SECRET not in tested.text

    monkeypatch.setattr(
        browser_control,
        "check_saved_login_sessions",
        lambda: [
            {
                "name": "gmail",
                "site": "https://mail.example",
                "status": "signed_in",
                "detail": "Signed in to mail.example",
                "at": "2026-01-01T00:00:00",
            }
        ],
    )
    sessions = client.post("/v1/ultron/vault/check_sessions", json={})
    assert sessions.status_code == 200
    assert sessions.json()["results"][0]["status"] == "signed_in"
    assert SECRET not in sessions.text

    monkeypatch.setattr(
        browser_control, "reset_profile", lambda: "Reset the Ultron browser profile."
    )
    reset = client.post("/v1/ultron/browser/reset", json={})
    assert reset.status_code == 200
    assert "Reset the Ultron browser profile" in reset.json()["message"]

    refused = client.post("/v1/ultron/vault/test", json={"name": ""})
    assert refused.status_code == 400


def test_browser_profile_reset_keeps_vault(home, monkeypatch):
    vault.vault_set_login("gmail", "you@example.test", SECRET, "https://mail.example")
    profile = browser_control.PROFILE_DIR
    profile.mkdir(parents=True)
    (profile / "Cookies").write_text("old", encoding="utf-8")
    (profile / "SingletonLock").write_text("old", encoding="utf-8")
    monkeypatch.setattr(browser_control, "_manual_open", lambda: False)
    out = browser_control.reset_profile()
    assert "Reset the Ultron browser profile" in out
    assert profile.exists()
    assert not (profile / "Cookies").exists()
    assert vault.vault_get("gmail") == SECRET

    monkeypatch.setattr(browser_control, "_manual_open", lambda: True)
    assert "Close the sign-in window first" in browser_control.reset_profile()


def test_settings_routes_for_lock_health_import_and_always_ask(home, monkeypatch):
    vault.vault_set_login("gmail", "you@example.test", "Tiny!9", "https://mail.example")
    client = _client()
    locked = client.post("/v1/ultron/vault/lock", json={})
    assert locked.status_code == 200 and locked.json()["vault_locked"] is True
    unlocked = client.post("/v1/ultron/vault/unlock", json={})
    assert unlocked.status_code == 200 and unlocked.json()["vault_locked"] is False
    limit = client.post("/v1/ultron/vault/settings", json={"auto_lock_minutes": 20})
    assert limit.status_code == 200
    assert limit.json()["vault_lock_auto_minutes"] == 20

    labels = client.post(
        "/v1/ultron/vault/field_labels",
        json={
            "name": "gmail",
            "site": "https://mail.example",
            "username_field": "Work email",
            "password_field": "Secret code",
            "next_button": "Proceed",
        },
    )
    assert labels.status_code == 200
    entry = labels.json()["vault_entries"][0]
    assert entry["field_labels"]["username_field"] == "Work email"
    assert entry["field_labels"]["next_button"] == "Proceed"

    health = client.get("/v1/ultron/vault/health")
    assert health.status_code == 200
    assert any("Weak password" in item["issues"] for item in health.json()["entries"])
    assert "Tiny!9" not in health.text

    changed = client.post(
        "/v1/ultron/full-access",
        json={"auto_lock_minutes": 10, "always_ask_sites": ["bank.example"]},
    )
    assert changed.status_code == 200
    assert changed.json()["auto_lock_minutes"] == 10
    assert changed.json()["always_ask_sites"] == ["bank.example"]
    on = client.post(
        "/v1/ultron/full-access", json={"enabled": True, "acknowledge": True}
    )
    assert on.status_code == 200 and on.json()["enabled"] is True

    imported = client.post(
        "/v1/ultron/vault/import",
        json={
            "content": "name,url,username,password\nImported,https://i.example,iu,Imported-Secret-1!\n"
        },
    )
    assert imported.status_code == 200
    assert imported.json()["imported"] == 1
    assert "Imported-Secret-1!" not in imported.text

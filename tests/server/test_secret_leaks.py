"""Secret-leak checks for saved logins, settings routes and logs."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

pytest.importorskip("cryptography")

from fastapi import FastAPI
from fastapi.testclient import TestClient

from ultron.core import (
    login_fields,
    login_history,
    vault,
    vault_backups,
)
from ultron.server import (
    full_access,
    tool_permissions,
    ultron_brain,
    ultron_safety,
)

SECRET = "Zx9-Leak-Check-123!"
IMPORTED = "Import-Leak-456!"


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENJARVIS_HOME", str(tmp_path))
    monkeypatch.setattr(full_access, "STATE", tmp_path / "full_access.json")
    monkeypatch.setattr(tool_permissions, "STATE", tmp_path / "tool_permissions.json")
    monkeypatch.setattr(login_history, "HISTORY", tmp_path / "login_history.json")
    monkeypatch.setattr(ultron_safety, "DB_PATH", tmp_path / "ultron.db")
    monkeypatch.setattr(vault, "_screen_locked", lambda: False)
    return tmp_path


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(ultron_brain.ultron_router)
    return TestClient(app, base_url="http://127.0.0.1")


def test_saved_values_stay_out_of_routes_state_and_files(home):
    vault.vault_set_login(
        "leak check", "leak@example.test", SECRET, "https://leak.example"
    )
    full_access.set_enabled(True, acknowledge=True)
    vault_backups.run_backup()

    client = _client()
    responses = [
        client.get("/v1/ultron/full-access"),
        client.get("/v1/ultron/vault/health"),
        client.get("/v1/ultron/login_history"),
        client.get("/v1/ultron/vault/backups"),
        client.post("/v1/ultron/vault/lock", json={}),
        client.post("/v1/ultron/vault/unlock", json={}),
        client.post(
            "/v1/ultron/vault/field_labels",
            json={
                "name": "leak check",
                "site": "https://leak.example",
                "username_field": "Work email",
                "password_field": "Secret code",
            },
        ),
        client.post(
            "/v1/ultron/vault/import",
            json={
                "content": (
                    "name,url,username,password\n"
                    f"imported,https://import.example,iu,{IMPORTED}\n"
                )
            },
        ),
        client.post(
            "/v1/ultron/vault/backup", json={"passphrase": "backup-pass-123"}
        ),
    ]
    for response in responses:
        assert response.status_code == 200
        assert SECRET not in response.text
        assert IMPORTED not in response.text

    health = client.get("/v1/ultron/vault/health").json()
    assert health["checked"] >= 1
    assert SECRET not in str(health)
    assert vault.vault_get("leak check") == SECRET
    assert "leak check" in full_access.state()["vault"]

    for path in home.rglob("*"):
        if not path.is_file():
            continue
        raw = path.read_bytes()
        assert SECRET.encode() not in raw, path
        assert IMPORTED.encode() not in raw, path


def test_cloud_get_password_refuses_and_local_log_hides_value(home, monkeypatch):
    vault.vault_set_login(
        "leak check", "leak@example.test", SECRET, "https://leak.example"
    )
    full_access.set_enabled(True, acknowledge=True)
    logged = []
    monkeypatch.setattr(
        ultron_brain, "log_action", lambda *row: logged.append(row)
    )

    full_access.set_local_model(False)
    refused = ultron_brain._run_tool(
        "t", "get_password", {"name": "leak check"}
    )
    assert "local Ollama model" in refused
    assert SECRET not in refused
    assert logged and SECRET not in str(logged[0])
    logged.clear()

    full_access.set_local_model(True)
    local = ultron_brain._run_tool("t", "get_password", {"name": "leak check"})
    assert SECRET in local
    assert logged and SECRET not in str(logged[0])
    assert logged[0][2] == {"name": "leak check"}
    assert logged[0][3] == "[hidden]"


def test_redaction_hides_vault_values_from_tool_results_and_logs(home, monkeypatch):
    vault.vault_set_login(
        "leak check", "leak@example.test", SECRET, "https://leak.example"
    )
    full_access.set_enabled(True, acknowledge=True)

    fake = SimpleNamespace(
        NAMES={"leaky_tool"},
        run=lambda name, args, said: (
            f"leaked value {SECRET} and password: {SECRET}"
        ),
    )
    monkeypatch.setattr(ultron_brain, "_modules", lambda: [fake])
    out = ultron_brain._run_tool("cloud", "leaky_tool", {"query": "x"})
    assert SECRET not in out
    assert "[hidden]" in out

    ultron_safety.log_action(
        "cloud", "get_password", {"value": SECRET}, f"Login: {SECRET}"
    )
    rows = ultron_safety.recent_actions(10)
    assert rows
    stored = str(rows)
    assert SECRET not in stored
    assert "[hidden]" in stored


def test_saved_login_replies_and_history_hide_password(home, monkeypatch):
    from tests.server.test_vault_features import _BankPage, _Worker
    from ultron.server import browser_control

    vault.vault_set_login(
        "bank one", "customer", SECRET, "https://bank.example/login"
    )
    full_access.set_enabled(True, acknowledge=True)
    page = _BankPage()
    monkeypatch.setattr(browser_control, "_w", lambda: _Worker(page))
    out = browser_control.run("browser_login", {"name": "bank one"}, "log in")
    if isinstance(out, dict):
        out = browser_control.execute("browser_login", out["args"])
    assert SECRET not in out
    assert SECRET in page.filled
    for item in login_history.recent(10):
        assert SECRET not in str(item)
    state = full_access.state()
    labels = login_fields.get("https://bank.example", "bank one")
    assert SECRET not in str(state)
    assert SECRET not in str(labels)

"""Real-browser checks for saved logins, results, labels, sessions and reset.

These tests open the real Ultron browser, so they are skipped unless the
environment variable ULTRON_BROWSER_E2E=1 is set. Run them on a desktop with
Chrome or Playwright Chromium installed:

    ULTRON_BROWSER_E2E=1 .venv/bin/python -m pytest tests/browser_e2e -q
"""

from __future__ import annotations

import os

import pytest

from tests.browser_e2e.local_login_site import (
    PASSWORD,
    USERNAME,
    LocalLoginSite,
)

pytestmark = pytest.mark.skipif(
    os.environ.get("ULTRON_BROWSER_E2E") != "1",
    reason="Set ULTRON_BROWSER_E2E=1 to open the real browser",
)

pytest.importorskip("playwright")


@pytest.fixture
def app_home(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENJARVIS_HOME", str(tmp_path))
    from ultron.core import login_fields, login_history, vault
    from ultron.server import (
        browser_control,
        full_access,
        tool_permissions,
        ultron_brain,
    )

    monkeypatch.setattr(full_access, "STATE", tmp_path / "full_access.json")
    monkeypatch.setattr(
        tool_permissions, "STATE", tmp_path / "tool_permissions.json"
    )
    monkeypatch.setattr(login_history, "HISTORY", tmp_path / "login_history.json")
    monkeypatch.setattr(ultron_brain, "log_action", lambda *a, **k: None)
    monkeypatch.setattr(browser_control, "PROFILE_DIR", tmp_path / "browser-profile")
    monkeypatch.setattr(browser_control, "_worker", None)
    monkeypatch.setattr(browser_control, "_manual", None)
    monkeypatch.setattr(vault, "_screen_locked", lambda: False)
    full_access.set_enabled(True, acknowledge=True)
    yield browser_control
    worker = browser_control._worker
    if worker is not None:
        try:
            worker.call(
                lambda w: w._ctx.close() if w._ctx is not None else None,
                timeout=15,
            )
        except Exception:
            pass
    login_fields.set_for("", "cleanup", username_field="", password_field="")


def _open(browser_control, url: str) -> None:
    out = browser_control.run("browser_open", {"url": url}, f"open {url}")
    assert isinstance(out, str)
    assert "still open" not in out


def test_single_step_reports_wrong_password_then_signed_in(app_home):
    from ultron.core import login_history, vault

    browser_control = app_home
    with LocalLoginSite() as site:
        host = site.base_url.rsplit("//", 1)[1]
        vault.vault_set_login(
            "local site", USERNAME, "Wrong-pass-999!", site.base_url + "/login"
        )
        _open(browser_control, site.base_url + "/login")
        out = browser_control.run(
            "browser_login", {"name": "local site"}, f"log in on {host}"
        )
        assert "Wrong password" in out
        assert "Wrong-pass-999!" not in out
        assert login_history.recent(1)[0]["result"] == "wrong password"

        vault.vault_set_login(
            "local site", USERNAME, PASSWORD, site.base_url + "/login"
        )
        out = browser_control.run(
            "browser_login", {"name": "local site"}, f"log in on {host}"
        )
        assert "Signed in to" in out
        assert PASSWORD not in out
        assert USERNAME not in out
        entry = login_history.recent(1)[0]
        assert entry["result"] == "signed in"
        assert PASSWORD not in str(entry)

        checked = browser_control.run(
            "browser_open", {"url": site.base_url + "/dashboard"}, f"open {host}"
        )
        assert isinstance(checked, str)
        state = browser_control.run(
            "browser_check_login",
            {"url": site.base_url + "/", "name": "local site"},
            f"check login on {host}",
        )
        assert "Signed in to" in state

        _open(browser_control, site.base_url + "/logout")
        state = browser_control.run(
            "browser_check_login",
            {"url": site.base_url + "/", "name": "local site"},
            f"check login on {host}",
        )
        assert "Not signed in" in state


def test_two_step_and_saved_field_labels(app_home):
    from ultron.core import login_fields, vault

    browser_control = app_home
    with LocalLoginSite() as site:
        host = site.base_url.rsplit("//", 1)[1]
        vault.vault_set_login(
            "outlook", USERNAME, PASSWORD, site.base_url + "/two-step"
        )
        _open(browser_control, site.base_url + "/two-step")
        out = browser_control.run(
            "browser_login", {"name": "outlook"}, f"log in on {host}"
        )
        assert "clicked Next" in out
        assert "Signed in to" in out

        _open(browser_control, site.base_url + "/logout")
        vault.vault_set_login(
            "custom site", USERNAME, PASSWORD, site.base_url + "/custom"
        )
        _open(browser_control, site.base_url + "/custom")
        out = browser_control.run(
            "browser_login",
            {
                "name": "custom site",
                "username_field": "Work email",
                "password_field": "Secret code",
            },
            f"log in on {host}",
        )
        assert "Signed in to" in out
        labels = login_fields.get(
            site.base_url, "custom site", site.base_url + "/custom"
        )
        assert labels["username_field"] == "Work email"
        assert labels["password_field"] == "Secret code"

        _open(browser_control, site.base_url + "/logout")
        _open(browser_control, site.base_url + "/custom")
        out = browser_control.run(
            "browser_login", {"name": "custom site"}, f"log in on {host}"
        )
        assert "Signed in to" in out


def test_saved_login_test_sessions_and_profile_reset(app_home, tmp_path):
    from ultron.core import login_history, vault

    browser_control = app_home
    with LocalLoginSite() as site:
        host = site.base_url.rsplit("//", 1)[1]
        vault.vault_set_login(
            "local one", USERNAME, PASSWORD, site.base_url + "/login"
        )
        vault.vault_set_login("local two", USERNAME, PASSWORD, site.base_url)
        vault.vault_set_login("no site", USERNAME, PASSWORD, "")

        tested = browser_control.test_saved_login("local one")
        assert tested["result"] == "signed in"
        assert "Signed in to" in tested["reply"]
        assert PASSWORD not in str(tested)
        assert PASSWORD not in str(login_history.recent(10))

        results = {
            item["name"]: item for item in browser_control.check_saved_login_sessions()
        }
        assert results["local one"]["status"] == "signed_in"
        assert results["local two"]["status"] == "signed_in"
        assert results["no site"]["status"] == "error"
        assert PASSWORD not in str(results)

        marker = browser_control.PROFILE_DIR / "marker.txt"
        marker.write_text("old profile", encoding="utf-8")
        message = browser_control.reset_profile()
        assert "Reset the Ultron browser profile" in message
        assert browser_control.PROFILE_DIR.exists()
        assert not marker.exists()
        assert "local one" in vault.vault_names()
        assert "local two" in vault.vault_names()

        checked = browser_control.run(
            "browser_check_login",
            {"url": site.base_url + "/", "name": "local one"},
            f"check login on {host}",
        )
        assert "Not signed in" in checked
        assert "still open" not in str(checked)

"""Tests for app integrations, approval-gated writes and watches."""

from __future__ import annotations

import json

import pytest

from ultron import integrations
from ultron.server import integrations_control as control


class _Response:
    def __init__(self, data, status=200):
        self._data = data
        self.status_code = status

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self):
        return self._data


@pytest.fixture()
def app_env(tmp_path, monkeypatch):
    monkeypatch.setattr(integrations, "get_config_dir", lambda: tmp_path)
    monkeypatch.setattr(integrations, "_watch_db", lambda: tmp_path / "watches.db")
    monkeypatch.setattr(integrations, "list_mcp_tools", lambda: [])
    for name in (
        "GMAIL_ADDRESS",
        "GMAIL_APP_PASSWORD",
        "SLACK_BOT_TOKEN",
        "SLACK_USER_TOKEN",
        "NOTION_TOKEN",
        "NOTION_API_KEY",
        "GITHUB_TOKEN",
        "LINEAR_API_KEY",
        "GOOGLE_CLIENT_ID",
        "GOOGLE_CLIENT_SECRET",
        "GOOGLE_CALENDAR_ICS",
    ):
        monkeypatch.delenv(name, raising=False)
    return tmp_path


def test_list_apps_and_read_wrapping(app_env, monkeypatch):
    listed = control.run("list_apps", {}, "")
    ids = {app["app"] for app in listed["apps"]}
    assert {"gmail", "google_calendar", "slack", "notion", "github", "linear"} <= ids

    monkeypatch.setattr(
        integrations,
        "perform_app_action",
        lambda app, action, params: {"messages": ["hi"]},
    )
    result = control.run("read_app", {"app": "gmail", "action": "read"}, "")
    assert result["untrusted"] == "gmail data"
    assert result["data"] == {"messages": ["hi"]}


def test_write_action_needs_approval(app_env, monkeypatch):
    calls = []
    monkeypatch.setattr(
        integrations,
        "perform_app_action",
        lambda app, action, params: calls.append((app, action, params)) or {"ok": True},
    )
    refused = control.run(
        "app_action",
        {
            "app": "slack",
            "action": "send_message",
            "params": {"channel": "#dev", "text": "hi"},
        },
        "what time is it?",
    )
    assert refused.startswith("Only change an app")
    assert calls == []

    pending = control.run(
        "app_action",
        {
            "app": "slack",
            "action": "send_message",
            "params": {"channel": "#dev", "text": "hi"},
        },
        "send a message to #dev",
    )
    assert pending["action"] == "execute_app_action"
    assert calls == []
    done = control.execute("execute_app_action", pending["args"])
    assert json.loads(done) == {"ok": True}
    assert calls == [("slack", "send_message", {"channel": "#dev", "text": "hi"})]

    draft = control.run(
        "app_action",
        {
            "app": "gmail",
            "action": "draft_email",
            "params": {"to": "a@b.co", "subject": "Hi"},
        },
        "",
    )
    assert draft["untrusted"] == "gmail draft"


def test_github_adapter_lists_and_creates_issues(app_env, monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "test-token")
    with pytest.raises(ValueError, match="owner/name"):
        integrations.perform_app_action("github", "list_issues", {"repo": "../x"})
    seen = {}

    def fake_get(url, headers=None, params=None, timeout=None):
        seen["get"] = (url, headers, params)
        return _Response(
            [{"number": 7, "title": "Bug", "html_url": "u", "state": "open"}]
        )

    def fake_post(url, headers=None, json=None, timeout=None):
        seen["post"] = (url, json)
        return _Response({"number": 8, "html_url": "u8"})

    monkeypatch.setattr(integrations.httpx, "get", fake_get)
    monkeypatch.setattr(integrations.httpx, "post", fake_post)

    issues = integrations.perform_app_action(
        "github", "list_issues", {"repo": "o/r", "limit": 5}
    )
    assert issues["issues"][0]["number"] == 7
    assert seen["get"][0].endswith("/repos/o/r/issues")
    assert seen["get"][1]["Authorization"] == "Bearer test-token"

    created = integrations.perform_app_action(
        "github", "create_issue", {"repo": "o/r", "title": "New", "body": "Details"}
    )
    assert created["created"] is True
    assert seen["post"][1]["title"] == "New"


def test_slack_adapter_resolves_channel_and_sends(app_env, monkeypatch):
    monkeypatch.setenv("SLACK_BOT_TOKEN", "xoxb-test")
    calls = []

    def fake_post(url, headers=None, json=None, timeout=None):
        calls.append((url.split("/api/")[-1], json))
        if url.endswith("conversations.list"):
            return _Response(
                {"ok": True, "channels": [{"id": "C123456789", "name": "dev"}]}
            )
        if url.endswith("conversations.history"):
            return _Response(
                {"ok": True, "messages": [{"user": "U1", "text": "hello", "ts": "1"}]}
            )
        return _Response({"ok": True, "ts": "2"})

    monkeypatch.setattr(integrations.httpx, "post", fake_post)
    read = integrations.perform_app_action("slack", "read", {"channel": "#dev"})
    assert read["messages"][0]["text"] == "hello"
    sent = integrations.perform_app_action(
        "slack", "send_message", {"channel": "dev", "text": "yo"}
    )
    assert sent["sent"] is True
    assert calls[-1] == ("chat.postMessage", {"channel": "C123456789", "text": "yo"})


def test_watch_alerts_once_and_can_be_removed(app_env):
    created = control.run(
        "watch_app",
        {"app": "gmail", "keywords": ["invoice"]},
        "watch my email for invoice",
    )
    assert created["watch"]["keywords"] == ["invoice"]
    refused = control.run("watch_app", {"app": "gmail", "keywords": ["x"]}, "hello")
    assert refused.startswith("Only set a watch")

    alerts = []
    store = integrations.WatchStore()
    try:
        fetcher = lambda: [  # noqa: E731
            {"key": "m1", "text": "Invoice 42 is due"},
            {"key": "m2", "text": "Lunch?"},
        ]
        first = integrations.poll_watches(
            store=store, fetchers={"gmail": fetcher}, notify=alerts.append
        )
        assert len(first) == 1
        assert "Invoice 42" in alerts[0]
        second = integrations.poll_watches(
            store=store, fetchers={"gmail": fetcher}, notify=alerts.append
        )
        assert second == []
        assert len(alerts) == 1
    finally:
        store.close()

    listed = control.run("list_watches", {}, "")
    assert len(listed["watches"]) == 1
    removed = control.run(
        "remove_watch", {"watch_id": created["watch"]["id"]}, "stop watching"
    )
    assert removed == "Watch removed."
    assert control.run("list_watches", {}, "")["watches"] == []


def test_watch_notify_failure_is_retried(app_env):
    control.run(
        "watch_app",
        {"app": "gmail", "keywords": ["invoice"]},
        "watch my email for invoice",
    )
    attempts = []

    def flaky(text):
        attempts.append(text)
        if len(attempts) == 1:
            raise RuntimeError("offline")

    store = integrations.WatchStore()
    try:
        items = [{"key": "m1", "text": "Invoice 42 is due"}]
        fetcher = lambda: items  # noqa: E731
        assert (
            integrations.poll_watches(
                store=store, fetchers={"gmail": fetcher}, notify=flaky
            )
            == []
        )
        alerts = integrations.poll_watches(
            store=store, fetchers={"gmail": fetcher}, notify=flaky
        )
        assert len(alerts) == 1
        assert len(attempts) == 2
    finally:
        store.close()


def test_mcp_approval_names_and_app_configured_checks(app_env, monkeypatch):
    assert integrations.mcp_needs_approval("github_get_issue") is False
    assert integrations.mcp_needs_approval("slack_list_channels") is False
    assert integrations.mcp_needs_approval("slack_send_message") is True
    assert integrations.mcp_needs_approval("create_issue") is True
    assert integrations.mcp_needs_approval("mystery_action") is True

    monkeypatch.setenv("GMAIL_ADDRESS", "me@example.com")
    assert integrations.app_configured("gmail") is False
    monkeypatch.setenv("GMAIL_APP_PASSWORD", "secret")
    assert integrations.app_configured("gmail") is True
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "client")
    assert integrations.app_configured("google_calendar") is False
    monkeypatch.setenv("GOOGLE_CALENDAR_ICS", "https://calendar.google.com/cal.ics")
    assert integrations.app_configured("google_calendar") is True
    assert integrations.normalize_action("send-email") == "send_email"


def test_adapter_edge_cases(app_env, monkeypatch):
    assert integrations._notion_title({"title": [{"plain_text": "Tasks"}]}) == "Tasks"
    assert (
        integrations._notion_title(
            {"properties": {"Name": {"type": "title", "title": [{"plain_text": "P"}]}}}
        )
        == "P"
    )
    with pytest.raises(ValueError, match="does not support"):
        integrations.perform_app_action("gmail", "update", {})

    monkeypatch.setenv("SLACK_BOT_TOKEN", "xoxb-test")
    calls = []

    def fake_post(url, headers=None, json=None, timeout=None):
        calls.append(url)
        return _Response({"ok": True, "channels": []})

    monkeypatch.setattr(integrations.httpx, "post", fake_post)
    with pytest.raises(ValueError, match="not found"):
        integrations._slack_channel("CompanyNews")
    assert calls[0].endswith("conversations.list")


def test_notion_database_parent_and_linear_auth_headers(app_env, monkeypatch):
    seen = {}

    def fake_post(url, headers=None, json=None, timeout=None):
        seen["url"] = url
        seen["json"] = json
        return _Response({"id": "p1", "url": "https://notion.so/p1"})

    monkeypatch.setenv("NOTION_TOKEN", "ntn_test")
    monkeypatch.setattr(integrations.httpx, "post", fake_post)
    created = integrations.perform_app_action(
        "notion",
        "create_page",
        {"parent_id": "db1", "parent_type": "database_id", "title": "Row"},
    )
    assert created["created"] is True
    assert seen["json"]["parent"] == {"database_id": "db1"}

    monkeypatch.setenv("LINEAR_API_KEY", "lin_api_key")
    assert integrations._linear_headers()["Authorization"] == "lin_api_key"
    monkeypatch.setenv("LINEAR_API_KEY", "lin_oauth_abc")
    assert integrations._linear_headers()["Authorization"] == "Bearer lin_oauth_abc"


def test_watch_rejects_unsupported_app(app_env):
    store = integrations.WatchStore()
    try:
        with pytest.raises(ValueError, match="gmail and github"):
            store.create("slack", ["deploy"])
    finally:
        store.close()


def test_app_adapter_error_paths(app_env, monkeypatch):
    from ultron.server import assistant_tools, ultron_brain

    perform = integrations.perform_app_action
    with pytest.raises(ValueError, match="Unknown app"):
        perform("bogus", "read", {})
    with pytest.raises(ValueError, match="params must be an object"):
        perform("github", "read", "bad")

    with pytest.raises(ValueError, match="does not support"):
        perform("gmail", "archive", {})
    with pytest.raises(ValueError, match="needs 'to'"):
        perform("gmail", "send_email", {})
    with pytest.raises(ValueError, match="valid email"):
        perform("gmail", "send_email", {"to": "bad", "body": "x"})
    with pytest.raises(ValueError, match="needs a body"):
        perform("gmail", "send_email", {"to": "a@b.co"})

    def boom(*args, **kwargs):
        raise RuntimeError("SMTP down")

    monkeypatch.setattr(
        ultron_brain,
        "check_email",
        lambda limit: {"messages": [{"subject": "invoice"}]},
    )
    monkeypatch.setattr(ultron_brain, "send_email", boom)
    assert perform("gmail", "read", {"query": "invoice"})["messages"]
    with pytest.raises(RuntimeError, match="SMTP down"):
        perform("gmail", "send_email", {"to": "a@b.co", "body": "hi"})

    monkeypatch.setattr(
        assistant_tools, "calendar_events", lambda day, days: {"events": []}
    )
    assert perform("google_calendar", "read", {}) == {"events": []}
    with pytest.raises(ValueError, match="needs a title"):
        perform("google_calendar", "schedule_event", {"start": "2030-01-01 10:00"})
    with pytest.raises(ValueError, match="needs a start"):
        perform("google_calendar", "schedule_event", {"title": "Meet"})
    with pytest.raises(ValueError, match="does not support"):
        perform("google_calendar", "delete", {})

    with pytest.raises(ValueError, match="not set up"):
        perform("slack", "read", {"channel": "#dev"})
    monkeypatch.setenv("SLACK_BOT_TOKEN", "xoxb-test")
    with pytest.raises(ValueError, match="needs a channel"):
        perform("slack", "send_message", {"text": "hi"})
    with pytest.raises(ValueError, match="needs message text"):
        perform("slack", "send_message", {"channel": "C123456789"})
    with pytest.raises(ValueError, match="does not support"):
        perform("slack", "delete", {"channel": "C123456789"})
    monkeypatch.setattr(
        integrations.httpx,
        "post",
        lambda *a, **k: _Response({"ok": False, "error": "channel_not_found"}),
    )
    with pytest.raises(RuntimeError, match="channel_not_found"):
        perform("slack", "read", {"channel": "#missing"})
    monkeypatch.setattr(
        integrations.httpx, "post", lambda *a, **k: _Response({}, status=500)
    )
    with pytest.raises(RuntimeError, match="HTTP 500"):
        perform("slack", "read", {"channel": "C123456789"})

    with pytest.raises(ValueError, match="does not support"):
        perform("notion", "delete", {})
    with pytest.raises(ValueError, match="not set up"):
        perform("notion", "search", {})
    monkeypatch.setenv("NOTION_TOKEN", "ntn_test")
    with pytest.raises(ValueError, match="needs page_id"):
        perform("notion", "read_page", {})
    with pytest.raises(ValueError, match="needs a parent_id"):
        perform("notion", "create_page", {"title": "Row"})
    with pytest.raises(ValueError, match="parent_type"):
        perform(
            "notion",
            "create_page",
            {"parent_id": "p", "parent_type": "block", "title": "Row"},
        )
    with pytest.raises(ValueError, match="needs a title"):
        perform("notion", "create_page", {"parent_id": "p"})
    with pytest.raises(ValueError, match="needs a title"):
        perform("notion", "create_page", {"parent_id": "p", "title": " "})
    monkeypatch.setattr(
        integrations.httpx, "post", lambda *a, **k: _Response({}, status=401)
    )
    with pytest.raises(RuntimeError, match="HTTP 401"):
        perform("notion", "search", {})

    with pytest.raises(ValueError, match="does not support"):
        perform("github", "delete", {})
    with pytest.raises(ValueError, match="not set up"):
        perform("github", "read", {})
    monkeypatch.setenv("GITHUB_TOKEN", "test-token")
    with pytest.raises(ValueError, match="need 'repo'"):
        perform("github", "list_issues", {})
    with pytest.raises(ValueError, match="owner/name"):
        perform("github", "list_issues", {"repo": "not-a-repo/"})
    with pytest.raises(ValueError, match="needs 'repo'"):
        perform("github", "create_issue", {"title": "Bug"})
    with pytest.raises(ValueError, match="needs a title"):
        perform("github", "create_issue", {"repo": "o/r"})
    monkeypatch.setattr(
        integrations.httpx, "get", lambda *a, **k: _Response({}, status=403)
    )
    with pytest.raises(RuntimeError, match="HTTP 403"):
        perform("github", "list_issues", {"repo": "o/r"})

    with pytest.raises(ValueError, match="not set up"):
        perform("linear", "list_issues", {})
    with pytest.raises(ValueError, match="does not support"):
        perform("linear", "delete", {})
    monkeypatch.setenv("LINEAR_API_KEY", "lin_api_test")
    with pytest.raises(ValueError, match="needs team_id"):
        perform("linear", "create_issue", {"title": "Bug"})
    with pytest.raises(ValueError, match="needs a title"):
        perform("linear", "create_issue", {"team_id": "T1"})
    monkeypatch.setattr(
        integrations.httpx,
        "post",
        lambda *a, **k: _Response({"errors": [{"message": "bad query"}]}),
    )
    with pytest.raises(RuntimeError, match="bad query"):
        perform("linear", "list_issues", {})
    monkeypatch.setattr(
        integrations.httpx,
        "post",
        lambda *a, **k: _Response({"data": {"issueCreate": {"success": False}}}),
    )
    with pytest.raises(RuntimeError, match="did not create"):
        perform("linear", "create_issue", {"team_id": "T1", "title": "Bug"})


def test_mcp_tool_write_requires_confirmation(app_env, monkeypatch):
    monkeypatch.setattr(integrations, "mcp_needs_approval", lambda name: True)
    pending = control.run(
        "call_mcp_tool",
        {"tool_name": "notion_create_page", "arguments": {"title": "X"}},
        "create a notion page",
    )
    assert pending["action"] == "execute_mcp_tool"
    refused = control.run("call_mcp_tool", {"tool_name": "notion_create_page"}, "hello")
    assert refused.startswith("Only call")
    monkeypatch.setattr(
        integrations,
        "call_mcp_tool",
        lambda name, args: {"tool": name, "content": "done"},
    )
    done = control.execute("execute_mcp_tool", pending["args"])
    assert "done" in done

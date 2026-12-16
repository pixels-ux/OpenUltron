"""App integrations: read apps, draft/send/schedule/file with approval, and watches.

Built-in adapters cover Gmail, Google Calendar, Slack, Notion, GitHub and Linear
using existing Ultron helpers or API tokens from the environment/config. MCP
servers configured in Ultron add any other MCP-compatible app tool. Reads run
directly; every write (send, post, create, schedule, file, update, delete,
archive) is returned as a confirmation and only runs after the user says yes.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Iterator

import httpx

from ultron.core.paths import get_config_dir

BUILTIN_APPS: dict[str, dict[str, Any]] = {
    "gmail": {
        "name": "Gmail",
        "env": ["GMAIL_ADDRESS", "GMAIL_APP_PASSWORD"],
        "actions": ["read", "search", "draft_email", "send_email"],
    },
    "google_calendar": {
        "name": "Google Calendar",
        "env": ["GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET"],
        "actions": ["read", "schedule_event"],
    },
    "slack": {
        "name": "Slack",
        "env": ["SLACK_BOT_TOKEN"],
        "actions": ["read", "search", "send_message"],
    },
    "notion": {
        "name": "Notion",
        "env": ["NOTION_TOKEN"],
        "actions": ["search", "read_page", "create_page", "file"],
    },
    "github": {
        "name": "GitHub",
        "env": ["GITHUB_TOKEN"],
        "actions": ["read", "list_issues", "create_issue", "file"],
    },
    "linear": {
        "name": "Linear",
        "env": ["LINEAR_API_KEY"],
        "actions": ["list_issues", "create_issue", "file"],
    },
}

_APP_ALIASES = {
    "mail": "gmail",
    "email": "gmail",
    "calendar": "google_calendar",
    "gcal": "google_calendar",
    "google calendar": "google_calendar",
    "notion": "notion",
    "github": "github",
    "slack": "slack",
    "linear": "linear",
}

READ_ACTIONS = {
    "read",
    "search",
    "list",
    "list_issues",
    "get",
    "notifications",
    "draft",
    "draft_email",
    "read_page",
}
WRITE_ACTIONS = {
    "send",
    "send_email",
    "send_message",
    "post",
    "create",
    "create_issue",
    "create_page",
    "schedule",
    "schedule_event",
    "add_event",
    "update",
    "delete",
    "archive",
    "file",
    "move",
    "upload",
}
_MCP_WRITE_RE = re.compile(
    r"(?:^|[_\W])(send|post|create|update|delete|remove|write|edit|move|share|upload|"
    r"schedule|comment|reply|merge|close|archive|set|add|run|execute)(?:[_\W]|$)",
    re.I,
)
_MCP_READ_RE = re.compile(
    r"(?:^|[_\W])(get|list|search|read|fetch|describe|query|find|show|view|lookup|"
    r"download|count)(?:[_\W]|$)",
    re.I,
)


def normalize_app(app: str) -> str:
    key = re.sub(r"\s+", " ", str(app or "").strip().lower())
    key = key.replace("-", "_")
    return _APP_ALIASES.get(key, key)


def normalize_action(action: str) -> str:
    return re.sub(r"[\s-]+", "_", str(action or "").strip().lower())


def is_write_action(action: str) -> bool:
    return normalize_action(action) in WRITE_ACTIONS


def mcp_needs_approval(tool_name: str) -> bool:
    if _MCP_WRITE_RE.search(tool_name):
        return True
    if _MCP_READ_RE.search(tool_name):
        return False
    return True


def app_configured(app: str) -> bool:
    app_key = normalize_app(app)
    if app_key not in BUILTIN_APPS:
        return False
    if app_key == "gmail":
        return all(
            os.environ.get(key, "").strip()
            for key in ("GMAIL_ADDRESS", "GMAIL_APP_PASSWORD")
        )
    tokens = {
        "slack": ("slack.json", ["SLACK_BOT_TOKEN", "SLACK_USER_TOKEN"]),
        "notion": ("notion.json", ["NOTION_TOKEN", "NOTION_API_KEY"]),
        "github": ("github.json", ["GITHUB_TOKEN"]),
        "linear": ("linear.json", ["LINEAR_API_KEY"]),
    }
    if app_key in tokens:
        filename, envs = tokens[app_key]
        return bool(_connector_token(filename, envs))
    if app_key == "google_calendar":
        return (
            bool(os.environ.get("GOOGLE_CLIENT_ID", "").strip())
            or (get_config_dir() / "connectors" / "gcalendar.json").is_file()
        )
    return False


def _connector_token(filename: str, envs: list[str]) -> str:
    for env_name in envs:
        token = os.environ.get(env_name, "").strip()
        if token:
            return token
    path = get_config_dir() / "connectors" / filename
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    return str(data.get("token") or data.get("api_key") or "").strip()


def _require(value: str, message: str) -> str:
    if not value:
        raise ValueError(message)
    return value


# ---- built-in app adapters -------------------------------------------------


def _gmail(action: str, params: dict[str, Any]) -> Any:
    from ultron.server import ultron_brain

    if action in {"read", "search", "list"}:
        limit = max(1, min(int(params.get("limit") or 5), 10))
        data = ultron_brain.check_email(limit)
        query = str(params.get("query") or "").strip().lower()
        if query:
            data["messages"] = [
                m
                for m in data.get("messages", [])
                if query in json.dumps(m, ensure_ascii=False).lower()
            ]
        return data
    if action not in {"draft", "draft_email", "send", "send_email"}:
        raise ValueError(f"Gmail does not support '{action}'.")
    to = _require(str(params.get("to") or "").strip(), "Gmail needs 'to'.")
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", to):
        raise ValueError("'to' must be a valid email address.")
    subject = str(params.get("subject") or "").strip()[:200]
    body = str(params.get("body") or "")
    if action in {"draft", "draft_email"}:
        return {
            "draft": {"to": to, "subject": subject, "body": body},
            "note": "Draft only. Use send_email after the user says yes to send.",
        }
    if not body.strip():
        raise ValueError("Gmail send needs a body.")
    ultron_brain.send_email(to, subject, body)
    return {"sent": True, "to": to, "subject": subject}


def _google_calendar(action: str, params: dict[str, Any]) -> Any:
    from ultron.server import assistant_tools

    if action in {"read", "list"}:
        return assistant_tools.calendar_events(
            str(params.get("day") or "today"), int(params.get("days") or 1)
        )
    if action in {"schedule", "schedule_event", "add_event"}:
        title = _require(
            str(params.get("title") or "").strip(), "An event needs a title."
        )
        start = _require(
            str(params.get("start") or "").strip(), "An event needs a start."
        )
        return assistant_tools.run(
            "add_calendar_event",
            {
                "title": title,
                "start": start,
                "minutes": int(params.get("minutes") or 60),
            },
            "schedule event",
        )
    raise ValueError(f"Google Calendar does not support '{action}'.")


def _slack_token() -> str:
    token = _connector_token("slack.json", ["SLACK_BOT_TOKEN", "SLACK_USER_TOKEN"])
    return _require(
        token,
        "Slack is not set up. Set SLACK_BOT_TOKEN or connect Slack in Data Sources.",
    )


def _slack_api(method: str, payload: dict[str, Any]) -> dict[str, Any]:
    resp = httpx.post(
        f"https://slack.com/api/{method}",
        headers={"Authorization": f"Bearer {_slack_token()}"},
        json=payload,
        timeout=20.0,
    )
    resp.raise_for_status()
    data = resp.json()
    if not data.get("ok"):
        raise RuntimeError(f"Slack API error: {data.get('error', 'unknown error')}")
    return data


def _slack_channel(name: str) -> str:
    key = str(name or "").strip().lstrip("#")
    if not key:
        raise ValueError("Slack needs a channel name or id.")
    if re.fullmatch(r"[CDG][A-Z0-9]{8,}", key):
        return key
    data = _slack_api(
        "conversations.list",
        {"limit": 200, "types": "public_channel,private_channel,im,mpim"},
    )
    for channel in data.get("channels", []):
        if channel.get("name") == key or channel.get("id") == key:
            return str(channel["id"])
    raise ValueError(f"Slack channel '{name}' was not found.")


def _slack(action: str, params: dict[str, Any]) -> Any:
    if action in {"read", "search", "list"}:
        channel = _slack_channel(str(params.get("channel") or ""))
        data = _slack_api(
            "conversations.history",
            {
                "channel": channel,
                "limit": max(1, min(int(params.get("limit") or 10), 50)),
            },
        )
        query = str(params.get("query") or "").strip().lower()
        messages = [
            {"user": m.get("user"), "text": m.get("text", ""), "ts": m.get("ts")}
            for m in data.get("messages", [])
        ]
        if query:
            messages = [m for m in messages if query in m["text"].lower()]
        return {"channel": channel, "messages": messages}
    if action in {"send", "post", "send_message"}:
        channel = _slack_channel(str(params.get("channel") or ""))
        text = _require(
            str(params.get("text") or params.get("message") or "").strip(),
            "Slack needs message text.",
        )
        data = _slack_api("chat.postMessage", {"channel": channel, "text": text})
        return {"sent": True, "channel": channel, "ts": data.get("ts")}
    raise ValueError(f"Slack does not support '{action}'.")


def _notion_headers(token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Notion-Version": "2022-06-28",
        "Content-Type": "application/json",
    }


def _notion_token() -> str:
    token = _connector_token("notion.json", ["NOTION_TOKEN", "NOTION_API_KEY"])
    return _require(
        token,
        "Notion is not set up. Set NOTION_TOKEN or connect Notion in Data Sources.",
    )


def _notion_title(page: dict[str, Any]) -> str:
    def plain(parts: Any) -> str:
        if not isinstance(parts, list):
            return ""
        return "".join(
            part.get("plain_text", "") for part in parts if isinstance(part, dict)
        )

    own_title = plain(page.get("title"))
    if own_title:
        return own_title
    props = page.get("properties") or {}
    for value in props.values():
        if isinstance(value, dict) and value.get("type") == "title":
            return plain(value.get("title"))
    return str(page.get("url") or page.get("id") or "")


def _notion(action: str, params: dict[str, Any]) -> Any:
    if action not in {
        "search",
        "read",
        "list",
        "read_page",
        "create",
        "create_page",
        "file",
    }:
        raise ValueError(f"Notion does not support '{action}'.")
    token = _notion_token()
    headers = _notion_headers(token)
    if action in {"search", "read", "list"}:
        body: dict[str, Any] = {
            "page_size": max(1, min(int(params.get("limit") or 10), 50))
        }
        query = str(params.get("query") or "").strip()
        if query:
            body["query"] = query
        resp = httpx.post(
            "https://api.notion.com/v1/search",
            headers=headers,
            json=body,
            timeout=30.0,
        )
        resp.raise_for_status()
        results = [
            {
                "id": item.get("id"),
                "title": _notion_title(item),
                "url": item.get("url"),
                "type": item.get("object"),
            }
            for item in resp.json().get("results", [])
        ]
        return {"results": results}
    if action == "read_page":
        page_id = _require(
            str(params.get("page_id") or "").strip(), "Notion needs page_id."
        )
        resp = httpx.get(
            f"https://api.notion.com/v1/blocks/{page_id}/children",
            headers=headers,
            params={"page_size": 100},
            timeout=30.0,
        )
        resp.raise_for_status()
        lines = []
        for block in resp.json().get("results", []):
            kind = block.get("type", "")
            payload = block.get(kind, {}) if isinstance(block.get(kind), dict) else {}
            parts = payload.get("rich_text", [])
            text = "".join(
                p.get("plain_text", "") for p in parts if isinstance(p, dict)
            )
            if text:
                lines.append(text)
        return {"page_id": page_id, "text": "\n".join(lines)}
    if action in {"create", "create_page", "file"}:
        parent_id = _require(
            str(params.get("parent_id") or "").strip(),
            "Notion page creation needs a parent_id page or database.",
        )
        parent_type = str(params.get("parent_type") or "page_id").strip()
        if parent_type not in {"page_id", "database_id"}:
            raise ValueError("Notion parent_type must be page_id or database_id.")
        title = _require(
            str(params.get("title") or "").strip(), "A Notion page needs a title."
        )
        content = str(params.get("content") or "").strip()
        children = [
            {
                "object": "block",
                "type": "paragraph",
                "paragraph": {
                    "rich_text": [{"type": "text", "text": {"content": line[:1900]}}]
                },
            }
            for line in content.splitlines()[:100]
            if line.strip()
        ]
        body = {
            "parent": {parent_type: parent_id},
            "properties": {
                "title": {
                    "title": [{"type": "text", "text": {"content": title[:1800]}}]
                }
            },
            "children": children,
        }
        resp = httpx.post(
            "https://api.notion.com/v1/pages",
            headers=headers,
            json=body,
            timeout=30.0,
        )
        resp.raise_for_status()
        result = resp.json()
        return {"created": True, "id": result.get("id"), "url": result.get("url")}


def _github_headers() -> dict[str, str]:
    token = _connector_token("github.json", ["GITHUB_TOKEN"])
    _require(
        token,
        "GitHub is not set up. Set GITHUB_TOKEN or connect GitHub in Data Sources.",
    )
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
    }


def _github(action: str, params: dict[str, Any]) -> Any:
    actions = {
        "read",
        "notifications",
        "list",
        "list_issues",
        "create",
        "create_issue",
        "file",
    }
    if action not in actions:
        raise ValueError(f"GitHub does not support '{action}'.")
    headers = _github_headers()
    if action in {"read", "notifications", "list"}:
        resp = httpx.get(
            "https://api.github.com/notifications",
            headers=headers,
            params={"per_page": max(1, min(int(params.get("limit") or 10), 50))},
            timeout=30.0,
        )
        resp.raise_for_status()
        return {
            "notifications": [
                {
                    "id": n.get("id"),
                    "repo": (n.get("repository") or {}).get("full_name", ""),
                    "title": (n.get("subject") or {}).get("title", ""),
                    "reason": n.get("reason", ""),
                    "type": (n.get("subject") or {}).get("type", ""),
                }
                for n in resp.json()
            ]
        }
    repo = str(params.get("repo") or "").strip()
    if repo and not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo):
        raise ValueError("GitHub repo must be 'owner/name'.")
    if action == "list_issues":
        _require(repo, "GitHub issues need 'repo' (owner/name).")
        resp = httpx.get(
            f"https://api.github.com/repos/{repo}/issues",
            headers=headers,
            params={
                "state": "open",
                "per_page": max(1, min(int(params.get("limit") or 10), 50)),
            },
            timeout=30.0,
        )
        resp.raise_for_status()
        return {
            "issues": [
                {
                    "number": i.get("number"),
                    "title": i.get("title", ""),
                    "url": i.get("html_url"),
                    "state": i.get("state"),
                }
                for i in resp.json()
                if "pull_request" not in i
            ]
        }
    if action in {"create", "create_issue", "file"}:
        _require(repo, "GitHub issue creation needs 'repo' (owner/name).")
        title = _require(
            str(params.get("title") or "").strip(), "An issue needs a title."
        )
        resp = httpx.post(
            f"https://api.github.com/repos/{repo}/issues",
            headers=headers,
            json={"title": title[:250], "body": str(params.get("body") or "")[:10000]},
            timeout=30.0,
        )
        resp.raise_for_status()
        result = resp.json()
        return {
            "created": True,
            "number": result.get("number"),
            "url": result.get("html_url"),
        }


def _linear_headers() -> dict[str, str]:
    token = _connector_token("linear.json", ["LINEAR_API_KEY"])
    _require(token, "Linear is not set up. Set LINEAR_API_KEY in the environment.")
    scheme = "Bearer " if token.startswith("lin_oauth_") else ""
    return {"Authorization": f"{scheme}{token}", "Content-Type": "application/json"}


def _linear_graphql(query: str, variables: dict[str, Any]) -> dict[str, Any]:
    resp = httpx.post(
        "https://api.linear.app/graphql",
        headers=_linear_headers(),
        json={"query": query, "variables": variables},
        timeout=30.0,
    )
    resp.raise_for_status()
    payload = resp.json()
    if payload.get("errors"):
        first = payload["errors"][0]
        raise RuntimeError(f"Linear API error: {first.get('message', first)}")
    return payload.get("data") or {}


def _linear(action: str, params: dict[str, Any]) -> Any:
    if action in {"list_issues", "read", "search", "list"}:
        query = """
        query AssignedIssues($first: Int!) {
          viewer { assignedIssues(first: $first) {
            nodes { identifier title url state { name } }
          } }
        }"""
        data = _linear_graphql(
            query, {"first": max(1, min(int(params.get("limit") or 10), 50))}
        )
        nodes = ((data.get("viewer") or {}).get("assignedIssues") or {}).get(
            "nodes"
        ) or []
        text = str(params.get("query") or "").strip().lower()
        if text:
            nodes = [
                n for n in nodes if text in json.dumps(n, ensure_ascii=False).lower()
            ]
        return {"issues": nodes}
    if action in {"create", "create_issue", "file"}:
        team_id = _require(
            str(params.get("team_id") or "").strip(), "Linear needs team_id."
        )
        title = _require(
            str(params.get("title") or "").strip(), "A Linear issue needs a title."
        )
        mutation = """
        mutation CreateIssue($teamId: String!, $title: String!, $description: String) {
          issueCreate(input: {teamId: $teamId, title: $title, description: $description}) {
            success
            issue { identifier title url }
          }
        }"""
        data = _linear_graphql(
            mutation,
            {
                "teamId": team_id,
                "title": title[:250],
                "description": str(
                    params.get("description") or params.get("body") or ""
                )[:10000],
            },
        )
        result = data.get("issueCreate") or {}
        if not result.get("success"):
            raise RuntimeError("Linear did not create the issue.")
        return {"created": True, "issue": result.get("issue")}
    raise ValueError(f"Linear does not support '{action}'.")


_ADAPTERS = {
    "gmail": _gmail,
    "google_calendar": _google_calendar,
    "slack": _slack,
    "notion": _notion,
    "github": _github,
    "linear": _linear,
}


def perform_app_action(app: str, action: str, params: dict[str, Any]) -> Any:
    """Run one app action. Write actions should only be called after approval."""
    app_key = normalize_app(app)
    action_key = normalize_action(action)
    if app_key not in _ADAPTERS:
        raise ValueError(
            f"Unknown app '{app}'. Built-in apps: {', '.join(sorted(_ADAPTERS))}."
        )
    if not isinstance(params, dict):
        raise ValueError("params must be an object.")
    return _ADAPTERS[app_key](action_key, params)


# ---- MCP tools (any MCP-compatible app) ------------------------------------


def _mcp_config():
    from ultron.core.config import load_config

    return getattr(load_config(), "mcp", None)


@contextmanager
def _loaded_mcp_tools() -> Iterator[list[Any]]:
    from ultron.mcp.loader import load_mcp_tools_from_config

    cfg = _mcp_config()
    if cfg is None or not getattr(cfg, "enabled", False):
        yield []
        return
    tools, clients = load_mcp_tools_from_config(cfg, config_dir=get_config_dir())
    try:
        yield tools
    finally:
        for client in clients:
            try:
                client.close()
            except Exception:  # noqa: BLE001 - best-effort cleanup
                pass


def list_mcp_tools() -> list[str]:
    """Return tool names discovered from configured MCP servers."""
    with _loaded_mcp_tools() as tools:
        return [tool.spec.name for tool in tools]


def call_mcp_tool(tool_name: str, arguments: dict[str, Any]) -> Any:
    """Run a tool from a configured MCP server."""
    name = str(tool_name or "").strip()
    if not name:
        raise ValueError("An MCP tool name is needed.")
    with _loaded_mcp_tools() as tools:
        match = [t for t in tools if t.spec.name == name]
        if not match:
            available = [t.spec.name for t in tools]
            if available:
                raise ValueError(
                    f"MCP tool '{name}' is not available. Try one of: "
                    + ", ".join(available[:20])
                )
            raise ValueError(
                f"MCP tool '{name}' is not available. Check the MCP server config."
            )
        result = match[0].execute(**(arguments if isinstance(arguments, dict) else {}))
        if not getattr(result, "success", True):
            raise RuntimeError(getattr(result, "content", "MCP tool failed."))
        return {"tool": name, "content": getattr(result, "content", "")}


# ---- watches ---------------------------------------------------------------


def _watch_db() -> Path:
    return get_config_dir() / "watches.db"


class WatchStore:
    """SQLite store for app watches and the items already alerted."""

    def __init__(self, db_path: str | Path | None = None) -> None:
        self._path = Path(db_path) if db_path else _watch_db()
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self._path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS watches (
                id TEXT PRIMARY KEY,
                app TEXT NOT NULL,
                keywords TEXT NOT NULL,
                description TEXT DEFAULT '',
                created_at REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS watch_seen (
                watch_id TEXT NOT NULL,
                item_key TEXT NOT NULL,
                seen_at REAL NOT NULL,
                PRIMARY KEY (watch_id, item_key)
            );
            """
        )
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def create(
        self, app: str, keywords: list[str], description: str = ""
    ) -> dict[str, Any]:
        app_key = normalize_app(app)
        if app_key not in {"gmail", "github"}:
            raise ValueError("Watches currently support gmail and github.")
        clean = [str(k).strip()[:80] for k in keywords if str(k).strip()]
        if not clean:
            raise ValueError("A watch needs at least one keyword.")
        watch_id = uuid.uuid4().hex[:10]
        self._conn.execute(
            "INSERT INTO watches (id, app, keywords, description, created_at) VALUES (?,?,?,?,?)",
            (
                watch_id,
                app_key,
                json.dumps(clean),
                str(description or "")[:200],
                time.time(),
            ),
        )
        self._conn.commit()
        return {
            "id": watch_id,
            "app": app_key,
            "keywords": clean,
            "description": str(description or "")[:200],
        }

    def list(self) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            "SELECT * FROM watches ORDER BY created_at"
        ).fetchall()
        out = []
        for row in rows:
            item = dict(row)
            try:
                item["keywords"] = json.loads(item.get("keywords") or "[]")
            except ValueError:
                item["keywords"] = []
            out.append(item)
        return out

    def remove(self, watch_id: str) -> bool:
        cur = self._conn.execute("DELETE FROM watches WHERE id = ?", (str(watch_id),))
        self._conn.execute(
            "DELETE FROM watch_seen WHERE watch_id = ?", (str(watch_id),)
        )
        self._conn.commit()
        return cur.rowcount > 0

    def seen(self, watch_id: str, item_key: str) -> bool:
        row = self._conn.execute(
            "SELECT 1 FROM watch_seen WHERE watch_id = ? AND item_key = ?",
            (watch_id, item_key),
        ).fetchone()
        return row is not None

    def mark_seen(self, watch_id: str, item_key: str) -> None:
        self._conn.execute(
            "INSERT OR IGNORE INTO watch_seen (watch_id, item_key, seen_at) VALUES (?,?,?)",
            (watch_id, item_key, time.time()),
        )
        self._conn.execute(
            "DELETE FROM watch_seen WHERE watch_id = ? AND item_key NOT IN "
            "(SELECT item_key FROM watch_seen WHERE watch_id = ? "
            "ORDER BY seen_at DESC LIMIT 1000)",
            (watch_id, watch_id),
        )
        self._conn.commit()


def watch_matches(keywords: list[str], text: str) -> bool:
    haystack = str(text or "").lower()
    return any(k and str(k).lower() in haystack for k in keywords)


def _default_watch_items(app: str) -> list[dict[str, str]]:
    if app == "gmail":
        from ultron.server import ultron_brain

        data = ultron_brain.check_email(10)
        items = []
        for message in data.get("messages", []):
            text = " ".join(
                str(message.get(k, "")) for k in ("from", "subject", "preview")
            )
            key = "|".join(
                str(message.get(k, "")) for k in ("from", "subject", "date", "preview")
            )[:300]
            items.append({"key": key, "text": text})
        return items
    if app == "github":
        data = _github("notifications", {"limit": 10})
        return [
            {
                "key": f"{n.get('id')}|{n.get('repo')}|{n.get('title')}",
                "text": f"{n.get('repo')} {n.get('title')} {n.get('reason')}",
            }
            for n in data.get("notifications", [])
        ]
    return []


def poll_watches(
    store: WatchStore | None = None,
    fetchers: dict[str, Callable[[], list[dict[str, str]]]] | None = None,
    notify: Callable[[str], None] | None = None,
) -> list[dict[str, Any]]:
    """Check all watches, mark new matches and push one alert per new item."""
    own_store = store is None
    store = store or WatchStore()
    alerts: list[dict[str, Any]] = []
    try:
        if notify is None:
            from ultron.server.assistant_tools import push_event

            notify = lambda text: push_event("important", text)  # noqa: E731
        for watch in store.list():
            app = watch["app"]
            fetcher = (fetchers or {}).get(app)
            try:
                items = fetcher() if fetcher else _default_watch_items(app)
            except Exception:  # noqa: BLE001 - one failing app must not stop others
                continue
            keywords = (
                watch.get("keywords") if isinstance(watch.get("keywords"), list) else []
            )
            for item in items or []:
                key = str(item.get("key") or item.get("text") or "")[:300]
                text = str(item.get("text") or "")
                if not key or not watch_matches(keywords, text):
                    continue
                if store.seen(watch["id"], key):
                    continue
                store.mark_seen(watch["id"], key)
                alert = {
                    "watch_id": watch["id"],
                    "app": app,
                    "text": text[:300],
                }
                alerts.append(alert)
                try:
                    notify(f"{app.title()}: {text[:200]}")
                except Exception:  # noqa: BLE001
                    pass
        return alerts
    finally:
        if own_store:
            store.close()


__all__ = [
    "BUILTIN_APPS",
    "READ_ACTIONS",
    "WRITE_ACTIONS",
    "WatchStore",
    "app_configured",
    "call_mcp_tool",
    "is_write_action",
    "list_mcp_tools",
    "mcp_needs_approval",
    "normalize_action",
    "normalize_app",
    "perform_app_action",
    "poll_watches",
    "watch_matches",
]

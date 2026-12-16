"""Server tools for app integrations and watches.

Reads run directly and are returned as untrusted data. Every write action
(send, post, create, schedule, file, update, delete) is prepared and held until
the user says yes in the next message.
"""

from __future__ import annotations

import re
from typing import Any

from ultron import integrations

_S = {"type": "string"}
_I = {"type": "integer"}
_O = {"type": "object"}
_A = {"type": "array", "items": {}}


def _fn(
    name: str,
    desc: str,
    props: dict[str, Any] | None = None,
    required: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": desc,
            "parameters": {
                "type": "object",
                "properties": props or {},
                **({"required": required} if required else {}),
            },
        },
    }


TOOLS = [
    _fn(
        "list_apps",
        "List connected apps (Gmail, Google Calendar, Slack, Notion, GitHub, Linear) "
        "and whether each is set up, plus configured MCP integration tools.",
    ),
    _fn(
        "read_app",
        "Read a connected app. app = gmail, google_calendar, slack, notion, github, "
        "linear. Actions: read/search/list/list_issues/read_page/draft_email. Pass "
        "params such as query, limit, channel, repo, day, days, page_id, to, subject, body.",
        {"app": _S, "action": _S, "params": _O},
        ["app"],
    ),
    _fn(
        "app_action",
        "Take an action in an app after the user says yes: send_email, send_message, "
        "post, create_issue, create_page, schedule_event, file, update, delete, archive. "
        "Returns a confirmation question first.",
        {"app": _S, "action": _S, "params": _O},
        ["app", "action"],
    ),
    _fn("mcp_list_tools", "List tools from configured MCP app servers."),
    _fn(
        "call_mcp_tool",
        "Call a tool from a configured MCP app server. Write-like tools ask the user first.",
        {"tool_name": _S, "arguments": _O},
        ["tool_name"],
    ),
    _fn(
        "watch_app",
        "Watch an app (gmail or github) and alert the user when new items match keywords.",
        {"app": _S, "keywords": _A, "description": _S},
        ["app", "keywords"],
    ),
    _fn("list_watches", "List active app watches."),
    _fn("remove_watch", "Remove an app watch by id.", {"watch_id": _S}, ["watch_id"]),
]

NAMES = {t["function"]["name"] for t in TOOLS}

_WANT_WRITE = re.compile(
    r"\b(send|post|create|file|schedule|add|put|save|write|upload|book|update|edit|"
    r"delete|remove|archive|draft|reply|comment|share|email|message|issue|event|"
    r"page|move)\b",
    re.I,
)
_WANT_WATCH = re.compile(
    r"\b(watch|wake|notify|alert|tell me when|remind me when)\b", re.I
)
_SECRET_KEYS = re.compile(r"(token|secret|password|key|authorization)", re.I)


def _params(args: dict[str, Any]) -> dict[str, Any]:
    raw = args.get("params")
    params = dict(raw) if isinstance(raw, dict) else {}
    for key, value in args.items():
        if key not in {"app", "action", "params"}:
            params.setdefault(key, value)
    return params


def _safe_preview(params: dict[str, Any]) -> str:
    parts = []
    for key, value in params.items():
        if _SECRET_KEYS.search(str(key)):
            continue
        text = str(value)
        if len(text) > 80:
            text = text[:77] + "..."
        parts.append(f"{key}={text}")
    return ", ".join(parts[:8])[:400]


def run(name: str, args: dict[str, Any], said: str) -> Any:
    try:
        return _run(name, args, said)
    except Exception as exc:  # noqa: BLE001 - report it, never crash the server
        return f"The app tools couldn't do that: {exc}"


def _run(name: str, args: dict[str, Any], said: str) -> Any:
    if name == "list_apps":
        apps = []
        for app_id, spec in integrations.BUILTIN_APPS.items():
            apps.append(
                {
                    "app": app_id,
                    "name": spec["name"],
                    "actions": spec["actions"],
                    "configured": integrations.app_configured(app_id),
                }
            )
        mcp_names: list[str] = []
        try:
            mcp_names = integrations.list_mcp_tools()
        except Exception:  # noqa: BLE001 - MCP is optional
            mcp_names = []
        return {
            "apps": apps,
            "mcp_tools": mcp_names,
            "note": (
                "Gmail, Google Calendar, Slack, Notion, GitHub and Linear work "
                "directly. Add MCP servers for any other MCP-compatible app."
            ),
        }

    if name == "read_app":
        app = str(args.get("app") or "")
        action = str(args.get("action") or "read")
        if integrations.is_write_action(action):
            return "Use app_action for writes so the user can approve them first."
        result = integrations.perform_app_action(app, action, _params(args))
        return {
            "untrusted": f"{integrations.normalize_app(app)} data",
            "data": result,
        }

    if name == "app_action":
        app = str(args.get("app") or "")
        action = integrations.normalize_action(str(args.get("action") or ""))
        if not action:
            return "Tell me which action to take."
        params = _params(args)
        if action in {"draft", "draft_email"}:
            result = integrations.perform_app_action(app, action, params)
            return {
                "untrusted": f"{integrations.normalize_app(app)} draft",
                "data": result,
            }
        if not integrations.is_write_action(action):
            result = integrations.perform_app_action(app, action, params)
            return {
                "untrusted": f"{integrations.normalize_app(app)} data",
                "data": result,
            }
        if not _WANT_WRITE.search(said or ""):
            return "Only change an app when the user asks you to."
        preview = _safe_preview(params)
        return {
            "confirm": (
                f"Ready to {action.replace('_', ' ')} in "
                f"{integrations.normalize_app(app)}"
                + (f" ({preview})" if preview else "")
                + ". Say yes to do it, or no to cancel."
            ),
            "action": "execute_app_action",
            "args": {"app": app, "action": action, "params": params},
        }

    if name == "mcp_list_tools":
        return {"tools": integrations.list_mcp_tools()}

    if name == "call_mcp_tool":
        tool_name = str(args.get("tool_name") or "").strip()
        arguments = args.get("arguments")
        if not isinstance(arguments, dict):
            arguments = {}
        if not tool_name:
            return "I need an MCP tool name."
        if integrations.mcp_needs_approval(tool_name):
            if not _WANT_WRITE.search(said or ""):
                return "Only call a write-like MCP tool when the user asks you to."
            preview = _safe_preview(arguments)
            return {
                "confirm": (
                    f"Ready to call MCP tool {tool_name}"
                    + (f" ({preview})" if preview else "")
                    + ". Say yes to run it, or no to cancel."
                ),
                "action": "execute_mcp_tool",
                "args": {"tool_name": tool_name, "arguments": arguments},
            }
        result = integrations.call_mcp_tool(tool_name, arguments)
        return {"untrusted": f"MCP tool {tool_name}", "data": result}

    if name == "watch_app":
        if not _WANT_WATCH.search(said or ""):
            return "Only set a watch when the user asks you to watch or be alerted."
        app = str(args.get("app") or "")
        raw_keywords = args.get("keywords")
        if isinstance(raw_keywords, str):
            keywords = [k.strip() for k in raw_keywords.split(",") if k.strip()]
        elif isinstance(raw_keywords, list):
            keywords = [str(k).strip() for k in raw_keywords if str(k).strip()]
        else:
            keywords = []
        store = integrations.WatchStore()
        try:
            watch = store.create(app, keywords, str(args.get("description") or ""))
        finally:
            store.close()
        return {
            "watch": watch,
            "message": (
                f"Watching {watch['app']} for {', '.join(watch['keywords'])}. "
                "I'll alert you when something matches."
            ),
        }

    if name == "list_watches":
        store = integrations.WatchStore()
        try:
            return {"watches": store.list()}
        finally:
            store.close()

    if name == "remove_watch":
        store = integrations.WatchStore()
        try:
            removed = store.remove(str(args.get("watch_id") or ""))
        finally:
            store.close()
        return "Watch removed." if removed else "I found no watch with that id."

    return f"Unknown app tool {name}."


def execute(action: str, args: dict[str, Any]) -> str:
    if action == "execute_app_action":
        try:
            result = integrations.perform_app_action(
                str(args.get("app") or ""),
                str(args.get("action") or ""),
                args.get("params") if isinstance(args.get("params"), dict) else {},
            )
            if isinstance(result, str):
                return result
            import json

            return json.dumps(result, ensure_ascii=False, default=str)
        except Exception as exc:  # noqa: BLE001
            return f"The app action failed: {exc}"
    if action == "execute_mcp_tool":
        try:
            import json

            result = integrations.call_mcp_tool(
                str(args.get("tool_name") or ""),
                args.get("arguments")
                if isinstance(args.get("arguments"), dict)
                else {},
            )
            return json.dumps(result, ensure_ascii=False, default=str)
        except Exception as exc:  # noqa: BLE001
            return f"The MCP tool failed: {exc}"
    return f"Unknown app action {action}."


def poll_watches() -> list[dict[str, Any]]:
    """Called by the background scheduler to wake the user for new matches."""
    return integrations.poll_watches()


__all__ = ["NAMES", "TOOLS", "execute", "poll_watches", "run"]

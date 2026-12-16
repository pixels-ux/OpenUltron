"""Server tools for conversation history: search, daily thread and forget."""

from __future__ import annotations

import re
from datetime import date
from typing import Any

from ultron.sessions.store import ConversationStore

_S = {"type": "string"}
_I = {"type": "integer"}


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
        "search_conversations",
        "Search past conversations for a word or phrase.",
        {"query": _S, "limit": _I},
        ["query"],
    ),
    _fn(
        "read_thread",
        "Read back a conversation thread. Use conversation_id, or leave it empty "
        "for today's messages. day is YYYY-MM-DD (default today).",
        {"conversation_id": _S, "day": _S, "limit": _I},
    ),
    _fn(
        "list_conversations",
        "List recent conversations.",
        {"limit": _I},
    ),
    _fn(
        "forget_conversations",
        "Delete past conversation messages matching a phrase, or a whole conversation.",
        {"query": _S, "conversation_id": _S},
    ),
]

NAMES = {t["function"]["name"] for t in TOOLS}

_WANT_FORGET = re.compile(r"\b(forget|delete|remove|erase|clear|bhool)\b", re.I)


def _store() -> ConversationStore:
    return ConversationStore()


def daily_recap() -> str:
    """Short recap of today's thread, or the latest thread if today is empty."""
    store = _store()
    try:
        items = store.today_thread()
        if not items:
            recent = store.recent(limit=1)
            if recent:
                conv = store.get(str(recent[0]["id"]), 40)
                items = list((conv or {}).get("messages") or [])
    finally:
        store.close()
    if not items:
        return ""
    lines = []
    for item in items[-12:]:
        who = "You" if item["role"] == "user" else "Ultron"
        text = re.sub(r"\s+", " ", item["content"]).strip()[:180]
        if text:
            lines.append(f"{who}: {text}")
    if not lines:
        return ""
    return "Today's thread: " + " | ".join(lines)


def run(name: str, args: dict[str, Any], said: str) -> Any:
    try:
        return _run(name, args, said)
    except Exception as exc:  # noqa: BLE001 - report it, never crash the server
        return f"The history tools couldn't do that: {exc}"


def _run(name: str, args: dict[str, Any], said: str) -> Any:
    if name == "search_conversations":
        store = _store()
        try:
            results = store.search(
                str(args.get("query") or ""), int(args.get("limit") or 10)
            )
        finally:
            store.close()
        return {"untrusted": "past conversations", "data": {"results": results}}

    if name == "read_thread":
        store = _store()
        try:
            conversation_id = str(args.get("conversation_id") or "").strip()
            if conversation_id:
                conv = store.get(conversation_id, int(args.get("limit") or 200))
                if conv is None:
                    return "I found no conversation with that id."
                data: Any = conv
            else:
                day = str(args.get("day") or "").strip()
                data = {
                    "day": day or date.today().isoformat(),
                    "messages": store.today_thread(
                        day or None, int(args.get("limit") or 60)
                    ),
                }
        finally:
            store.close()
        return {"untrusted": "past conversations", "data": data}

    if name == "list_conversations":
        store = _store()
        try:
            items = store.recent(int(args.get("limit") or 20))
        finally:
            store.close()
        return {"conversations": items}

    if name == "forget_conversations":
        if not _WANT_FORGET.search(said or ""):
            return "Only forget conversations when the user asks."
        query = str(args.get("query") or "").strip()
        conversation_id = str(args.get("conversation_id") or "").strip()
        if not query and not conversation_id:
            return "Say which conversation or phrase to forget."
        store = _store()
        try:
            count = store.forget(query=query, conversation_id=conversation_id)
        finally:
            store.close()
        return (
            f"Forgot {count} message(s) from your conversation history."
            if count
            else "I found nothing in your conversation history like that."
        )

    return f"Unknown history tool {name}."


def execute(action: str, args: dict[str, Any]) -> str:
    return f"Unknown history action {action}."


__all__ = ["NAMES", "TOOLS", "daily_recap", "execute", "run"]

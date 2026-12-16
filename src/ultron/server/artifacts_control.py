"""Server tools for artifacts: docs, slides, sheets, dashboards, media, PDFs.

Tools are local and return a JSON summary with the artifact id and share link.
Sending an artifact by email always asks the user first (confirm) and runs in
execute() only after a yes.
"""

from __future__ import annotations

import re
from typing import Any

from ultron import artifacts

_S = {"type": "string"}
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
        "make_doc",
        "Make a document (HTML) with a title and content or sections.",
        {"title": _S, "content": _S, "sections": _A},
        ["title"],
    ),
    _fn(
        "make_slides",
        "Make a slide deck (HTML) from slides [{title, bullets}] or content split by ---.",
        {"title": _S, "slides": _A, "content": _S},
        ["title"],
    ),
    _fn(
        "make_spreadsheet",
        "Make a spreadsheet (CSV) from rows and optional columns.",
        {"title": _S, "rows": _A, "columns": _A},
        ["title", "rows"],
    ),
    _fn(
        "make_dashboard",
        "Make a dashboard (HTML) from metrics [{label,value,unit,delta}].",
        {"title": _S, "metrics": _A, "content": _S},
        ["title", "metrics"],
    ),
    _fn(
        "make_whiteboard",
        "Make a whiteboard diagram (SVG) from nodes and edges.",
        {"title": _S, "nodes": _A, "edges": _A},
        ["title", "nodes"],
    ),
    _fn(
        "make_design",
        "Make a design graphic (SVG) from a title, subtitle and colors.",
        {"title": _S, "subtitle": _S, "accent": _S, "background": _S},
        ["title"],
    ),
    _fn(
        "make_pdf",
        "Make a PDF document from a title and text content.",
        {"title": _S, "content": _S},
        ["title", "content"],
    ),
    _fn(
        "edit_image",
        "Edit a local image with crop, resize, rotate, grayscale, blur, brightness, "
        "contrast, flip or text operations. Saves a new PNG artifact.",
        {"source_path": _S, "operations": _A, "title": _S},
        ["source_path", "operations"],
    ),
    _fn("list_artifacts", "List recent generated artifacts and their share links."),
    _fn(
        "share_artifact",
        "Share an artifact by link or by email (email asks the user first).",
        {"artifact_id": _S, "via": _S, "to": _S, "note": _S},
        ["artifact_id"],
    ),
]

NAMES = {t["function"]["name"] for t in TOOLS}


def _meta(artifact_id: str) -> dict[str, Any] | None:
    store = artifacts.ArtifactStore()
    try:
        return store.get(artifact_id) or store.by_token(artifact_id)
    finally:
        store.close()


def _result(meta: dict[str, Any]) -> dict[str, Any]:
    return {
        "artifact": meta,
        "message": (
            f"Made '{meta['title']}' ({meta['kind']}). "
            f"Open or share it: {meta['share_url']}"
        ),
    }


def run(name: str, args: dict[str, Any], said: str) -> Any:
    try:
        return _run(name, args, said)
    except Exception as exc:  # noqa: BLE001 - report it, never crash the server
        return f"The document tools couldn't do that: {exc}"


def _run(name: str, args: dict[str, Any], said: str) -> Any:
    if name == "make_doc":
        return _result(
            artifacts.create_artifact(
                "doc",
                str(args.get("title") or ""),
                content=args.get("content"),
                sections=args.get("sections"),
            )
        )
    if name == "make_slides":
        return _result(
            artifacts.create_artifact(
                "slides",
                str(args.get("title") or ""),
                slides=args.get("slides"),
                content=args.get("content"),
            )
        )
    if name == "make_spreadsheet":
        return _result(
            artifacts.create_artifact(
                "sheets",
                str(args.get("title") or ""),
                rows=args.get("rows"),
                columns=args.get("columns"),
            )
        )
    if name == "make_dashboard":
        return _result(
            artifacts.create_artifact(
                "dashboard",
                str(args.get("title") or ""),
                metrics=args.get("metrics"),
                content=args.get("content") or "",
            )
        )
    if name == "make_whiteboard":
        return _result(
            artifacts.create_artifact(
                "whiteboard",
                str(args.get("title") or ""),
                nodes=args.get("nodes"),
                edges=args.get("edges"),
            )
        )
    if name == "make_design":
        return _result(
            artifacts.create_artifact(
                "design",
                str(args.get("title") or ""),
                subtitle=args.get("subtitle") or "",
                accent=args.get("accent") or "#ff6a5c",
                background=args.get("background") or "#101218",
            )
        )
    if name == "make_pdf":
        return _result(
            artifacts.create_artifact(
                "pdf",
                str(args.get("title") or ""),
                content=args.get("content"),
            )
        )
    if name == "edit_image":
        return _result(
            artifacts.edit_image(
                str(args.get("source_path") or ""),
                args.get("operations")
                if isinstance(args.get("operations"), list)
                else [],
                title=str(args.get("title") or ""),
            )
        )
    if name == "list_artifacts":
        store = artifacts.ArtifactStore()
        try:
            return {"artifacts": store.list(int(args.get("limit") or 50))}
        finally:
            store.close()
    if name == "share_artifact":
        artifact_id = str(args.get("artifact_id") or "").strip()
        meta = _meta(artifact_id)
        if meta is None:
            return "I found no artifact with that id."
        via = str(args.get("via") or "link").strip().lower()
        if via not in {"link", "email"}:
            return "via must be 'link' or 'email'."
        if not re.search(r"\b(share|send|email|link)\b", said or "", re.I):
            return "Only share an artifact when the user asks you to."
        if via == "link":
            return {
                "shared": True,
                "via": "link",
                "title": meta["title"],
                "url": meta["share_url"],
            }
        to = str(args.get("to") or "").strip()
        if not artifacts.email_valid(to):
            return "Give a valid email address to share by email."
        note = str(args.get("note") or "")[:500]
        return {
            "confirm": (
                f"Share '{meta['title']}' with {to} by email? "
                f"Link: {meta['share_url']}. Say yes to send, or no to cancel."
            ),
            "action": "send_artifact_email",
            "args": {"artifact_id": meta["id"], "to": to, "note": note},
        }
    return f"Unknown artifact tool {name}."


def execute(action: str, args: dict[str, Any]) -> str:
    if action == "send_artifact_email":
        try:
            meta = _meta(str(args.get("artifact_id") or ""))
            if meta is None:
                return "That artifact is gone; I can't share it."
            to = str(args.get("to") or "").strip()
            if not artifacts.email_valid(to):
                return "That email address is not valid."
            from ultron.server.ultron_brain import send_email

            note = str(args.get("note") or "").strip()
            body = f"I'm sharing '{meta['title']}' with you:\n{meta['share_url']}\n" + (
                f"\n{note}\n" if note else ""
            )
            send_email(to, f"Shared: {meta['title']}", body)
            return f"Shared '{meta['title']}' with {to}."
        except Exception as exc:  # noqa: BLE001
            return f"I couldn't share that by email: {exc}"
    return f"Unknown artifact action {action}."


__all__ = ["NAMES", "TOOLS", "execute", "run"]

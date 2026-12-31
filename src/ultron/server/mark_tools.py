"""Mark-LVIII feature tools wired into Ultron's existing tool registry.

New tools sit beside Ultron's own tools; no existing tool is replaced.
"""
from __future__ import annotations

import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from ultron.core.paths import get_config_dir
from ultron.mark_features import outcome

_LOCK = threading.Lock()
_ENGINE = None


def _fn(name: str, description: str, properties: dict[str, Any] | None = None,
        required: list[str] | None = None) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": properties or {},
                "required": required or [],
            },
        },
    }


_S = {"type": "string"}
_I = {"type": "integer"}
_B = {"type": "boolean"}

TOOLS = [
    _fn(
        "window_control",
        "Act on a named app's windows without using keyboard shortcuts. Actions: list, focus, "
        "minimize, maximize, restore, snap_left, snap_right, move_to_monitor (with monitor), "
        "volume (with value 0-100/mute/unmute; Windows only), close_others (with keep list; "
        "needs force=true after the user confirms).",
        {
            "action": _S, "app": _S, "app_name": _S, "monitor": _S,
            "value": {"type": ["string", "integer"]},
            "keep": {"type": "array", "items": {"type": "string"}},
            "force": _B,
        },
        ["action"],
    ),
    _fn(
        "list_installed_apps",
        "List or search programs installed on this computer using the system's own app list. "
        "Use before open_app when unsure of the exact app name.",
        {"query": _S, "limit": _I},
    ),
    _fn(
        "routines",
        "Manage routines: things the assistant does on its own. Actions: list, add, update, "
        "remove, run_now, quiet_hours. For add: kind is say/prompt/task and text is what to say "
        "or do. When: 'at' (YYYY-MM-DD HH:MM), 'time' (HH:MM, optional days 1-7), 'monthly_day'+"
        "'time', 'every_minutes' (+'between' HH:MM-HH:MM), or on=startup|idle. quiet_hours uses "
        "between='HH:MM-HH:MM' (empty turns it off).",
        {
            "action": _S, "id": _S, "name": _S, "kind": _S, "text": _S,
            "at": _S, "time": _S, "days": {"type": ["string", "array"]},
            "monthly_day": _I, "every_minutes": _I, "between": _S,
            "on": _S, "idle_minutes": _I, "cooldown_minutes": _I,
            "enabled": _B, "quiet": _B, "deliver": _S, "agent": _S, "minutes": _I,
            "builtin": _S,
        },
        ["action"],
    ),
    _fn(
        "close_app_by_name",
        "Close a running app politely by its name (asks the app's own windows to close; never "
        "targets Ultron). Requires the user to have asked to close it.",
        {"name": _S},
        ["name"],
    ),
]
NAMES = {t["function"]["name"] for t in TOOLS}


class _RoutineHost:
    """Deliver routine actions to Ultron's existing event queue."""

    def __init__(self) -> None:
        self._last_activity = time.monotonic()

    def ready(self) -> bool:
        return True

    def idle_seconds(self) -> float:
        return max(0.0, time.monotonic() - self._last_activity)

    def say(self, text: str) -> None:
        from ultron.server import assistant_tools

        assistant_tools.push_event("routine", text)

    def prompt(self, text: str) -> None:
        from ultron.server import assistant_tools

        assistant_tools.push_event("routine_prompt", text)

    def builtin(self, name: str, options: dict[str, Any]) -> None:
        from ultron.server import assistant_tools

        if name == "briefing":
            assistant_tools.push_event("routine", "Morning briefing is due.")
        elif name == "checkin":
            choice = (options.get("focuses") or ["Time for a quick check-in."])[0]
            assistant_tools.push_event("routine_prompt", str(choice))
        elif name == "news_watch":
            topic = options.get("news_topic") or "top world news today"
            assistant_tools.push_event("routine_prompt", f"Check {topic} and report anything new.")
        else:
            assistant_tools.push_event("routine", f"Built-in routine: {name}")

    def start_task(self, text: str, agent: str, minutes: int, deliver: str) -> None:
        from ultron.server import assistant_tools

        assistant_tools.push_event("routine_prompt", str(text))

    def log(self, message: str) -> None:
        pass


def _routines_engine():
    global _ENGINE
    with _LOCK:
        if _ENGINE is None:
            from ultron.mark_features.routines.engine import RoutineEngine

            path = Path(get_config_dir()) / "routines.json"
            eng = RoutineEngine(path, _RoutineHost(), autostart=False)
            if not eng.seeded:
                for name, builtin, trigger, opts in (
                    ("Opening briefing", "briefing", {"type": "startup"},
                     {"news": True, "news_topic": "top world news today", "extra": ""}),
                    ("Check-in", "checkin", {"type": "idle", "minutes": 15, "cooldown": 20},
                     {"focuses": ["The user's active projects or goals, if any are stored."]}),
                    ("News watch", "news_watch",
                     {"type": "time", "rule": {"type": "interval", "minutes": 30,
                                               "start": "00:00", "end": "23:59"}},
                     {"news_topic": "top world news today"}),
                ):
                    if eng.find_builtin(builtin) is None:
                        eng.add(name=name, kind="builtin", builtin=builtin, trigger=trigger,
                                system=True, quiet=builtin != "briefing",
                                enabled=builtin == "briefing", options=opts)
                eng.mark_seeded()
            eng.start()
            _ENGINE = eng
        return _ENGINE


def _trigger(a: dict[str, Any]) -> dict[str, Any] | None:
    from ultron.mark_features.routines import rules as R

    on = str(a.get("on") or "").strip().lower()
    if on == "startup":
        return {"type": "startup"}
    if on == "idle":
        return {"type": "idle", "minutes": int(a.get("idle_minutes") or 15),
                "cooldown": int(a.get("cooldown_minutes") or 20)}
    if any(a.get(k) for k in ("at", "time", "monthly_day", "every_minutes")):
        return {"type": "time",
                "rule": R.rule_from_args(a, datetime.now().astimezone().tzinfo)}
    return None


def _row(eng: Any, r: dict[str, Any]) -> str:
    nxt = ""
    if r["trigger"]["type"] == "time" and r.get("next_ts"):
        nxt = " next " + datetime.fromtimestamp(r["next_ts"]).strftime("%Y-%m-%d %H:%M")
    what = r["builtin"] if r["kind"] == "builtin" else r["kind"]
    text = f' "{r["text"][:70]}"' if r.get("text") else ""
    return (f"{r['id']} [{'on' if r['enabled'] else 'off'}] {r['name']} ({what}) "
            f"{eng.describe(r)}{nxt}{text}")


def _routines(a: dict[str, Any]) -> str:
    eng = _routines_engine()
    action = str(a.get("action") or "list").strip().lower()
    try:
        if action == "list":
            rows = [_row(eng, r) for r in eng.list()]
            quiet = eng.quiet_hours()
            return "\n".join(rows + [f"quiet hours: {quiet or 'off'}"]) if rows else "No routines."
        if action == "add":
            kind = str(a.get("kind") or "").strip().lower()
            if kind not in ("say", "prompt", "task"):
                return outcome.ask("routines", "kind must be say, prompt or task")
            trigger = _trigger(a)
            if trigger is None:
                return outcome.failed("routines", "say when: at, time (+ days), monthly_day, "
                                                  "every_minutes, or on=startup|idle")
            r = eng.add(name=a.get("name") or a.get("text") or "", kind=kind,
                        text=a.get("text") or "", trigger=trigger,
                        deliver=a.get("deliver") or "voice", agent=a.get("agent") or "general",
                        minutes=a.get("minutes") or 10, quiet=a.get("quiet"))
            return outcome.done("routines", id=r["id"], name=r["name"], when=eng.describe(r),
                                next=datetime.fromtimestamp(r["next_ts"]).strftime("%Y-%m-%d %H:%M")
                                if r.get("next_ts") else None)
        if action == "quiet_hours":
            return outcome.done("routines", quiet_hours=eng.set_quiet_hours(a.get("between") or "") or "off")
        rid = str(a.get("id") or "").strip()
        if not rid and a.get("builtin"):
            found = eng.find_builtin(str(a["builtin"]).strip().lower())
            rid = found["id"] if found else ""
        if not rid:
            return outcome.failed("routines", "which routine? give its id or builtin")
        if action == "update":
            fields = {k: a[k] for k in ("name", "text", "deliver", "agent", "minutes",
                                        "quiet", "enabled") if a.get(k) is not None}
            trigger = _trigger(a)
            if trigger:
                fields["trigger"] = trigger
            if not fields:
                return outcome.failed("routines", "update needs something to change")
            r = eng.update(rid, **fields)
            return outcome.done("routines", id=r["id"], name=r["name"], enabled=r["enabled"],
                                when=eng.describe(r), changed=",".join(fields))
        if action == "remove":
            return outcome.done("routines", removed=rid) if eng.remove(rid) else \
                outcome.failed("routines", "no routine with that id")
        if action == "run_now":
            return outcome.done("routines", id=rid, result=eng.run_now(rid))
        return outcome.failed("routines", f"unknown action '{action}'")
    except ValueError as e:
        return outcome.failed("routines", str(e))


def run(name: str, args: dict[str, Any], said: str = "") -> Any:
    from ultron.mark_features import desktop_actions

    if name == "window_control":
        from ultron.mark_features.window_control import window_control

        return window_control(args or {})
    if name == "list_installed_apps":
        return desktop_actions.list_installed(str(args.get("query") or ""),
                                              int(args.get("limit") or 20))
    if name == "routines":
        return _routines(args or {})
    if name == "close_app_by_name":
        text = str(args.get("name") or "")
        import re

        if not re.search(r"\b(close|quit|kill|shut|band|bnd)\w*", said or "", re.I):
            return "Only close an app when the user asks to close it."
        return desktop_actions.close_app_by_name(text)
    return outcome.failed(name, "unknown tool")

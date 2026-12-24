"""Ultron assistant tools: memory, reminders, calendar, morning brief, screen
reading, media/volume/brightness, files, clipboard, lock and power.

Same interface as pc_control: TOOLS, NAMES, run(name, args, said) and
execute(action, args) for actions the user approved.

Safety (OWASP LLM01/LLM06, memory poisoning):
- Tools that store or read something personal (remember, reminders, clipboard,
  screen) only run when the user's own words ask for it (`said`), so text
  injected through a web page, email or calendar invite can't trigger them.
- Screen reading uses the LOCAL vision model only: screenshots never leave the PC.
- Files: only the user's own folders are searched, secret-looking files are
  never listed, only files from the last search can be opened, and opening a
  program/script or moving a file needs a yes.
- Power actions (sleep/restart/shut down) need a yes; lock does not.
"""

from __future__ import annotations

import base64
import ctypes
import io
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
from collections import deque
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx
import tomllib

from ultron.core.paths import get_config_dir
from ultron.power_mode import battery_percent, meeting_mode, on_battery, profile
from ultron.server.ultron_safety import _lock, db, looks_secret

logger = logging.getLogger(__name__)
# httpx logs every request URL at INFO; Telegram URLs contain the bot token.
logging.getLogger("httpx").setLevel(logging.WARNING)

LOCAL_URL = os.environ.get("OLLAMA_HOST", "http://localhost:11434").rstrip("/")
VISION_MODEL = os.environ.get("ULTRON_VISION_MODEL", "qwen3.5:2b")
# Loading the model takes ~17-50 s; kept loaded it answers in ~5 s. It holds
# ~2.7 GB of the GPU's 4 GB while loaded. ponytail: "-1" (always loaded) by
# default; set ULTRON_VISION_KEEP=30m to free the GPU for games after 30 idle minutes.
VISION_KEEP: Any = os.environ.get("ULTRON_VISION_KEEP", "-1")
VISION_KEEP = (
    int(VISION_KEEP) if VISION_KEEP.lstrip("-").isdigit() else VISION_KEEP
)  # Ollama wants -1 as a number


def _vision_keep() -> Any:
    """Env override if set; otherwise the time set by the power mode.

    On battery the local vision model is unloaded right after a screen read,
    so it does not use GPU and battery while idle.
    """
    if os.environ.get("ULTRON_VISION_KEEP"):
        return VISION_KEEP
    if on_battery():
        return "0"
    return profile()["vision_keep_alive"]


def _fn(
    name: str,
    desc: str,
    props: dict[str, Any] | None = None,
    required: list[str] | None = None,
) -> dict:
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


_S = {"type": "string"}
_I = {"type": "integer"}

TOOLS = [
    _fn(
        "remember",
        "Save a fact the user explicitly asked you to remember (e.g. 'remember I live in Pune').",
        {"fact": _S},
        ["fact"],
    ),
    _fn(
        "forget",
        "Delete a remembered fact the user asked you to forget.",
        {"fact": _S},
        ["fact"],
    ),
    _fn("recall", "List everything the user asked you to remember."),
    _fn(
        "set_reminder",
        "Set a reminder/alarm. Give 'at' as local 'YYYY-MM-DD HH:MM' OR 'in_minutes'.",
        {"text": _S, "at": _S, "in_minutes": _I},
        ["text"],
    ),
    _fn("list_reminders", "List upcoming reminders."),
    _fn(
        "cancel_reminder",
        "Cancel a reminder by its id or words.",
        {"id_or_text": _S},
        ["id_or_text"],
    ),
    _fn(
        "calendar_events",
        "The user's Google Calendar events for a day ('today', 'tomorrow' or YYYY-MM-DD).",
        {"day": _S, "days": _I},
    ),
    _fn(
        "add_calendar_event",
        "Add an event to the user's Google Calendar (opens it pre-filled; the user clicks Save). "
        "'start' is local 'YYYY-MM-DD HH:MM'.",
        {"title": _S, "start": _S, "minutes": _I},
        ["title", "start"],
    ),
    _fn(
        "morning_brief",
        "Everything for a morning brief: weather, unread mail, today's calendar, reminders and top news.",
        {
            "city": {
                "type": "string",
                "description": "User's home city if known from memory",
            }
        },
    ),
    _fn(
        "read_screen",
        "Look at the user's screen (local vision model, private) and answer a question about it.",
        {"question": _S},
    ),
    _fn(
        "media_control",
        "Control music/video and volume: play_pause, next, previous, stop, mute, volume_up, "
        "volume_down, or set_volume with level 0-100.",
        {"action": _S, "level": _I},
        ["action"],
    ),
    _fn("set_brightness", "Set screen brightness 0-100.", {"level": _I}, ["level"]),
    _fn(
        "find_files",
        "Find files in the user's Desktop/Documents/Downloads/Pictures/Videos/Music, newest first. "
        "name = words in the file name (may be empty), kind = extension like pdf/jpg/docx, folder = e.g. Downloads.",
        {"name": _S, "kind": _S, "folder": _S},
    ),
    _fn(
        "open_file",
        "Open a file from the last find_files result by its number.",
        {"number": _I},
        ["number"],
    ),
    _fn(
        "move_file",
        "Move a file from the last find_files result into Desktop/Documents/Downloads/Pictures/Videos/Music "
        "(asks the user first).",
        {"number": _I, "to_folder": _S},
        ["number", "to_folder"],
    ),
    _fn(
        "create_docx",
        "Create a real Microsoft Word (.docx) document in a folder inside the user's home folder. "
        "Use when the user asks to write a document or report and save it. Content can use simple "
        "Markdown: '# ' heading, '## ' subheading, '- ' bullet, and blank lines. "
        "filename = the exact name the user asked for (add .docx if missing); if none, use a short "
        "title-based name. folder = folder inside the user's home folder (default Documents).",
        {"title": _S, "content": _S, "filename": _S, "folder": _S},
        ["title", "content", "filename"],
    ),
    _fn(
        "write_file",
        "Create or overwrite a text or code file in a folder inside the user's home folder. "
        "Asks before replacing an existing file.",
        {"filename": _S, "content": _S, "folder": _S},
        ["filename", "content"],
    ),
    _fn(
        "read_document",
        "Read the text of a document from the last find_files result by its number. "
        "Supports Word .docx, PDF, and text/markdown/csv files. Use to review downloaded documents.",
        {"number": _I, "max_chars": _I},
        ["number"],
    ),
    _fn(
        "organize_files",
        "Organize files directly inside a folder into category subfolders "
        "(Documents, Images, Videos, Audio, Archives, Installers, Code, Other). "
        "Shows the plan and asks the user to confirm before moving files.",
        {"folder": _S},
    ),
    _fn(
        "read_clipboard",
        "Read the text the user copied (only when they ask about what they copied).",
    ),
    _fn("lock_pc", "Lock the PC now."),
    _fn(
        "power",
        "Sleep, restart or shut down the PC (asks the user first).",
        {"action": _S},
        ["action"],
    ),
]
NAMES = {t["function"]["name"] for t in TOOLS}


def _asked(said: str, pattern: str) -> bool:
    return re.search(pattern, said or "", re.I) is not None


def _untrusted(source: str, data: Any) -> dict[str, Any]:
    return {"untrusted": source, "data": data}


# -- memory --------------------------------------------------------------------


def memory_facts(limit: int = 40) -> list[str]:
    with _lock, db() as con:
        return [
            r[0]
            for r in con.execute(
                "SELECT fact FROM memory ORDER BY id DESC LIMIT ?", (limit,)
            )
        ]


# -- reminders + events ----------------------------------------------------------
# Events (fired reminders, the morning brief) wait here until the HUD or the
# desktop app picks them up to speak them; Telegram gets them immediately.
_EVENTS: deque[dict[str, Any]] = deque(maxlen=50)
_HUD_LISTENING = {"at": 0.0, "seen": 0.0, "listen": 0.0, "settings": 0.0}
_WATCH_POLL_LOCK = threading.Lock()


def push_event(kind: str, text: str) -> None:
    _EVENTS.append({"kind": kind, "text": text, "ts": time.time()})


def request_hud_listen() -> bool:
    """Ask the HUD to turn its microphone on. True means a HUD polled recently."""
    if meeting_mode():
        _HUD_LISTENING["listen"] = 0.0
        return False
    now = time.time()
    _HUD_LISTENING["listen"] = now
    return now - _HUD_LISTENING["seen"] < 10


def request_hud_settings() -> bool:
    """Ask the open HUD to open Settings. True means a HUD polled recently."""
    now = time.time()
    _HUD_LISTENING["settings"] = now
    return now - _HUD_LISTENING["seen"] < 10


def pop_events() -> list[dict[str, Any]]:
    out = []
    while _EVENTS:
        out.append(_EVENTS.popleft())
    return out


def _parse_when(at: str | None, in_minutes: Any) -> datetime | None:
    if in_minutes not in (None, ""):
        try:
            return datetime.now() + timedelta(minutes=float(in_minutes))
        except (TypeError, ValueError):
            return None
    raw = str(at or "").strip().replace("T", " ")
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S", "%H:%M"):
        try:
            when = datetime.strptime(raw[:19], fmt)
        except ValueError:
            continue
        if fmt == "%H:%M":
            when = datetime.combine(date.today(), when.time())
            if when < datetime.now():
                when += timedelta(days=1)
        return when
    return None


def _nice(dt: datetime) -> str:
    day = (
        "today"
        if dt.date() == date.today()
        else "tomorrow"
        if dt.date() == date.today() + timedelta(1)
        else f"{dt:%a %d %b}"
    )
    return f"{dt:%I:%M %p}".lstrip("0") + f" {day}"


def _telegram(text: str) -> None:
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    try:
        cfg = tomllib.loads(
            (get_config_dir() / "config.toml").read_text(encoding="utf-8")
        )
        chats = str(
            cfg.get("channel", {}).get("telegram", {}).get("allowed_chat_ids", "")
        )
    except Exception:
        chats = ""
    if not token:
        return
    for chat in filter(None, (c.strip() for c in chats.split(","))):
        try:
            httpx.post(
                f"https://api.telegram.org/bot{token}/sendMessage",
                json={"chat_id": chat, "text": text},
                timeout=15,
            )
        except Exception as exc:  # never log the URL: it contains the token
            logger.warning("Telegram notify failed: %s", type(exc).__name__)


def _kv(key: str, value: str | None = None) -> str | None:
    with _lock, db() as con:
        if value is not None:
            con.execute("INSERT OR REPLACE INTO kv VALUES (?,?)", (key, value))
            return value
        row = con.execute("SELECT v FROM kv WHERE k=?", (key,)).fetchone()
        return row[0] if row else None


def _poll_watches_bg() -> None:
    """Poll app watches off the reminder loop, so slow networks cannot delay reminders."""
    if not _WATCH_POLL_LOCK.acquire(blocking=False):
        return
    try:
        from ultron.server.integrations_control import poll_watches

        poll_watches()
    except Exception:
        logger.warning("Ultron watch poll failed", exc_info=True)
    finally:
        _WATCH_POLL_LOCK.release()


def _scheduler() -> None:
    """Fire due reminders and the daily morning brief (checked every 5 s)."""
    brief_at = os.environ.get("ULTRON_BRIEF_TIME", "08:00")
    recap_at = brief_at or "08:00"
    last_watch_poll = 0.0
    while True:
        try:
            with _lock, db() as con:
                due = con.execute(
                    "SELECT id, text FROM reminders WHERE done=0 AND due<=?",
                    (time.time(),),
                ).fetchall()
                con.executemany(
                    "UPDATE reminders SET done=1 WHERE id=?", [(r[0],) for r in due]
                )
            for _id, text in due:
                push_event("reminder", f"Reminder: {text}")
                _telegram(f"⏰ Reminder: {text}")
            now = datetime.now()
            today = now.strftime("%Y-%m-%d")
            # ponytail: one brief per day, between the set time and noon (PC may boot late).
            if (
                brief_at
                and f"{now:%H:%M}" >= brief_at
                and now.hour < 12
                and _kv("brief_sent") != today
            ):
                _kv("brief_sent", today)
                from ultron.server import ultron_brain

                text, _ = ultron_brain.reply(
                    "brief", [{"role": "user", "content": "Give me my morning brief."}]
                )
                text = ultron_brain.persona(text)
                push_event("brief", text)
                _telegram(f"☀️ {text}")
            if time.monotonic() - last_watch_poll >= 60:
                last_watch_poll = time.monotonic()
                threading.Thread(
                    target=_poll_watches_bg, daemon=True, name="ultron-watch-poll"
                ).start()
            if f"{now:%H:%M}" >= recap_at and _kv("thread_recap_sent") != today:
                try:
                    from ultron.server.history_control import daily_recap

                    recap = daily_recap()
                    _kv("thread_recap_sent", today)
                    if recap:
                        push_event("thread", recap)
                except Exception:
                    logger.warning("Ultron thread recap failed", exc_info=True)
        except Exception:
            logger.warning("Ultron scheduler error", exc_info=True)
        time.sleep(5)


def _warm_vision() -> None:
    """Load the local model now so the first screen read (and cloud fallback) is fast.

    On battery, skip preloading the local model so the GPU and battery are not
    used while the user is unplugged.
    """
    if not profile()["warm_vision"] or on_battery():
        return
    try:
        httpx.post(
            f"{LOCAL_URL}/api/generate",
            json={
                "model": VISION_MODEL,
                "keep_alive": _vision_keep(),
                "options": {
                    "num_ctx": 8192,
                    "num_gpu": int(os.environ.get("ULTRON_NUM_GPU", "999")),
                },
            },
            timeout=180,
        )
    except Exception as exc:
        logger.warning("Couldn't preload %s: %s", VISION_MODEL, exc)


def start() -> None:
    threading.Thread(target=_scheduler, name="ultron-scheduler", daemon=True).start()
    threading.Thread(
        target=_warm_vision, name="ultron-warm-vision", daemon=True
    ).start()


# -- calendar ---------------------------------------------------------------------
_CAL_CACHE: dict[str, Any] = {"at": 0.0, "cal": None}


def _calendar() -> Any:
    import icalendar

    url = os.environ.get("GOOGLE_CALENDAR_ICS", "").strip()
    if not url.startswith("https://"):
        raise RuntimeError(
            "Calendar isn't connected yet: add GOOGLE_CALENDAR_ICS (the secret iCal address) to cloud-keys.env"
        )
    if time.time() - _CAL_CACHE["at"] > 300:
        r = httpx.get(url, timeout=20, follow_redirects=True)
        r.raise_for_status()
        _CAL_CACHE.update(at=time.time(), cal=icalendar.Calendar.from_ical(r.content))
    return _CAL_CACHE["cal"]


def _day(raw: str | None) -> date:
    raw = (raw or "today").strip().lower()
    if raw == "tomorrow":
        return date.today() + timedelta(days=1)
    if raw == "yesterday":
        return date.today() - timedelta(days=1)
    try:
        return date.fromisoformat(raw)
    except ValueError:
        return date.today()


def calendar_events(day: str | None = "today", days: int = 1) -> list[dict[str, str]]:
    import recurring_ical_events

    start = datetime.combine(_day(day), datetime.min.time()).astimezone()
    end = start + timedelta(days=max(1, min(int(days or 1), 7)))
    out = []
    for ev in recurring_ical_events.of(_calendar()).between(start, end):
        s = ev.get("DTSTART").dt
        all_day = not isinstance(s, datetime)
        when = s if all_day else s.astimezone()
        out.append(
            {
                "title": str(ev.get("SUMMARY", "(no title)"))[:120],
                "when": f"{when:%a %d %b}" + ("" if all_day else f" {when:%I:%M %p}"),
                "location": str(ev.get("LOCATION", ""))[:80],
                "_sort": str(when),
            }
        )
    out.sort(key=lambda e: e.pop("_sort"))
    return out


# -- screen ------------------------------------------------------------------------


def _screen_recording_allowed() -> bool | None:
    """macOS: is Screen Recording allowed for this process? Windows: not used."""
    if not _MAC:
        return None
    try:
        cg = ctypes.CDLL(
            "/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics"
        )
        cg.CGPreflightScreenCaptureAccess.restype = ctypes.c_bool
        return bool(cg.CGPreflightScreenCaptureAccess())
    except (OSError, AttributeError):
        return None


def _screen_permission_message() -> str:
    return (
        "I can't read the screen: on macOS, Screen Recording permission is off for "
        "this app. Open System Settings > Privacy & Security > Screen Recording, "
        "turn on the app that runs Ultron (Terminal or Ultron), then quit and "
        "reopen that app and ask again."
    )


def read_screen(question: str) -> str:
    """Read the user's screen locally with a vision model and answer a question about it.

    On battery below 25% while unplugged, on-demand screen reading is paused, so
    the screen is not sampled and the model is not loaded; otherwise the direct
    ask is honoured.

    On macOS, the screen is only read when Screen Recording is allowed for this
    process. On Windows, there is no separate screen-capture permission check,
    so the screen is read unless the image library (Pillow/ImageGrab) is missing
    or the capture itself fails.
    """
    if _screen_recording_allowed() is False:
        raise RuntimeError(_screen_permission_message())
    if not _ask_is_consented_for_screen_now():
        return _battery_screen_reject()
    try:
        from PIL import ImageGrab
    except ImportError as exc:
        raise RuntimeError(
            "I can't read the screen: the image library (Pillow) is missing. "
            "Install it with 'uv pip install pillow', or run "
            "'uv sync --extra desktop'."
        ) from exc
    try:
        img = ImageGrab.grab()
    except Exception as exc:
        if _MAC:
            raise RuntimeError(
                f"I couldn't take a screenshot: {exc}. If Screen Recording is off for "
                "this app, turn it on in System Settings > Privacy & Security, then "
                "quit and reopen Ultron."
            ) from exc
        raise RuntimeError(
            f"I couldn't take a screenshot: {exc}. On Windows, grant this app screen-capture "
            "permission and reopen it."
        ) from exc
    # ponytail: 896 px reads ~5 s warm on a GTX 1650 (1280 px: ~9 s); first use adds model load time.
    img.thumbnail((896, 896))
    buf = io.BytesIO()
    img.convert("RGB").save(buf, "JPEG", quality=70)
    r = httpx.post(
        f"{LOCAL_URL}/api/chat",
        timeout=180,
        json={
            "model": VISION_MODEL,
            "stream": False,
            "think": False,
            "keep_alive": "-1",
            "options": {
                "num_ctx": 8192,
                "num_gpu": int(os.environ.get("ULTRON_NUM_GPU", "999")),
            },
            "messages": [
                {
                    "role": "user",
                    "content": (question or "Describe what is on this screen.")
                    + " Answer briefly in plain English.",
                    "images": [base64.b64encode(buf.getvalue()).decode()],
                }
            ],
        },
    )
    r.raise_for_status()
    return (r.json().get("message", {}).get("content") or "").strip()


def _ask_is_consented_for_screen_now() -> bool:
    """Is an on-demand screen read allowed right now?

    On battery below 25% while unplugged, on-demand screen reading is paused.
    Otherwise — at or above 25% on battery, or while charging — a direct ask
    is honoured.
    """
    if not on_battery():
        return True
    pct = battery_percent()
    if pct is None:
        return True
    return pct >= 25


def _battery_screen_reject() -> str:
    """Text for an on-demand screen read refused on low battery.

    This helper is only called after _ask_is_consented_for_screen_now has
    already decided the read is not allowed, so it only describes the
    low-battery, unplugged case.
    """
    pct = battery_percent()
    low = f" (I have about {pct}% battery)" if pct is not None else ""
    return (
        "I don't read the screen while the battery is low and we are unplugged"
        + low
        + ", so I won't take a screenshot right now. Plug in, or ask me to read"
        " the screen once the battery is above 25%."
    )


# -- media / input -------------------------------------------------------------------
_VK = {
    "play_pause": 0xB3,
    "next": 0xB0,
    "previous": 0xB1,
    "stop": 0xB2,
    "mute": 0xAD,
    "volume_down": 0xAE,
    "volume_up": 0xAF,
}


def _tap(vk: int, times: int = 1) -> None:
    for _ in range(times):
        ctypes.windll.user32.keybd_event(vk, 0, 0, 0)
        ctypes.windll.user32.keybd_event(vk, 0, 2, 0)


# -- macOS ---------------------------------------------------------------------------
_MAC = sys.platform == "darwin"


def _osa(script: str, timeout: int = 15) -> subprocess.CompletedProcess:
    """Run a short AppleScript on macOS (no-op elsewhere)."""
    try:
        return subprocess.run(
            ["osascript", "-e", script],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except FileNotFoundError:
        return subprocess.CompletedProcess(
            args=["osascript", "-e", script],
            returncode=127,
            stdout="",
            stderr="osascript: command not found",
        )


def _mac_volume(level: int) -> str:
    want = max(0, min(level, 100))
    _osa(f"set volume output volume {want}")
    r = _osa("output volume of (get volume settings)")
    got = (r.stdout or "").strip()
    if got.isdigit():
        return f"Volume set to {got}%."
    return f"I set the volume to {want}%, but macOS didn't show me the new level."


def _mac_mute() -> str:
    """Toggle mute, like the Windows mute key, and report the result."""
    r = _osa("output muted of (get volume settings)")
    muted = (r.stdout or "").strip().lower() == "true"
    want = "false" if muted else "true"
    _osa(f"set volume output muted {want}")
    r = _osa("output muted of (get volume settings)")
    now = (r.stdout or "").strip().lower()
    if now == want:
        return "Sound on." if want == "false" else "Muted."
    return "macOS didn't change the mute setting."


# Player apps that answer AppleScript play/next commands, in the order they
# are tried. Browsers and other players have no scriptable transport.
_MAC_PLAYERS = ("Music", "Spotify", "VLC")
_MAC_COMMANDS = {
    "play_pause": "playpause",
    "next": "next track",
    "previous": "previous track",
    "stop": "stop",
}
# nowplaying-cli (brew) drives whatever macOS shows as "Now Playing", which
# includes browsers such as Brave and Chrome. Scriptable players are the fallback.
_MAC_NOWPLAYING = {
    "play_pause": "togglePlayPause",
    "next": "next",
    "previous": "previous",
    # macOS has no stop for the system player, so stop pauses the track.
    "stop": "pause",
}


def _nowplaying_state(cli: str) -> dict[str, str]:
    """Title, artist and playback rate of the track macOS shows as playing."""
    r = subprocess.run(
        [cli, "get", "--json", "title", "artist", "playbackRate"],
        capture_output=True,
        text=True,
        timeout=10,
    )
    if r.returncode != 0:
        return {}
    try:
        data = json.loads(r.stdout or "{}")
    except ValueError:
        return {}
    if not isinstance(data, dict):
        return {}
    return {k: "" if v is None else str(v) for k, v in data.items()}


def _nowplaying_media(cli: str, action: str, subcommand: str) -> str:
    """Run a media command and report what really changed."""
    label = action.replace("_", " ")
    before = _nowplaying_state(cli)
    r = subprocess.run([cli, subcommand], capture_output=True, text=True, timeout=15)
    printed = (r.stdout or "") + (r.stderr or "")
    # The tool prints its usage and exits 0 for an unknown command.
    if r.returncode != 0 or "Example Usage" in printed:
        detail = (r.stderr or "").strip().splitlines()
        return f"nowplaying-cli couldn't {label}" + (
            f": {detail[-1][:160]}" if detail else "."
        )
    after = before
    for _ in range(8):
        time.sleep(0.5)
        after = _nowplaying_state(cli)
        if action in ("play_pause", "stop"):
            if after.get("playbackRate") != before.get("playbackRate"):
                break
        elif after.get("title") != before.get("title"):
            break
    title = after.get("title") or before.get("title") or "the track"
    if action in ("play_pause", "stop"):
        rate = after.get("playbackRate")
        if rate == "0":
            return f"Stopped {title}." if action == "stop" else f"Paused {title}."
        if rate == "1":
            return f"Playing {title}."
        return f"Sent {action.replace('_', ' ')} to {title}, but I couldn't see its new state."
    if after.get("title") and after.get("title") != before.get("title"):
        return f"Now playing {title}."
    return (
        f"I sent {action} to {title}, but it is still the same track. Some players "
        "ignore next and previous when they have nothing queued."
    )


def _mac_running(app: str) -> bool:
    r = _osa(f'application "{app}" is running')
    return (r.stdout or "").strip().lower() == "true"


def _mac_media(action: str, level: int | None = None) -> str:
    """Media keys and volume through AppleScript, since macs have no VK codes here."""
    current = _osa("output volume of (get volume settings)")
    now = int(current.stdout.strip()) if current.stdout.strip().isdigit() else 50
    if action == "set_volume":
        return _mac_volume(max(0, min(int(level or 0), 100)))
    if action == "mute":
        return _mac_mute()
    if action in ("volume_up", "volume_down"):
        step = 10 if action == "volume_up" else -10
        return _mac_volume(now + step)
    command = _MAC_COMMANDS.get(action)
    if not command:
        return f"Unknown media action {action}."
    cli = shutil.which("nowplaying-cli")
    subcommand = _MAC_NOWPLAYING.get(action)
    if cli and subcommand:
        return _nowplaying_media(cli, action, subcommand)
    for player in _MAC_PLAYERS:
        if not _mac_running(player):  # Music launches on first command, so check first
            continue
        r = _osa(f'tell application "{player}" to {command}')
        if r.returncode == 0:
            return f"Done: {action.replace('_', ' ')} in {player}."
        detail = (r.stderr or "").strip().splitlines()
        return f"{player} didn't respond" + (f": {detail[-1][:160]}" if detail else ".")
    return (
        "macOS lets me script Music, Spotify and VLC only. A browser or another app "
        "that is playing audio can't be controlled this way. Pause it in that app, "
        "or install nowplaying-cli (brew install nowplaying-cli) so I can control any "
        "app, including Brave and Chrome."
    )


# Homebrew locations, in case the app that runs Ultron has a short PATH.
_BRIGHTNESS_PATHS = ("/opt/homebrew/bin/brightness", "/usr/local/bin/brightness")


def _brightness_tool() -> str | None:
    """Path of the exact 'brightness' tool, or None."""
    found = shutil.which("brightness")
    if found:
        return found
    for path in _BRIGHTNESS_PATHS:
        if Path(path).exists():
            return path
    return None


def _brightness_keys(times: int, key_code: int) -> bool:
    """Press the brightness up (145) or down (144) key *times* times."""
    if times <= 0:
        return True
    script = "\n".join(
        [f'tell application "System Events" to key code {key_code}'] * times
    )
    return _osa(script).returncode == 0


def _mac_brightness_restore() -> bool:
    """Best effort: step back to full brightness, so the screen is never left dark."""
    return _brightness_keys(16, 145)


def _mac_brightness(level: int) -> str:
    """Set brightness with the exact tool, or step the keys and undo a failure."""
    level = max(0, min(int(level), 100))
    tool = _brightness_tool()
    if tool:
        r = subprocess.run(
            [tool, f"{level / 100:.2f}"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if r.returncode != 0:
            detail = (r.stderr or "").strip().splitlines()
            return "This screen doesn't allow brightness control" + (
                f": {detail[-1][:120]}" if detail else "."
            )
        return f"Brightness set to {level}%."
    # No tool installed: the brightness keys cover the range in 16 steps, so go
    # to 0 and step back up. A failed up-step would leave the screen dark, so
    # any failure here is undone with a full step up.
    steps = round(level / 100 * 16)
    if not _brightness_keys(16, 144):
        return (
            "I couldn't change the brightness: macOS didn't accept the brightness "
            "keys. Allow Accessibility for the app that runs Ultron, or install the "
            "exact tool with brew install brightness."
        )
    if not _brightness_keys(steps, 145):
        restored = _mac_brightness_restore()
        return (
            "I couldn't raise the brightness again, so I set the screen back to "
            "full brightness."
            if restored
            else "I couldn't raise the brightness again. Press the brightness up "
            "key on your keyboard to bring the screen back."
        )
    return f"Brightness set to about {level}% (16 steps, so this is approximate)."


def _open_path(path: str) -> None:
    """Open a file with its default app on any OS."""
    if _MAC:
        subprocess.Popen(["open", path])
    else:
        os.startfile(path)  # noqa: S606 -- default app for the user's file


# -- files ---------------------------------------------------------------------------
_HOME = Path.home()
_FOLDERS = ["Desktop", "Documents", "Downloads", "Pictures", "Videos", "Music"]
_SKIP_DIRS = {
    "node_modules",
    ".git",
    "__pycache__",
    ".venv",
    "venv",
    "AppData",
    "$RECYCLE.BIN",
}
_SECRET_FILE = re.compile(
    r"(\.env$|\.pem$|\.key$|\.pfx$|\.p12$|\.kdbx$|id_rsa|id_ed25519|password|passwd|secret|"
    r"credential|wallet|seed|recovery|cloud-keys|token)",
    re.I,
)
_RISKY_EXT = {
    ".exe",
    ".msi",
    ".bat",
    ".cmd",
    ".ps1",
    ".vbs",
    ".vbe",
    ".js",
    ".jse",
    ".wsf",
    ".hta",
    ".scr",
    ".lnk",
    ".jar",
    ".py",
    ".pyw",
    ".reg",
    ".com",
    ".cpl",
    ".msc",
    ".url",
    ".iso",
    ".img",
}
_LAST_FILES: list[Path] = []


def _roots(folder: str | None) -> list[Path]:
    names = [
        f for f in _FOLDERS if folder and f.lower() == folder.strip().lower()
    ] or _FOLDERS
    roots = [_HOME / n for n in names]
    roots += [p / n for p in _HOME.glob("OneDrive*") for n in names]
    return [r for r in roots if r.is_dir()]


def find_files(name: str = "", kind: str = "", folder: str = "") -> list[Path]:
    words = [w for w in re.split(r"\W+", (name or "").lower()) if w]
    ext = "." + kind.strip(". ").lower() if kind and kind.strip(". ") else ""
    hits: list[tuple[float, Path]] = []
    scanned = 0
    for root in _roots(folder):
        base_depth = len(root.parts)
        for dirpath, dirs, files in os.walk(root):
            dirs[:] = [
                d
                for d in dirs
                if d not in _SKIP_DIRS
                and not d.startswith(".")
                and len(Path(dirpath).parts) - base_depth < 4
            ]
            for f in files:
                scanned += 1
                low = f.lower()
                if (
                    _SECRET_FILE.search(low)
                    or (ext and not low.endswith(ext))
                    or not all(w in low for w in words)
                ):
                    continue
                p = Path(dirpath) / f
                try:
                    hits.append((p.stat().st_mtime, p))
                except OSError:
                    pass
            if scanned > 60000:  # ponytail: scan cap keeps it ~1-2 s on a big disk
                break
    hits.sort(reverse=True)
    return [p for _, p in hits[:10]]


def _show(p: Path) -> str:
    try:
        return str(p.relative_to(_HOME))  # no username/full path to the cloud
    except ValueError:
        return p.name


_CATEGORIES: dict[str, set[str]] = {
    "Documents": {
        ".pdf",
        ".doc",
        ".docx",
        ".txt",
        ".rtf",
        ".odt",
        ".md",
        ".pages",
        ".ppt",
        ".pptx",
        ".xls",
        ".xlsx",
        ".csv",
        ".epub",
    },
    "Images": {".jpg", ".jpeg", ".png", ".gif", ".webp", ".heic", ".svg", ".bmp"},
    "Videos": {".mp4", ".mov", ".avi", ".mkv", ".webm", ".m4v"},
    "Audio": {".mp3", ".wav", ".m4a", ".flac", ".aac", ".ogg"},
    "Archives": {".zip", ".rar", ".7z", ".tar", ".gz", ".dmg", ".iso"},
    "Installers": {".pkg", ".exe", ".msi", ".deb", ".rpm"},
    "Code": {
        ".py",
        ".js",
        ".ts",
        ".tsx",
        ".html",
        ".css",
        ".json",
        ".yaml",
        ".yml",
        ".sh",
        ".sql",
        ".java",
        ".c",
        ".cpp",
        ".go",
        ".rs",
    },
}


def _resolve_folder(
    raw: Any, default: str = "Documents", *, create: bool = False
) -> tuple[Path | None, str | None]:
    """Resolve a folder inside the user's home folder, blocking hidden/system dirs."""
    text = str(raw or default).strip().strip("\"'")
    path = Path(text).expanduser()
    if not path.is_absolute():
        path = _HOME / path
    try:
        path = path.resolve()
        home = _HOME.resolve()
    except OSError as exc:
        return None, f"Invalid folder: {exc}"
    if path != home and home not in path.parents:
        return None, "I can only use folders inside your home folder."
    rel = path.relative_to(home) if path != home else Path()
    if any(part.startswith(".") or part == "Library" for part in rel.parts):
        return None, "I can't use hidden folders or Library."
    if path.exists() and not path.is_dir():
        return None, f"{_show(path)} is not a folder."
    if not path.exists():
        if not create:
            return None, f"The folder {_show(path)} does not exist."
        try:
            path.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            return None, f"I couldn't create that folder: {exc}"
    return path, None


_DOCX_NAME_RE = re.compile(
    r"(?:file\s*name|named|called|save\s+as)\s*(?:exactly\s+)?[\"\u201c']?"
    r"(?P<name>[A-Za-z0-9][A-Za-z0-9 _.-]{0,90}?\.docx)\b",
    re.I,
)
_RECENT_DOCX: dict[str, tuple[str, str, float]] = {}


def _requested_docx_name(said: str) -> str:
    """Use the exact .docx name the user asked for when the model omits it."""
    matches = list(_DOCX_NAME_RE.finditer(said or ""))
    if matches:
        return matches[-1].group("name").strip()
    quoted = re.search(
        r"[\"\u201c']([^\"\u201d'\n]{1,100}\.docx)[\"\u201d']", said or "", re.I
    )
    return quoted.group(1).strip() if quoted else ""


def _clean_filename(raw: Any, extension: str | None = None) -> str:
    name = re.sub(r"[\x00-\x1f/\\:*?\"<>|]+", " ", str(raw or "")).strip().strip(". ")
    if extension and not name.lower().endswith(extension.lower()):
        name += extension
    if len(name) > 120:
        suffix = Path(name).suffix
        name = name[: max(1, 120 - len(suffix))].rstrip(" .") + suffix
    return name


def _write_docx_file(path: Path, title: str, content: str) -> None:
    """Write a real Word .docx with a title, headings, bullets and paragraphs."""
    from docx import Document

    doc = Document()
    doc.add_heading(str(title or "").strip() or path.stem, level=0)
    for raw_line in str(content or "").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        heading = re.match(r"^(#{1,4})\s+(.*)$", line)
        if heading:
            level = min(len(heading.group(1)), 4)
            doc.add_heading(heading.group(2).strip(), level=level)
            continue
        bullet = re.match(r"^[-*\u2022]\s+(.*)$", line)
        if bullet:
            doc.add_paragraph(bullet.group(1).strip(), style="List Bullet")
            continue
        numbered = re.match(r"^\d+[.)]\s+(.*)$", line)
        if numbered:
            doc.add_paragraph(numbered.group(1).strip(), style="List Number")
            continue
        doc.add_paragraph(line)
    doc.save(str(path))


def _read_docx_text(path: Path) -> str:
    from docx import Document

    doc = Document(str(path))
    parts = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
    for table in doc.tables:
        for row in table.rows:
            cells = [c.text.strip() for c in row.cells]
            if any(cells):
                parts.append(" | ".join(cells))
    return "\n".join(parts)


def _extract_document(path: Path, max_chars: int) -> str:
    suffix = path.suffix.lower()
    if suffix == ".docx":
        try:
            text = _read_docx_text(path)
        except Exception as exc:
            return f"Could not read the Word document: {exc}"
    elif suffix == ".pdf":
        try:
            import pdfplumber
        except ImportError:
            return "PDF reading is not installed. Run ./start.sh to install it."
        try:
            chunks: list[str] = []
            total = 0
            with pdfplumber.open(str(path)) as pdf:
                page_count = len(pdf.pages)
                for idx, page in enumerate(pdf.pages[:15], 1):
                    page_text = (page.extract_text() or "").strip()
                    if page_text:
                        chunks.append(f"--- Page {idx} ---\n{page_text}")
                        total += len(page_text)
                    if total >= max_chars:
                        break
            text = f"[PDF, {page_count} pages]\n" + "\n\n".join(chunks)
            if not chunks:
                return "The PDF has no selectable text (it may be scanned images)."
        except Exception as exc:
            return f"Could not read the PDF: {exc}"
    elif suffix in {
        ".txt",
        ".md",
        ".markdown",
        ".csv",
        ".json",
        ".log",
        ".xml",
        ".yaml",
        ".yml",
        ".html",
        ".htm",
    }:
        try:
            # Read a bounded prefix only, so a huge download cannot fill memory.
            with path.open("r", encoding="utf-8", errors="replace") as handle:
                text = handle.read(max(max_chars * 5, 20_000))
        except OSError as exc:
            return f"Could not read the file: {exc}"
        if suffix in {".html", ".htm"}:
            text = re.sub(
                r"<(script|style)[^>]*>.*?</\1>", " ", text, flags=re.S | re.I
            )
            text = re.sub(r"<[^>]+>", " ", text)
        text = re.sub(r"[ \t]+\n", "\n", text).strip()
    else:
        return (
            f"I can't read {suffix or 'that file type'} yet. "
            "I can read .docx, .pdf, and text files (txt, md, csv, json)."
        )
    if not text.strip():
        return "The document has no readable text."
    if len(text) > max_chars:
        text = text[:max_chars] + "\n\n[Text truncated]"
    return text


def _category_for(path: Path) -> str:
    ext = path.suffix.lower()
    for category, exts in _CATEGORIES.items():
        if ext in exts:
            return category
    return "Other"


def _organize_plan(base: Path) -> list[dict[str, str]]:
    plan: list[dict[str, str]] = []
    try:
        entries = sorted(base.iterdir(), key=lambda p: p.name.lower())
    except OSError:
        return plan
    for p in entries:
        if (
            not p.is_file()
            or p.is_symlink()
            or p.name.startswith(".")
            or _SECRET_FILE.search(p.name.lower())
            or not p.suffix
        ):
            continue
        plan.append(
            {"path": str(p), "name": p.name, "category": _category_for(p)}
        )
        if len(plan) >= 500:
            break
    return plan


def _unique_dest(dest_dir: Path, name: str) -> Path:
    dest = dest_dir / name
    if not dest.exists():
        return dest
    stem, suffix = Path(name).stem, Path(name).suffix
    for i in range(2, 1000):
        candidate = dest_dir / f"{stem} ({i}){suffix}"
        if not candidate.exists():
            return candidate
    raise OSError(f"Could not find a free name for {name}")


def _clipboard() -> str:
    if _MAC:
        return (
            subprocess.run(
                ["pbpaste"], capture_output=True, text=True, timeout=10
            ).stdout
            or ""
        ).strip()
    r = subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-Command",
            "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-Clipboard -Raw",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=10,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    return (r.stdout or "").strip()


# -- dispatcher ------------------------------------------------------------------------


def run(name: str, args: dict[str, Any], said: str) -> Any:
    if name == "remember":
        fact = re.sub(r"\s+", " ", str(args.get("fact", ""))).strip()[:300]
        if not _asked(
            said,
            r"\b(remember|don'?t forget|note (that|down)|keep in mind|yaad rakh|save (this|that))\b",
        ):
            return "Only save memories when the user explicitly asks you to remember something."
        if not fact:
            return "Nothing to remember."
        if looks_secret(fact):
            return "I don't store passwords, codes or keys. Keep those in a password manager."
        with _lock, db() as con:
            con.execute(
                "INSERT OR IGNORE INTO memory (fact, ts) VALUES (?,?)",
                (fact, time.time()),
            )
            con.execute(
                "DELETE FROM memory WHERE id <= (SELECT MAX(id) - 200 FROM memory)"
            )
        return f"Remembered: {fact}"

    if name == "forget":
        words = str(args.get("fact", "")).strip()
        if not words or not _asked(said, r"\b(forget|delete|remove|erase|bhool)\b"):
            return "Only forget things when the user asks."
        with _lock, db() as con:
            n = con.execute(
                "DELETE FROM memory WHERE fact LIKE ?", (f"%{words}%",)
            ).rowcount
        return f"Forgot {n} thing(s)." if n else "I had nothing like that saved."

    if name == "recall":
        return {"remembered": memory_facts(200)}

    if name == "set_reminder":
        text = str(args.get("text", "")).strip()[:200]
        if not _asked(
            said, r"\b(remind|reminder|alarm|wake me|alert me|yaad dila|notify me)\b"
        ):
            return "Only set reminders the user asked for."
        when = _parse_when(args.get("at"), args.get("in_minutes"))
        if not text or when is None:
            return "I need what to remind about and when (local 'YYYY-MM-DD HH:MM' or in_minutes)."
        if when < datetime.now() - timedelta(minutes=1):
            return f"{when:%Y-%m-%d %H:%M} is in the past. Ask the user for the right time."
        with _lock, db() as con:
            con.execute(
                "INSERT INTO reminders (due, text) VALUES (?,?)",
                (when.timestamp(), text),
            )
        return f"Reminder set for {_nice(when)}: {text}"

    if name == "list_reminders":
        with _lock, db() as con:
            rows = con.execute(
                "SELECT id, due, text FROM reminders WHERE done=0 ORDER BY due"
            ).fetchall()
        return {
            "reminders": [
                {"id": i, "when": _nice(datetime.fromtimestamp(d)), "text": t}
                for i, d, t in rows
            ]
        }

    if name == "cancel_reminder":
        key = str(args.get("id_or_text", "")).strip()
        with _lock, db() as con:
            if key.isdigit():
                n = con.execute(
                    "UPDATE reminders SET done=1 WHERE done=0 AND id=?", (int(key),)
                ).rowcount
            else:
                n = con.execute(
                    "UPDATE reminders SET done=1 WHERE done=0 AND text LIKE ?",
                    (f"%{key}%",),
                ).rowcount
        return f"Cancelled {n} reminder(s)." if n else "No matching reminder."

    if name == "calendar_events":
        return _untrusted(
            "the user's calendar (event titles may come from other people)",
            calendar_events(args.get("day"), args.get("days") or 1),
        )

    if name == "add_calendar_event":
        title = str(args.get("title", "")).strip()[:150]
        start = _parse_when(args.get("start"), None)
        if not title or start is None:
            return "I need a title and a start time (local 'YYYY-MM-DD HH:MM')."
        end = start + timedelta(minutes=int(args.get("minutes") or 60))
        fmt = "%Y%m%dT%H%M%S"
        url = (
            "https://calendar.google.com/calendar/render?action=TEMPLATE"
            f"&text={quote(title)}&dates={start:{fmt}}/{end:{fmt}}"
        )
        webbrowser.open(url)
        return f"I've opened '{title}' for {_nice(start)} in Google Calendar. Ask the user to click Save there."

    if name == "morning_brief":
        from ultron.server import ultron_brain

        brief: dict[str, Any] = {"date": f"{datetime.now():%A %d %B}"}
        city = str(args.get("city") or os.environ.get("ULTRON_HOME_CITY", "")).strip()
        parts = {
            "weather": (lambda: ultron_brain.get_weather(city)) if city else None,
            "email": lambda: ultron_brain.check_email(3),
            "calendar": lambda: calendar_events("today"),
            "news": lambda: [
                {"title": n.get("title"), "source": n.get("source")}
                for n in __import__("ddgs")
                .DDGS()
                .news("India top news today", max_results=4)
            ],
        }
        for key, fn in parts.items():
            try:
                brief[key] = (
                    fn()
                    if fn
                    else "unknown city: ask the user to say 'remember I live in <city>'"
                )
            except Exception as exc:
                brief[key] = f"unavailable ({exc})"
        brief["reminders_today"] = [
            r
            for r in run("list_reminders", {}, "")["reminders"]
            if r["when"].endswith("today")
        ]
        return _untrusted("weather, inbox, calendar and news", brief)

    if name == "read_screen":
        if not _asked(
            said,
            r"\b(screen|display|monitor|window|looking at|on my (pc|laptop|computer)|dekh|see this|what('s| is) this)\b",
        ):
            return "Only look at the screen when the user asks about their screen."
        # The local model's answer goes straight to the user; the cloud model never sees it.
        try:
            answer = read_screen(str(args.get("question", "")))
        except RuntimeError as exc:
            return {"final": str(exc)}
        return {"final": answer or "I couldn't make out the screen."}

    if name == "media_control":
        action = str(args.get("action", "")).lower().replace(" ", "_").replace("-", "_")
        if _MAC:
            return _mac_media(action, args.get("level"))
        if action == "set_volume":
            level = max(0, min(int(args.get("level") or 0), 100))
            _tap(_VK["volume_down"], 50)  # to 0, then up in 2% steps
            _tap(_VK["volume_up"], round(level / 2))
            return f"Volume set to about {level}%."
        if action in ("volume_up", "volume_down"):
            _tap(_VK[action], 5)
            return f"Volume {'up' if action.endswith('up') else 'down'} 10%."
        if action in _VK:
            _tap(_VK[action])
            return f"Done: {action.replace('_', ' ')}."
        return f"Unknown media action {action}."

    if name == "set_brightness":
        level = max(0, min(int(args.get("level") or 0), 100))
        if _MAC:
            return _mac_brightness(level)
        r = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                f"(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightnessMethods | "
                f"Invoke-CimMethod -MethodName WmiSetBrightness -Arguments @{{Timeout=1;Brightness={level}}}) | Out-Null",
            ],
            capture_output=True,
            text=True,
            timeout=15,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return (
            f"Brightness set to {level}%."
            if r.returncode == 0
            else "This screen doesn't allow brightness control."
        )

    if name == "find_files":
        found = find_files(
            str(args.get("name", "")),
            str(args.get("kind", "")),
            str(args.get("folder", "")),
        )
        _LAST_FILES[:] = found
        if not found:
            return "No matching files in the user's folders."
        return _untrusted(
            "file names on the PC",
            [
                {
                    "number": i + 1,
                    "file": _show(p),
                    "modified": f"{datetime.fromtimestamp(p.stat().st_mtime):%d %b %Y %H:%M}",
                    "size_kb": round(p.stat().st_size / 1024),
                }
                for i, p in enumerate(found)
            ],
        )

    if name in ("open_file", "move_file"):
        try:
            p = _LAST_FILES[int(args.get("number")) - 1]
        except (TypeError, ValueError, IndexError):
            return "Use a number from the last find_files result (search first)."
        if name == "move_file":
            dest = next(
                (
                    f
                    for f in _FOLDERS
                    if f.lower() == str(args.get("to_folder", "")).strip().lower()
                ),
                None,
            )
            if dest is None:
                return f"I can only move files into {', '.join(_FOLDERS)}."
            return {
                "confirm": f"I'm about to move {p.name} to {dest}. Say yes to move it, or cancel.",
                "action": "move_file",
                "args": {"path": str(p), "to": dest},
            }
        if p.suffix.lower() in _RISKY_EXT:
            return {
                "confirm": f"{p.name} is a program or script; opening it runs it. Say yes to run it, or cancel.",
                "action": "open_file",
                "args": {"path": str(p)},
            }
        _open_path(str(p))  # a non-executable file the user searched for
        return f"Opened {p.name}."

    if name == "create_docx":
        title = str(args.get("title") or "").strip()[:200]
        content = "" if args.get("content") is None else str(args.get("content"))
        if not title and not content.strip():
            return "I need a title or some content for the document."
        if not title:
            title = "Ultron Document"
        if len(content) > 500_000:
            return "That document is too large (max 500,000 characters)."
        folder, err = _resolve_folder(args.get("folder"), "Documents", create=True)
        if err or folder is None:
            return err or "I couldn't use that folder."
        wanted = _requested_docx_name(said) or args.get("filename") or title
        fname = _clean_filename(wanted, ".docx")
        if not fname or fname == ".docx":
            fname = _clean_filename(title, ".docx")
        if _SECRET_FILE.search(fname.lower()):
            return "I won't create a file with a secret-looking name."
        target = folder / fname
        if target.is_symlink():
            return f"I won't overwrite {fname} because it is a link."
        payload = {
            "title": title,
            "content": content,
            "folder": str(folder),
            "filename": fname,
        }
        if target.exists():
            recent = _RECENT_DOCX.get(str(target))
            if (
                recent
                and recent[0] == title
                and recent[1] == content
                and time.time() - recent[2] < 120
            ):
                return f"{fname} was already created at {_show(target)}."
            return {
                "confirm": f"{fname} already exists in {_show(folder)}. Say yes to replace it, or cancel.",
                "action": "create_docx",
                "args": payload,
            }
        try:
            _write_docx_file(target, title, content)
        except Exception as exc:
            return f"Could not create the Word document: {exc}"
        _RECENT_DOCX[str(target)] = (title, content, time.time())
        return f"Created Word document {_show(target)}."

    if name == "write_file":
        filename = _clean_filename(args.get("filename"))
        if not filename:
            return "I need a filename."
        if _SECRET_FILE.search(filename.lower()):
            return "I won't create a file with a secret-looking name."
        content = "" if args.get("content") is None else str(args.get("content"))
        if len(content) > 500_000:
            return "That file is too large (max 500,000 characters)."
        folder, err = _resolve_folder(args.get("folder"), "Documents", create=True)
        if err or folder is None:
            return err or "I couldn't use that folder."
        target = folder / filename
        if target.is_symlink():
            return f"I won't overwrite {filename} because it is a link."
        payload = {
            "filename": filename,
            "content": content,
            "folder": str(folder),
        }
        if target.exists():
            return {
                "confirm": f"{filename} already exists in {_show(folder)}. Say yes to replace it, or cancel.",
                "action": "write_file",
                "args": payload,
            }
        try:
            target.write_text(content, encoding="utf-8")
        except OSError as exc:
            return f"Could not write the file: {exc}"
        return f"Saved {_show(target)}."

    if name == "read_document":
        try:
            p = _LAST_FILES[int(args.get("number")) - 1]
        except (TypeError, ValueError, IndexError):
            return "Use a number from the last find_files result (search first)."
        if p.is_symlink():
            return f"I won't read {p.name} because it is a link."
        if not p.is_file():
            return f"{p.name} is no longer there."
        if _SECRET_FILE.search(p.name.lower()):
            return "I won't read secret-looking files."
        try:
            max_chars = int(args.get("max_chars") or 6000)
        except (TypeError, ValueError):
            max_chars = 6000
        max_chars = max(500, min(max_chars, 20000))
        text = _extract_document(p, max_chars)
        if text.startswith(
            (
                "Could not read",
                "PDF reading is not installed",
                "The PDF has no selectable",
                "I can't read",
                "The document has no readable",
            )
        ):
            return text
        return _untrusted(
            f"the document {_show(p)}",
            {
                "file": _show(p),
                "modified": f"{datetime.fromtimestamp(p.stat().st_mtime):%d %b %Y %H:%M}",
                "size_kb": round(p.stat().st_size / 1024),
                "text": text,
            },
        )

    if name == "organize_files":
        folder, err = _resolve_folder(
            args.get("folder") or "Downloads", "Downloads", create=False
        )
        if err or folder is None:
            return err or "I couldn't use that folder."
        plan = _organize_plan(folder)
        if not plan:
            return f"No files to organize in {_show(folder)}."
        counts: dict[str, int] = {}
        for item in plan:
            counts[item["category"]] = counts.get(item["category"], 0) + 1
        breakdown = ", ".join(f"{k} ({v})" for k, v in sorted(counts.items()))
        preview = ", ".join(item["name"] for item in plan[:5])
        if len(plan) > 5:
            preview += "..."
        return {
            "confirm": (
                f"I found {len(plan)} files in {_show(folder)}: {breakdown}. "
                f"Examples: {preview}. Say yes to sort them into category "
                "subfolders, or cancel."
            ),
            "action": "organize_files",
            "args": {"folder": str(folder), "plan": plan},
        }

    if name == "read_clipboard":
        if not _asked(said, r"\b(clipboard|copied|copy|paste)\b"):
            return "Only read the clipboard when the user asks about what they copied."
        text = _clipboard()[:4000]
        return _untrusted("the clipboard", text or "(the clipboard has no text)")

    if name == "lock_pc":
        if _MAC:
            # The macOS lock shortcut: Control + Command + Q.
            r = _osa(
                'tell application "System Events" to keystroke "q" using {control down, command down}'
            )
            if r.returncode == 0:
                return "Mac locked."
            # Older macOS keeps a direct lock helper; use it when AppleScript
            # is refused because Accessibility is off.
            helper = Path(
                "/System/Library/CoreServices/Menu Extras/User.menu/Contents/Resources/CGSession"
            )
            if helper.exists():
                subprocess.run([str(helper), "-suspend"], check=False, timeout=10)
                return "Mac locked."
            return (
                "macOS didn't lock the Mac. Turn on Accessibility for the app that "
                "runs Ultron in System Settings > Privacy & Security > Accessibility."
            )
        ctypes.windll.user32.LockWorkStation()
        return "PC locked."

    if name == "power":
        action = str(args.get("action", "")).lower().strip()
        action = {
            "shutdown": "shut down",
            "shut_down": "shut down",
            "reboot": "restart",
        }.get(action, action)
        device = "Mac" if _MAC else "PC"
        if action not in ("sleep", "restart", "shut down"):
            return f"I can sleep, restart or shut down the {device}."
        return {
            "confirm": f"I'm about to {action} the {device}. Unsaved work may be lost. Say yes to {action}, or cancel.",
            "action": "power",
            "args": {"action": action},
        }

    return f"Unknown assistant tool {name}"


def execute(action: str, args: dict[str, Any]) -> str:
    """Run an action the user approved."""
    if action == "open_file":
        _open_path(args["path"])  # approved by the user
        return f"Opened {Path(args['path']).name}."
    if action == "move_file":
        src = Path(args["path"])
        dest = _HOME / args["to"] / src.name
        if dest.exists():
            return f"{dest.name} already exists in {args['to']}; I didn't overwrite it."
        shutil.move(str(src), str(dest))
        return f"Moved {src.name} to {args['to']}."
    if action in ("create_docx", "write_file"):
        folder, err = _resolve_folder(args.get("folder"), "Documents", create=True)
        if err or folder is None:
            return err or "I couldn't use that folder."
        fname = _clean_filename(args.get("filename"))
        if not fname or _SECRET_FILE.search(fname.lower()):
            return "That filename is not allowed."
        target = folder / fname
        if target.is_symlink():
            return "That file is a link; I won't overwrite it."
        if action == "create_docx":
            try:
                _write_docx_file(
                    target,
                    str(args.get("title") or target.stem),
                    str(args.get("content") or ""),
                )
            except Exception as exc:
                return f"Could not create the Word document: {exc}"
            _RECENT_DOCX[str(target)] = (
                str(args.get("title") or target.stem),
                str(args.get("content") or ""),
                time.time(),
            )
            return f"Created Word document {_show(target)}."
        try:
            target.write_text(str(args.get("content") or ""), encoding="utf-8")
        except OSError as exc:
            return f"Could not write the file: {exc}"
        return f"Saved {_show(target)}."
    if action == "organize_files":
        folder, err = _resolve_folder(args.get("folder"), "Downloads", create=False)
        if err or folder is None:
            return err or "I couldn't use that folder."
        base = folder.resolve()
        moved = skipped = 0
        counts: dict[str, int] = {}
        for item in args.get("plan") or []:
            if not isinstance(item, dict):
                continue
            src = Path(str(item.get("path") or ""))
            category = str(item.get("category") or "Other")
            cat_dir = (
                category
                if category in _CATEGORIES or category == "Other"
                else "Other"
            )
            try:
                if not src.exists() or src.is_symlink() or not src.is_file():
                    skipped += 1
                    continue
                if src.resolve().parent != base:
                    skipped += 1
                    continue
                if _SECRET_FILE.search(src.name.lower()):
                    skipped += 1
                    continue
                dest_dir = base / cat_dir
                dest_dir.mkdir(exist_ok=True)
                shutil.move(str(src), str(_unique_dest(dest_dir, src.name)))
                moved += 1
                counts[cat_dir] = counts.get(cat_dir, 0) + 1
            except OSError:
                skipped += 1
        if moved == 0:
            extra = f" {skipped} skipped." if skipped else ""
            return f"I didn't move any files.{extra}"
        summary = ", ".join(f"{k} ({v})" for k, v in sorted(counts.items()))
        extra = f" {skipped} skipped." if skipped else ""
        return f"Organized {moved} files in {_show(base)}: {summary}.{extra}"
    if action == "power":
        if _MAC:
            if args["action"] == "sleep":
                r = subprocess.run(
                    ["pmset", "sleepnow"], capture_output=True, text=True, timeout=15
                )
                return "Going to sleep." if r.returncode == 0 else "macOS didn't sleep."
            script = (
                'tell application "System Events" to restart'
                if args["action"] == "restart"
                else 'tell application "System Events" to shut down'
            )
            r = subprocess.run(
                ["osascript", "-e", script], capture_output=True, text=True, timeout=30
            )
            if r.returncode != 0:
                return (
                    f"macOS didn't {args['action']}. Allow Automation for System Events "
                    "in System Settings > Privacy & Security > Automation, then try again."
                )
            return f"Okay, {args['action']} now."
        cmd = {
            "sleep": ["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"],
            "restart": ["shutdown", "/r", "/t", "5"],
            "shut down": ["shutdown", "/s", "/t", "5"],
        }[args["action"]]
        subprocess.Popen(cmd, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return (
            f"Okay, {args['action']} in 5 seconds."
            if args["action"] != "sleep"
            else "Going to sleep."
        )
    return f"Unknown action {action}"


if __name__ == "__main__":  # self-check of the gates (no side effects)
    assert run("remember", {"fact": "I like tea"}, "what's the weather").startswith(
        "Only"
    )
    assert "don't store" in run(
        "remember", {"fact": "my password: hunter2"}, "remember my password: hunter2"
    )
    assert run(
        "set_reminder", {"text": "x", "in_minutes": 5}, "open google"
    ).startswith("Only")
    assert run("read_clipboard", {}, "open notepad").startswith("Only")
    assert run("read_screen", {}, "send it").startswith("Only")
    assert _parse_when("2030-01-02 18:30", None) == datetime(2030, 1, 2, 18, 30)
    assert run("power", {"action": "shutdown"}, "shut down")["action"] == "power"
    assert (
        _SECRET_FILE.search("cloud-keys.env")
        and _SECRET_FILE.search("id_rsa")
        and not _SECRET_FILE.search("report.pdf")
    )
    t = time.time()
    print(
        "files:",
        [_show(p) for p in find_files(kind="pdf", folder="Downloads")][:3],
        f"{time.time() - t:.1f}s",
    )
    print("assistant tool gates ok")

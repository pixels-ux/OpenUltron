"""Call assistant: let Ultron answer phone calls through Twilio Voice.

Twilio sends an incoming call to ``POST /webhooks/twilio/voice``. Ultron greets
the caller, gathers speech, answers briefly with the Ultron brain (without
tools, so a stranger cannot drive the PC), and takes a voicemail when the
caller asks for one, the brain is too slow, or the call reaches the turn limit.

Ultron can also place an outbound call (``call_contact_tool``) to say a
message, ask a yes/no question and report the answer.

Voicemail messages and outbound call records are stored in
``call_messages.json`` in the config folder and announced to the HUD as events.
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
import uuid
import webbrowser
from datetime import datetime
from typing import Any
from xml.sax.saxutils import escape, quoteattr

from ultron.core.paths import get_config_dir

logger = logging.getLogger(__name__)

SETTINGS = get_config_dir() / "call_assistant.json"
MESSAGES = get_config_dir() / "call_messages.json"
VOICE = "Polly.Matthew"
DEFAULT_LANGUAGE = "en-US"
# Twilio Polly voices we allow, with the language Twilio needs for each.
VOICES: dict[str, str] = {
    "Polly.Matthew": "en-US",
    "Polly.Joanna": "en-US",
    "Polly.Salli": "en-US",
    "Polly.Kimberly": "en-US",
    "Polly.Amy": "en-GB",
    "Polly.Brian": "en-GB",
    "Polly.Emma": "en-GB",
    "Polly.Aditi": "en-IN",
    "Polly.Raveena": "en-IN",
    "Polly.Olivia": "en-AU",
    "Polly.Nicole": "en-AU",
    "Polly.Seoyeon": "ko-KR",
    "Polly.Mizuki": "ja-JP",
    "Polly.Camila": "es-MX",
    "Polly.Miguel": "es-US",
    "Polly.Vicki": "de-DE",
    "Polly.Celine": "fr-FR",
    "Polly.Bianca": "it-IT",
    "Polly.Vitoria": "pt-BR",
}
# Twilio waits about 15 s for a webhook reply. Answer faster than that, or the
# call fails; a slow brain falls back to voicemail instead.
ANSWER_TIMEOUT_S = 8.0
_MIN_ANSWER_TIMEOUT_S = 1.0
_MAX_ANSWER_TIMEOUT_S = 12.0
# How long an outbound call waits for the spoken answer before returning.
OUTBOUND_WAIT_S = 40.0
_MAX_OUTBOUND_WAIT_S = 120.0
_DEFAULT_GREETING = (
    "Hello, this is Ultron, your assistant. How can I help you today?"
)
_DEFAULT_VOICEMAIL = (
    "Please leave a message after the tone. I will pass it along."
)
DEFAULT_SETTINGS: dict[str, Any] = {
    "enabled": True,
    "take_messages": True,
    "local_calls": True,
    "owner_name": "",
    "greeting": _DEFAULT_GREETING,
    "voicemail_prompt": _DEFAULT_VOICEMAIL,
    "max_turns": 6,
    "forward_to": "",
    "model": "",
    "public_url": "",
    "contacts": {},
    "voice": VOICE,
    "blocked": [],
    "notify_phone": "",
    "quiet_start": "",
    "quiet_end": "",
}
_HHMM_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")

_LOCK = threading.RLock()
_SESSIONS: dict[str, dict[str, Any]] = {}
_OUTBOUND: dict[str, dict[str, Any]] = {}
_MAX_SESSIONS = 200
_CALL_SYSTEM = (
    "You are Ultron, answering a phone call for {owner}. "
    "Speak in one or two short, polite sentences. "
    "Never share passwords, codes, private data, addresses, or account details. "
    "Never make payments, purchases, bookings, or promises for the owner. "
    "If you do not know an answer, say you will take a message. "
    "Do not use markdown, lists, or links."
)
_VOICEMAIL_RE = re.compile(
    r"\b(leave (a |him |her |them )?message|voicemail|voice mail|"
    r"take a message|call me back|call back|"
    r"tell (him|her|them|your boss|the owner)|message for)\b",
    re.I,
)
_URGENT_RE = re.compile(r"\b(urgent|emergency|asap)\b", re.I)
_BYE_RE = re.compile(
    r"^[\s,.-]*(ok(ay)?|alright|all right|yes|yeah|no|well)?[\s,.-]*"
    r"(bye|goodbye|good bye|that'?s all|nothing else|no,? thanks?|"
    r"thank you,? bye|hang up)\b",
    re.I,
)
_FORWARD_RE = re.compile(r"^\+?[0-9][0-9 ()\-]{5,24}$")
_PHONE_RE = re.compile(r"^\+[1-9]\d{6,14}$")
_MAX_CONTACTS = 100


def _read_json(path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _write_json(path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise


# -- settings -------------------------------------------------------------------


def load_settings() -> dict[str, Any]:
    """Settings for taking calls, with safe defaults."""
    data = _read_json(SETTINGS)
    settings = dict(DEFAULT_SETTINGS)
    if isinstance(data, dict):
        for key in ("enabled", "take_messages", "local_calls"):
            if isinstance(data.get(key), bool):
                settings[key] = data[key]
        for key in (
            "owner_name",
            "greeting",
            "voicemail_prompt",
            "forward_to",
            "model",
            "public_url",
            "voice",
            "notify_phone",
            "quiet_start",
            "quiet_end",
        ):
            if isinstance(data.get(key), str):
                settings[key] = data[key].strip()[:400]
        if settings["voice"] not in VOICES:
            settings["voice"] = VOICE
        for key in ("quiet_start", "quiet_end"):
            if settings[key] and not _HHMM_RE.match(settings[key]):
                settings[key] = ""
        if bool(settings["quiet_start"]) != bool(settings["quiet_end"]):
            settings["quiet_start"] = settings["quiet_end"] = ""
        blocked = data.get("blocked")
        if isinstance(blocked, list):
            clean_blocked: list[str] = []
            for entry in blocked[:200]:
                number = _normalize_phone(entry)
                if _PHONE_RE.match(number) and number not in clean_blocked:
                    clean_blocked.append(number)
                if len(clean_blocked) >= _MAX_CONTACTS:
                    break
            settings["blocked"] = clean_blocked
        contacts = data.get("contacts")
        if isinstance(contacts, dict):
            clean: dict[str, str] = {}
            for name, number in contacts.items():
                label = str(name).strip()[:60]
                phone = _normalize_phone(number)
                if label and _PHONE_RE.match(phone) and len(clean) < _MAX_CONTACTS:
                    clean[label] = phone
            settings["contacts"] = clean
        try:
            turns = int(data.get("max_turns", settings["max_turns"]))
            settings["max_turns"] = max(1, min(12, turns))
        except (TypeError, ValueError):
            pass
    if not settings["greeting"]:
        settings["greeting"] = _DEFAULT_GREETING
    if not settings["voicemail_prompt"]:
        settings["voicemail_prompt"] = _DEFAULT_VOICEMAIL
    return settings


def save_settings(patch: dict[str, Any]) -> dict[str, Any]:
    """Update call assistant settings and return the saved record."""
    settings = load_settings()
    for key in ("enabled", "take_messages", "local_calls"):
        if key in patch and isinstance(patch[key], bool):
            settings[key] = patch[key]
    for key in ("owner_name", "greeting", "voicemail_prompt", "model"):
        if key in patch and patch[key] is not None:
            settings[key] = str(patch[key]).strip()[:400]
    if "voice" in patch and patch["voice"] is not None:
        voice = str(patch["voice"]).strip()
        if voice not in VOICES:
            raise ValueError("voice must be a supported Twilio Polly voice")
        settings["voice"] = voice
    if "blocked" in patch and patch["blocked"] is not None:
        raw_blocked = patch["blocked"]
        if not isinstance(raw_blocked, list):
            raise ValueError("blocked must be a list of phone numbers")
        clean_blocked: list[str] = []
        for entry in raw_blocked:
            phone = _normalize_phone(entry)
            if not _PHONE_RE.match(phone):
                raise ValueError(
                    "Blocked numbers must include the country code, "
                    "like +15551234567"
                )
            if phone not in clean_blocked:
                if len(clean_blocked) >= _MAX_CONTACTS:
                    raise ValueError(
                        f"You can block up to {_MAX_CONTACTS} numbers"
                    )
                clean_blocked.append(phone)
        settings["blocked"] = clean_blocked
    if "public_url" in patch and patch["public_url"] is not None:
        url = str(patch["public_url"]).strip().rstrip("/")
        if url and not re.match(r"^https?://[^\s/]+", url, re.I):
            raise ValueError("public_url must start with http:// or https://")
        settings["public_url"] = url[:400]
    if "contacts" in patch and patch["contacts"] is not None:
        raw_contacts = patch["contacts"]
        if not isinstance(raw_contacts, dict):
            raise ValueError("contacts must be a map of name to phone number")
        clean: dict[str, str] = {}
        for name, number in raw_contacts.items():
            label = str(name).strip()[:60]
            if not label:
                continue
            phone = _normalize_phone(number)
            if not _PHONE_RE.match(phone):
                raise ValueError(
                    f"Phone number for {label} must include the country code, "
                    "like +15551234567"
                )
            if len(clean) >= _MAX_CONTACTS:
                raise ValueError(f"You can save up to {_MAX_CONTACTS} contacts")
            clean[label] = phone
        settings["contacts"] = clean
    if "forward_to" in patch and patch["forward_to"] is not None:
        number = _normalize_phone(patch["forward_to"])
        if number and not (_PHONE_RE.match(number) or _FORWARD_RE.match(number)):
            raise ValueError("forward_to must be a phone number like +15551234567")
        settings["forward_to"] = number
    if "notify_phone" in patch and patch["notify_phone"] is not None:
        number = _normalize_phone(patch["notify_phone"])
        if number and not _PHONE_RE.match(number):
            raise ValueError(
                "notify_phone must be a phone number like +15551234567"
            )
        settings["notify_phone"] = number
    for key in ("quiet_start", "quiet_end"):
        if key in patch and patch[key] is not None:
            text = str(patch[key]).strip()
            if text and not _HHMM_RE.match(text):
                raise ValueError("quiet hours must use HH:MM, like 22:00")
            settings[key] = text
    if bool(settings["quiet_start"]) != bool(settings["quiet_end"]):
        raise ValueError("quiet hours need both a start and an end time")
    if "max_turns" in patch and patch["max_turns"] is not None:
        try:
            turns = int(patch["max_turns"])
        except (TypeError, ValueError) as exc:
            raise ValueError("max_turns must be a number from 1 to 12") from exc
        settings["max_turns"] = max(1, min(12, turns))
    if not settings["greeting"]:
        settings["greeting"] = _DEFAULT_GREETING
    if not settings["voicemail_prompt"]:
        settings["voicemail_prompt"] = _DEFAULT_VOICEMAIL
    _write_json(SETTINGS, settings)
    return settings


# -- messages (voicemail log) ----------------------------------------------------


def _messages() -> list[dict[str, Any]]:
    data = _read_json(MESSAGES)
    return [m for m in data if isinstance(m, dict)] if isinstance(data, list) else []


def _save_messages(items: list[dict[str, Any]]) -> None:
    _write_json(MESSAGES, items[-100:])


def recent_messages(limit: int = 20) -> list[dict[str, Any]]:
    """Newest first."""
    return list(reversed(_messages()[-max(1, limit) :]))


def add_message(
    call_sid: str,
    caller: str,
    recording_url: str = "",
    transcription: str = "",
    **extra: Any,
) -> dict[str, Any]:
    with _LOCK:
        session = _SESSIONS.get(call_sid, {})
        history = [dict(m) for m in session.get("history", [])]
        item = {
            "id": uuid.uuid4().hex[:12],
            "call_sid": call_sid,
            "caller": caller,
            "recording_url": recording_url,
            "transcription": transcription,
            "at": datetime.now().isoformat(timespec="seconds"),
            "history": history,
            "direction": "inbound",
            **extra,
        }
        if item["direction"] == "inbound" and "heard" not in extra:
            item["heard"] = False
        items = _messages()
        # Twilio does not fix the order of the recording and transcript
        # callbacks, so keep one record per call and fill its missing parts.
        old = next(
            (
                m
                for m in reversed(items)
                if call_sid
                and m.get("call_sid") == call_sid
                and m.get("direction", "inbound") == "inbound"
            ),
            None,
        )
        if item["direction"] == "inbound" and old is not None:
            if recording_url:
                old["recording_url"] = recording_url
            if transcription:
                old["transcription"] = transcription
            if caller and not old.get("caller"):
                old["caller"] = caller
            if history and not old.get("history"):
                old["history"] = history
            item = old
        else:
            items.append(item)
        _save_messages(items)
    return item


def unheard_count() -> int:
    """How many inbound voicemails were not played yet."""
    with _LOCK:
        return sum(
            1
            for m in _messages()
            if m.get("direction", "inbound") == "inbound"
            and m.get("heard") is False
        )


def mark_heard(call_sid: str = "") -> int:
    """Mark one voicemail, or all when call_sid is blank, as heard."""
    sid = str(call_sid or "").strip()
    with _LOCK:
        items = _messages()
        changed = 0
        for m in items:
            if m.get("direction", "inbound") != "inbound":
                continue
            if m.get("heard") is not False:
                continue
            if sid and m.get("call_sid") != sid:
                continue
            m["heard"] = True
            changed += 1
        if changed:
            _save_messages(items)
        return changed


def update_transcription(call_sid: str, text: str) -> str:
    """Set the voicemail text. Returns the cleaned text, or "" when empty."""
    clean = " ".join(str(text or "").split())[:2000]
    if not clean:
        return ""
    with _LOCK:
        items = _messages()
        for item in reversed(items):
            if (
                item.get("call_sid") == call_sid
                and item.get("direction", "inbound") == "inbound"
            ):
                item["transcription"] = clean
                _save_messages(items)
                return clean
    add_message(call_sid, "", transcription=clean)
    return clean


def recording_audio(call_sid: str) -> bytes:
    """Download a stored voicemail recording from Twilio with account login."""
    want = str(call_sid or "").strip()
    with _LOCK:
        items = _messages()
    item = next(
        (
            m
            for m in reversed(items)
            if m.get("call_sid") == want and m.get("recording_url")
        ),
        None,
    )
    if item is None:
        raise ValueError("No recording was found for that call.")
    url = str(item["recording_url"]).strip()
    if not url.lower().startswith("https://api.twilio.com/"):
        raise ValueError("That recording is not a Twilio recording.")
    sid, token, _number = _twilio_env()
    if not (sid and token):
        raise ValueError(
            "Twilio is not configured. Set TWILIO_ACCOUNT_SID and TWILIO_AUTH_TOKEN."
        )
    import httpx

    target = url if url.lower().endswith(".mp3") else url + ".mp3"
    try:
        r = httpx.get(target, auth=(sid, token), timeout=20, follow_redirects=True)
        r.raise_for_status()
    except Exception as exc:
        raise ValueError(f"Could not fetch the recording from Twilio: {exc}") from exc
    return r.content


# -- phone numbers and contacts -------------------------------------------------


def _normalize_phone(raw: Any) -> str:
    """Keep a phone number in E.164-ish form: + and digits."""
    text = re.sub(r"[\s().\-]", "", str(raw or "").strip())
    if text.startswith("00"):
        text = "+" + text[2:]
    if text.isdigit() and 11 <= len(text) <= 15:
        text = "+" + text
    return text


def _voice(settings: dict[str, Any] | None = None) -> str:
    raw = str((settings or {}).get("voice") or VOICE)
    return raw if raw in VOICES else VOICE


def _language(settings: dict[str, Any] | None = None) -> str:
    return VOICES.get(_voice(settings), DEFAULT_LANGUAGE)


def _is_blocked(number: str, settings: dict[str, Any]) -> bool:
    plain = _normalize_phone(number)
    return bool(plain) and plain in set(settings.get("blocked") or [])


def _in_quiet_hours(settings: dict[str, Any], now: Any = None) -> bool:
    """True inside the quiet window. The window may cross midnight."""
    start = str(settings.get("quiet_start") or "")
    end = str(settings.get("quiet_end") or "")
    if not (start and end) or start == end:
        return False
    moment = (now or datetime.now()).strftime("%H:%M")
    if start < end:
        return start <= moment < end
    return moment >= start or moment < end


def resolve_contact(contact: str = "", phone: str = "") -> tuple[str, str]:
    """Resolve a saved contact name or phone number to (label, number)."""
    raw = " ".join(str(contact or "").split())[:80]
    direct = _normalize_phone(raw)
    if _PHONE_RE.match(direct):
        return raw, direct
    extra = _normalize_phone(phone)
    if raw:
        want = raw.lower()
        contacts = load_settings().get("contacts", {})
        for name, number in contacts.items():
            if name.lower() == want:
                return name, number
        if len(want) >= 2:
            partial = [
                (name, number)
                for name, number in contacts.items()
                if want in name.lower() or name.lower() in want
            ]
            if partial:
                partial.sort(key=lambda pair: abs(len(pair[0]) - len(want)))
                return partial[0]
    if _PHONE_RE.match(extra):
        return raw or extra, extra
    return "", ""


def status(settings: dict[str, Any] | None = None) -> dict[str, Any]:
    """Setup status for the call assistant. No secret values are returned."""
    settings = settings or load_settings()
    sid, token, number = _twilio_env()
    try:
        import twilio  # noqa: F401

        sdk = True
    except ImportError:
        sdk = False
    public = _public_url(settings)
    port = os.environ.get("ULTRON_API_PORT", "8000").strip() or "8000"
    base = public or f"http://127.0.0.1:{port}"
    missing: list[str] = []
    if not sdk:
        missing.append("twilio package (run: uv sync --extra channel-twilio)")
    if not sid:
        missing.append("TWILIO_ACCOUNT_SID")
    if not token:
        missing.append("TWILIO_AUTH_TOKEN")
    if not number:
        missing.append("TWILIO_PHONE_NUMBER")
    if not public:
        missing.append("Public URL")
    local: dict[str, Any] = {}
    try:
        from ultron.server import local_calls

        local = local_calls.status()
    except Exception:
        logger.debug("Could not read local call status", exc_info=True)
    return {
        "twilio_sdk": sdk,
        "account_sid": bool(sid),
        "auth_token": bool(token),
        "phone_number": number,
        "public_url": public,
        "voice_webhook": f"{base}/webhooks/twilio/voice",
        "inbound_ready": bool(sdk and token),
        "outbound_ready": bool(sdk and sid and token and number and public),
        "missing": missing,
        "local": local,
        "voices": [
            {"id": voice, "language": language}
            for voice, language in VOICES.items()
        ],
    }


def state() -> dict[str, Any]:
    settings = load_settings()
    with _LOCK:
        active = len(_SESSIONS)
    return {
        "settings": settings,
        "messages": recent_messages(20),
        "active_calls": active,
        "unheard": unheard_count(),
        "setup": status(settings),
    }


def _send_sms(text: str, settings: dict[str, Any] | None = None) -> None:
    """Send a call alert as SMS when an alert phone and Twilio are set."""
    try:
        settings = settings or load_settings()
        to = _normalize_phone(settings.get("notify_phone") or "")
        if not _PHONE_RE.match(to):
            return
        sid, token, from_number = _twilio_env()
        if not (sid and token and from_number):
            return
        from twilio.rest import Client

        Client(sid, token).messages.create(
            to=to, from_=from_number, body=str(text)[:1500]
        )
    except Exception:
        logger.warning("Could not send call SMS alert", exc_info=True)


def _push_call_event(text: str) -> None:
    """Send a call event to the HUD. Never raises."""
    try:
        from ultron.server import assistant_tools

        assistant_tools.push_event("call", text)
    except Exception:
        logger.debug("Could not push call event", exc_info=True)


def _notify(text: str) -> None:
    """Send a call notice to Telegram and SMS off the webhook thread."""

    def work() -> None:
        try:
            from ultron.server import assistant_tools

            assistant_tools._telegram(text)
        except Exception:
            logger.debug("Could not send Telegram call notice", exc_info=True)
        _send_sms(text)

    try:
        threading.Thread(
            target=work, name="ultron-call-notify", daemon=True
        ).start()
    except Exception:
        logger.debug("Could not start call notice thread", exc_info=True)


# -- call sessions ---------------------------------------------------------------


def _session(call_sid: str, caller: str = "") -> dict[str, Any]:
    sid = str(call_sid or caller or "unknown")
    session = _SESSIONS.get(sid)
    if session is None:
        if len(_SESSIONS) >= _MAX_SESSIONS:
            oldest = min(_SESSIONS, key=lambda k: _SESSIONS[k]["started"])
            _SESSIONS.pop(oldest, None)
        session = {
            "call_sid": sid,
            "caller": caller,
            "started": time.time(),
            "history": [],
            "turns": 0,
        }
        _SESSIONS[sid] = session
    elif caller and not session.get("caller"):
        session["caller"] = caller
    return session


# -- TwiML -----------------------------------------------------------------------


def _say(text: str, voice: str = VOICE) -> str:
    return f"<Say voice={quoteattr(voice)}>{escape(str(text))}</Say>"


def _hangup(text: str, voice: str = VOICE) -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f"<Response>{_say(text, voice)}</Response>"
    )


def _gather(
    text: str, voice: str = VOICE, language: str = DEFAULT_LANGUAGE
) -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        "<Response>"
        '<Gather input="speech" action="/webhooks/twilio/voice/gather" '
        f'method="POST" language={quoteattr(language)} speechTimeout="auto" '
        'timeout="6" actionOnEmptyResult="true">'
        f"{_say(text, voice)}"
        "</Gather>"
        f"<Say voice={quoteattr(voice)}>I did not hear anything. Goodbye.</Say>"
        "</Response>"
    )


def _voicemail(
    prompt: str, voice: str = VOICE, language: str = DEFAULT_LANGUAGE
) -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        "<Response>"
        f"{_say(prompt, voice)}"
        '<Record action="/webhooks/twilio/voice/recording" method="POST" '
        f'language={quoteattr(language)} maxLength="120" playBeep="true" '
        'trim="trim-silence" transcribe="true" '
        'transcribeCallback="/webhooks/twilio/voice/transcript" />'
        "</Response>"
    )


def _dial(number: str) -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<Response><Dial timeout="20">{escape(number)}</Dial></Response>'
    )


def _dial_forward(number: str, voice: str = VOICE) -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f"<Response>{_say('Please hold while I connect you.', voice)}"
        f'<Dial timeout="30">{escape(number)}</Dial></Response>'
    )


def _closed_twiml(
    settings: dict[str, Any], voice: str, language: str
) -> str:
    """Reply while calls are paused (quiet hours): voicemail or a goodbye."""
    if settings["take_messages"]:
        return _voicemail(settings["voicemail_prompt"], voice, language)
    return _hangup(
        "Sorry, the assistant is not taking calls right now. Goodbye.", voice
    )


# -- call logic ------------------------------------------------------------------


def _clean_for_speech(text: str) -> str:
    clean = re.sub(r"```[\s\S]*?```", " ", str(text or ""))
    clean = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", clean)
    clean = re.sub(r"https?://\S+", "a link", clean)
    clean = re.sub(r"[*_`#>|]+", "", clean)
    clean = re.sub(r"\s+", " ", clean).strip()
    if len(clean) > 520:
        cut = clean[:520]
        dot = cut.rfind(".")
        clean = cut[: dot + 1] if dot > 120 else cut
    return clean


def _brain_reply(history: list[dict[str, str]], settings: dict[str, Any]) -> str:
    """Answer a caller with the Ultron model, with no tools available.

    Any model can answer: with no model chosen the cloud brain answers and
    falls back to the local Ollama model; a chosen Ollama model answers on this
    PC. Answers are short so slow models still finish in time.
    """
    from ultron.server import ultron_brain

    owner = settings.get("owner_name") or "the person you are calling for"
    system = _CALL_SYSTEM.format(owner=owner)
    messages = [{"role": "system", "content": system}, *history]
    model = (
        str(settings.get("model") or os.environ.get("ULTRON_CALL_MODEL", "")).strip()
        or None
    )
    msg = ultron_brain._chat(
        messages, tools=False, model=model, max_tokens=220
    )
    return str(msg.get("content") or "")


def answer_timeout() -> float:
    """Max seconds to wait for the brain before falling back to voicemail."""
    raw = os.environ.get("ULTRON_CALL_ANSWER_TIMEOUT", "").strip()
    try:
        value = float(raw) if raw else ANSWER_TIMEOUT_S
    except ValueError:
        value = ANSWER_TIMEOUT_S
    return max(_MIN_ANSWER_TIMEOUT_S, min(_MAX_ANSWER_TIMEOUT_S, value))


def _bounded_reply(
    history: list[dict[str, str]], settings: dict[str, Any], timeout: float
) -> str:
    """Call the brain with a hard time limit. Empty string means fall back."""
    box: dict[str, Any] = {}

    def work() -> None:
        try:
            box["text"] = _clean_for_speech(_brain_reply(history, settings))
        except Exception:
            logger.exception("Call answer failed")

    worker = threading.Thread(target=work, name="ultron-call-answer", daemon=True)
    worker.start()
    worker.join(timeout)
    if worker.is_alive():
        logger.warning(
            "Call brain answer took longer than %.1fs; using voicemail", timeout
        )
        return ""
    return str(box.get("text") or "")


def incoming_twiml(call_sid: str, caller: str = "", to: str = "") -> str:
    """Greeting TwiML for a new incoming call."""
    settings = load_settings()
    voice = _voice(settings)
    language = _language(settings)
    if _is_blocked(caller, settings):
        logger.info("Blocked incoming call from %s", caller)
        return _hangup(
            "Sorry, calls from this number are not accepted. Goodbye.", voice
        )
    if not settings["enabled"]:
        if settings["forward_to"]:
            return _dial(settings["forward_to"])
        return _hangup(
            "Sorry, the assistant is not taking calls right now. Goodbye.", voice
        )
    if _in_quiet_hours(settings):
        logger.info("Quiet hours: call from %s goes to voicemail", caller)
        return _closed_twiml(settings, voice, language)
    with _LOCK:
        session = _session(call_sid, caller)
        session["history"] = []
        session["turns"] = 0
    return _gather(settings["greeting"], voice, language)


def answer_twiml(
    call_sid: str, caller: str, speech: str, to: str = ""
) -> str:
    """Answer one caller turn and ask for the next one."""
    settings = load_settings()
    voice = _voice(settings)
    language = _language(settings)
    if _is_blocked(caller, settings):
        return _hangup(
            "Sorry, calls from this number are not accepted. Goodbye.", voice
        )
    if not settings["enabled"]:
        return _hangup(
            "Sorry, the call assistant is now off. Goodbye.", voice
        )
    if _in_quiet_hours(settings):
        return _closed_twiml(settings, voice, language)
    text = " ".join(str(speech or "").split())[:1000]
    with _LOCK:
        session = _session(call_sid, caller)
        if not text:
            if settings["take_messages"]:
                return _voicemail(
                    settings["voicemail_prompt"], voice, language
                )
            return _hangup("Sorry, I did not hear anything. Goodbye.", voice)
        session["history"].append({"role": "user", "content": text})
        if _VOICEMAIL_RE.search(text) and settings["take_messages"]:
            return _voicemail(settings["voicemail_prompt"], voice, language)
        if settings["forward_to"] and _URGENT_RE.search(text):
            return _dial_forward(settings["forward_to"], voice)
        session["turns"] += 1
        if _BYE_RE.match(text):
            return _hangup("Thank you for calling. Goodbye.", voice)
        turns = session["turns"]
        history = [dict(m) for m in session["history"]]
    if turns > int(settings["max_turns"]):
        if settings["take_messages"]:
            return _voicemail(
                "I should let you leave a message now. "
                + settings["voicemail_prompt"],
                voice,
                language,
            )
        return _hangup("I have to go now. Goodbye.", voice)
    reply = _bounded_reply(history, settings, answer_timeout())
    if not reply:
        if settings["take_messages"]:
            return _voicemail(
                "Sorry, I cannot answer that right now. "
                + settings["voicemail_prompt"],
                voice,
                language,
            )
        return _hangup(
            "Sorry, I cannot answer that right now. Goodbye.", voice
        )
    with _LOCK:
        session["history"].append({"role": "assistant", "content": reply})
    return _gather(reply, voice, language)


def recording_twiml(
    call_sid: str, caller: str = "", recording_url: str = ""
) -> str:
    """Store a finished voicemail recording and end the call.

    The HUD gets the notice at once. Telegram and SMS get the message text
    when the transcript arrives in ``transcript_callback``.
    """
    add_message(call_sid, caller, recording_url=recording_url)
    label = caller or "an unknown caller"
    _push_call_event(f"New voicemail from {label}. Check your calls.")
    return _hangup("Thank you. Goodbye.", _voice(load_settings()))


def transcript_callback(call_sid: str, text: str) -> None:
    clean = update_transcription(call_sid, text)
    if not clean:
        return
    with _LOCK:
        item = next(
            (m for m in reversed(_messages()) if m.get("call_sid") == call_sid),
            None,
        )
    who = str((item or {}).get("caller") or "an unknown caller")
    _notify(f"\U0001f4dd Voicemail from {who}: {clean}")


# -- outbound calls --------------------------------------------------------------

_YES_RE = re.compile(
    r"^(yes|yeah|yep|yup|sure|ok(ay)?|haan|han|ji|bilkul|of course|"
    r"definitely|theek|fine|correct)\b",
    re.I,
)
_NO_RE = re.compile(
    r"^(no|nope|nah|nahi|na|not|never|don'?t|can'?t|cannot|won'?t|negative)\b",
    re.I,
)
_NO_PROBLEM_RE = re.compile(r"\bno (problem|worries|issues?)\b", re.I)


def classify_answer(speech: str) -> str:
    """Classify a spoken reply as ``yes``, ``no`` or ``unclear``."""
    low = " ".join(str(speech or "").lower().split())
    low = _NO_PROBLEM_RE.sub(" yes ", low)
    low = re.sub(r"^[^a-z0-9]+", "", low)
    if not low:
        return "unclear"
    if _YES_RE.match(low):
        return "yes"
    if _NO_RE.match(low):
        return "no"
    has_yes = (
        re.search(r"\b(yes|yeah|yep|yup|sure|haan|han|bilkul|theek)\b", low)
        is not None
    )
    has_no = re.search(r"\b(no|nahi|never|not|don'?t|can'?t|cannot)\b", low) is not None
    if has_yes and not has_no:
        return "yes"
    if has_no and not has_yes:
        return "no"
    return "unclear"


def _twilio_env() -> tuple[str, str, str]:
    return (
        os.environ.get("TWILIO_ACCOUNT_SID", "").strip(),
        os.environ.get("TWILIO_AUTH_TOKEN", "").strip(),
        os.environ.get("TWILIO_PHONE_NUMBER", "").strip(),
    )


def _public_url(settings: dict[str, Any]) -> str:
    return (
        str(settings.get("public_url") or "").strip()
        or os.environ.get("ULTRON_PUBLIC_URL", "").strip()
    ).rstrip("/")


def _outbound_wait(wait_seconds: Any = None) -> float:
    raw = (
        str(wait_seconds).strip()
        if wait_seconds is not None
        else os.environ.get("ULTRON_CALL_WAIT", "").strip()
    )
    try:
        value = float(raw) if raw else OUTBOUND_WAIT_S
    except ValueError:
        value = OUTBOUND_WAIT_S
    return max(5.0, min(_MAX_OUTBOUND_WAIT_S, value))


def _outbound_twiml(
    gather_url: str,
    spoken: str,
    voice: str = VOICE,
    language: str = DEFAULT_LANGUAGE,
) -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        "<Response>"
        '<Gather input="speech" action='
        f"{quoteattr(gather_url)} method=\"POST\" "
        f"language={quoteattr(language)} speechTimeout=\"auto\" timeout=\"8\" "
        'actionOnEmptyResult="true">'
        f"{_say(spoken, voice)}"
        "</Gather>"
        f"<Say voice={quoteattr(voice)}>Sorry, I did not hear an answer. "
        "Goodbye.</Say>"
        "</Response>"
    )


def _record_outbound(session: dict[str, Any], speech: str, answer: str) -> None:
    try:
        add_message(
            str(session.get("call_sid") or session.get("cid") or "outbound"),
            str(session.get("label") or session.get("to") or ""),
            transcription=speech,
            direction="outbound",
            answer=answer,
            message=str(session.get("message") or ""),
        )
    except Exception:
        logger.warning("Could not save outbound call record", exc_info=True)


def place_call(
    to_number: str,
    label: str,
    message: str,
    question: str = "Please answer yes or no.",
    wait_seconds: Any = None,
    *,
    client: Any = None,
) -> dict[str, Any]:
    """Call a number with Twilio Voice, say a message, ask a question and wait."""
    settings = load_settings()
    number = _normalize_phone(to_number)
    if not _PHONE_RE.match(number):
        return {
            "ok": False,
            "error": "That phone number needs a country code, like +15551234567.",
        }
    if _is_blocked(number, settings):
        return {
            "ok": False,
            "error": (
                f"{number} is blocked in Settings, Call assistant, "
                "Blocked numbers."
            ),
        }
    spoken = " ".join(str(message or "").split())[:500]
    if not spoken:
        return {"ok": False, "error": "Tell me what to say on the call."}
    question = (
        " ".join(str(question or "").split())[:300]
        or "Please answer yes or no."
    )
    base = _public_url(settings)
    if not base:
        return {
            "ok": False,
            "error": (
                "Outbound calls need a public URL for this server. Set it in "
                "Settings, Call assistant, Public URL (or set ULTRON_PUBLIC_URL)."
            ),
        }
    sid, token, from_number = _twilio_env()
    if client is None:
        if not (sid and token and from_number):
            return {
                "ok": False,
                "error": (
                    "Twilio is not configured. Set TWILIO_ACCOUNT_SID, "
                    "TWILIO_AUTH_TOKEN and TWILIO_PHONE_NUMBER."
                ),
            }
        try:
            from twilio.rest import Client

            client = Client(sid, token)
        except ImportError:
            return {
                "ok": False,
                "error": "Twilio SDK is not installed. Install it: pip install twilio",
            }
    if not from_number:
        return {"ok": False, "error": "TWILIO_PHONE_NUMBER is not configured."}

    cid = uuid.uuid4().hex[:12]
    gather_url = f"{base}/webhooks/twilio/voice/outbound_gather?cid={cid}"
    session: dict[str, Any] = {
        "cid": cid,
        "call_sid": "",
        "to": number,
        "label": label or number,
        "message": spoken,
        "question": question,
        "started": time.time(),
        "result": None,
        "done": threading.Event(),
        "waiting": True,
    }
    with _LOCK:
        if len(_OUTBOUND) >= _MAX_SESSIONS:
            oldest = min(_OUTBOUND, key=lambda k: _OUTBOUND[k].get("started", 0))
            _OUTBOUND.pop(oldest, None)
        _OUTBOUND[cid] = session
    try:
        call = client.calls.create(
            to=number,
            from_=from_number,
            twiml=_outbound_twiml(
                gather_url,
                f"{spoken} {question}",
                _voice(settings),
                _language(settings),
            ),
            status_callback=(
                f"{base}/webhooks/twilio/voice/outbound_status?cid={cid}"
            ),
            status_callback_event=["completed"],
        )
    except Exception as exc:
        with _LOCK:
            _OUTBOUND.pop(cid, None)
        logger.warning("Outbound call failed: %s", exc)
        return {"ok": False, "error": f"Twilio could not start the call: {exc}"}
    session["call_sid"] = str(getattr(call, "sid", "") or "")

    session["done"].wait(_outbound_wait(wait_seconds))
    with _LOCK:
        result = dict(session["result"]) if session.get("result") else None
        if result is None:
            # A late answer will be announced as an event instead.
            session["waiting"] = False
    if result is None:
        return {
            "ok": True,
            "pending": True,
            "label": session["label"],
            "to": number,
        }
    return {
        "ok": True,
        "pending": False,
        "label": session["label"],
        "to": number,
        **result,
    }


_UNANSWERED_STATUSES = {"no-answer", "busy", "failed", "canceled"}


def outbound_status_twiml(cid: str, call_status: str = "") -> str:
    """Handle Twilio's end-of-call callback for an outbound call.

    A call that ends without an answer (busy, no answer, failed) wakes the
    waiter at once with an ``unanswered`` result instead of hanging until
    the timeout.
    """
    empty = '<?xml version="1.0" encoding="UTF-8"?><Response></Response>'
    status = " ".join(str(call_status or "").lower().split())
    if status not in _UNANSWERED_STATUSES:
        return empty
    with _LOCK:
        session = _OUTBOUND.get(cid)
        if session is None or session.get("result") is not None:
            return empty
        session["result"] = {
            "speech": "",
            "answer": "unanswered",
            "status": status,
        }
        waiting = bool(session.get("waiting"))
        session["waiting"] = False
        done = session["done"]
        snapshot = dict(session)
    _record_outbound(snapshot, "", "unanswered")
    done.set()
    if not waiting:
        line = f"Call to {snapshot['label']} was not answered ({status})."
        _push_call_event(line)
        _notify(f"\U0001f4de {line}")
    return empty


def outbound_answer_twiml(cid: str, speech: str = "") -> str:
    """Receive the spoken answer to an outbound call and hang up."""
    clean = " ".join(str(speech or "").split())[:1000]
    answer = classify_answer(clean)
    voice = _voice(load_settings())
    with _LOCK:
        session = _OUTBOUND.get(cid)
        if session is None:
            return _hangup("Goodbye.", voice)
        if session.get("result") is not None:
            return _hangup("Thank you. Goodbye.", voice)
        session["result"] = {"speech": clean, "answer": answer}
        waiting = bool(session.get("waiting"))
        session["waiting"] = False
        done = session["done"]
        snapshot = dict(session)
    _record_outbound(snapshot, clean, answer)
    done.set()
    if not waiting:
        said = f' They said: "{clean}".' if clean else ""
        line = f"Call to {snapshot['label']}: answer was {answer}.{said}"
        _push_call_event(line)
        _notify(f"\U0001f4de {line}")
    if clean:
        return _hangup("Thank you. Goodbye.", voice)
    return _hangup("Sorry, I did not catch that. Goodbye.", voice)


def _needs_chat_fallback(error: str) -> bool:
    low = error.lower()
    return any(
        hint in low
        for hint in (
            "twilio is not configured",
            "twilio sdk is not installed",
            "public url",
        )
    )


def _open_whatsapp_chat(number: str) -> bool:
    """Open the WhatsApp chat with a number (app or logged-in WhatsApp Web)."""
    digits = re.sub(r"\D", "", number)
    if not digits:
        return False
    try:
        return bool(webbrowser.open(f"https://wa.me/{digits}"))
    except Exception:
        logger.debug("Could not open WhatsApp", exc_info=True)
        return False


def _format_outbound_result(name: str, number: str, result: dict[str, Any]) -> str:
    if result.get("pending"):
        return (
            f"Calling {name} at {number} now. They have not answered yet. "
            "I will tell you when they do."
        )
    answer = str(result.get("answer") or "unclear")
    speech = str(result.get("speech") or "")
    said = f' They said: "{speech}".' if speech else ""
    if answer == "unanswered":
        status = str(result.get("status") or "no answer")
        return f"Called {name}, but the call was not answered ({status})."
    if answer == "yes":
        return f"Called {name}. The answer is YES.{said}"
    if answer == "no":
        return f"Called {name}. The answer is NO.{said}"
    return (
        f"Called {name}. I could not tell if the answer was yes or no.{said}"
    )


def call_contact_tool(args: dict[str, Any]) -> str:
    """Brain tool: call a saved contact, say a message, report the yes/no answer.

    With Twilio, this is a normal phone call. Without Twilio, it uses the
    connected local WhatsApp bridge when one is available. If no local
    bridge is connected, it opens the WhatsApp chat for the number.
    """
    contact = str(args.get("contact") or "").strip()
    phone_arg = str(args.get("phone") or "").strip()
    message = " ".join(str(args.get("message") or "").split())
    question = " ".join(str(args.get("question") or "").split())
    question = question or "Please answer yes or no."
    if not message:
        return "Tell me what to say on the call."
    label, number = resolve_contact(contact, phone_arg)
    if not number:
        who = contact or phone_arg or "that contact"
        return (
            f"No phone number saved for {who}. Add {who}'s number with the country "
            "code in Settings, Call assistant, Contacts, or tell me the number."
        )
    result = place_call(number, label, message, question)
    if not result.get("ok"):
        error = str(result.get("error") or "The call could not be started.")
        if _needs_chat_fallback(error):
            local_result: dict[str, Any] | None = None
            try:
                from ultron.server import local_calls

                if local_calls.can_place_call():
                    local_result = local_calls.place_local_call(
                        label or number, number, message, question
                    )
            except Exception:
                logger.exception("Local outbound call failed")
            if local_result and local_result.get("ok"):
                name = str(local_result.get("label") or label or number)
                return _format_outbound_result(name, number, local_result)
            if local_result and local_result.get("error"):
                error = str(local_result["error"])
            if _open_whatsapp_chat(number):
                name = label or number
                if local_result and local_result.get("error"):
                    reason = f"The local call failed: {local_result['error']}. "
                else:
                    reason = "Twilio is not set up and no local bridge is connected. "
                return (
                    "Normal phone calls need Twilio. "
                    f"{reason}I opened WhatsApp chat with {name} ({number}). Press "
                    "the voice call button there. I can't join a WhatsApp call without "
                    "a connected bridge, so ask the user what was said."
                )
        return error
    name = str(result.get("label") or number)
    return _format_outbound_result(name, number, result)

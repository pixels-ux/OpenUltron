"""Answer voice calls locally, without Twilio.

The WhatsApp bridge forwards call signaling and 16 kHz mono Float32 PCM
chunks as JSON lines.  This module intercepts incoming calls, answers them,
runs a small energy-based VAD on the caller's audio, transcribes speech with
the local speech backend, asks the Ultron brain for a short reply (no tools),
and sends TTS audio back to the call.

All processing stays on this computer unless the chosen speech backend is a
cloud backend.
"""

from __future__ import annotations

import array
import base64
import io
import logging
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import wave
from pathlib import Path
from typing import Any, Callable

from ultron.server import call_assistant

logger = logging.getLogger(__name__)

_LOCK = threading.RLock()
_SESSIONS: dict[str, dict[str, Any]] = {}
_DIALING: dict[str, dict[str, Any]] = {}
_ADAPTERS: dict[str, Callable[[dict[str, Any]], None]] = {}
_MAX_SESSIONS = 100

SAMPLE_RATE = 16000
VAD_THRESHOLD = 0.015
END_SILENCE_S = 0.75
MIN_VOICED_S = 0.35
MAX_SPEECH_S = 12.0
PRE_ROLL_CHUNKS = 8
LOCAL_ANSWER_TIMEOUT_S = 20.0

_STT_BACKEND: Any = None
_STT_PROBED = False
_TTS_BACKEND: Any = None
_TTS_PROBED = False


# -- adapter registry -------------------------------------------------------------


def register_adapter(adapter: str, send_cmd: Callable[[dict[str, Any]], None]) -> None:
    """Register a local call adapter's command writer."""
    name = str(adapter or "").strip()
    if not name or send_cmd is None:
        return
    with _LOCK:
        _ADAPTERS[name] = send_cmd


def unregister_adapter(adapter: str) -> None:
    name = str(adapter or "").strip()
    with _LOCK:
        _ADAPTERS.pop(name, None)


def available_adapters() -> list[str]:
    with _LOCK:
        names = list(_ADAPTERS)
    return sorted(names)


def can_place_call() -> bool:
    """True when the local WhatsApp bridge can place an outbound call."""
    with _LOCK:
        return "whatsapp" in _ADAPTERS


def status() -> dict[str, Any]:
    with _LOCK:
        active = sum(1 for s in _SESSIONS.values() if not s.get("ended"))
        adapters = sorted(_ADAPTERS)
    return {
        "enabled": bool(call_assistant.load_settings().get("local_calls", True)),
        "adapters": adapters,
        "whatsapp_available": "whatsapp" in adapters,
        "normal_phone_note": "Not set up. Normal phone calls need Twilio.",
        "active_calls": active,
    }


# -- small helpers ----------------------------------------------------------------


def _send_adapter(adapter: str, cmd: dict[str, Any]) -> bool:
    with _LOCK:
        sender = _ADAPTERS.get(adapter)
    if sender is None:
        return False
    try:
        sender(cmd)
        return True
    except Exception:
        logger.debug("Could not write %s call command", adapter, exc_info=True)
        return False


def _send_session(session: dict[str, Any], cmd: dict[str, Any]) -> bool:
    sender = session.get("sender")
    if sender is not None:
        try:
            sender(cmd)
            return True
        except Exception:
            logger.debug("Could not write call command", exc_info=True)
            return False
    return _send_adapter(str(session.get("adapter") or ""), cmd)


def _caller_number(event: dict[str, Any]) -> str:
    raw = str(
        event.get("caller_pn")
        or event.get("phone")
        or event.get("from")
        or event.get("caller")
        or ""
    ).strip()
    if "@" in raw:
        raw = raw.split("@", 1)[0]
    raw = raw.split(":", 1)[0]
    digits = re.sub(r"\D", "", raw)
    if 6 <= len(digits) <= 15:
        return call_assistant._normalize_phone("+" + digits)
    return raw[:120]


def _contact_label(number: str, fallback: str = "") -> str:
    settings = call_assistant.load_settings()
    plain = call_assistant._normalize_phone(number)
    for name, saved in (settings.get("contacts") or {}).items():
        if saved == plain:
            return name
    return fallback or number or "unknown caller"


def _session(call_id: str) -> dict[str, Any] | None:
    with _LOCK:
        return _SESSIONS.get(call_id)


def _new_session(
    call_id: str,
    *,
    adapter: str,
    direction: str,
    caller: str,
    label: str,
    sender: Callable[[dict[str, Any]], None] | None,
    quiet: bool = False,
) -> dict[str, Any]:
    with _LOCK:
        if len(_SESSIONS) >= _MAX_SESSIONS:
            oldest = min(_SESSIONS, key=lambda k: _SESSIONS[k].get("started", 0))
            _SESSIONS.pop(oldest, None)
        session = {
            "call_id": call_id,
            "adapter": adapter,
            "direction": direction,
            "caller": caller,
            "label": label,
            "sender": sender,
            "started": time.time(),
            "state": "incoming" if direction == "inbound" else "dialing",
            "ended": False,
            "recorded": False,
            "outbound_done": False,
            "greeted": False,
            "history": [],
            "turns": 0,
            "busy": False,
            "quiet": quiet,
            "taking_message": False,
            "end_after_greeting": False,
            "voicemail_text": "",
            "outbound": None,
            "vad": {
                "pre": [],
                "speech": [],
                "speaking": False,
                "silence": 0.0,
                "voiced": 0.0,
                "speech_s": 0.0,
            },
        }
        _SESSIONS[call_id] = session
        return session


# -- speech backends --------------------------------------------------------------


def _get_stt() -> Any:
    global _STT_BACKEND, _STT_PROBED
    if _STT_PROBED:
        return _STT_BACKEND
    _STT_PROBED = True
    try:
        from ultron.core.config import load_config
        from ultron.speech._discovery import get_speech_backend

        _STT_BACKEND = get_speech_backend(load_config())
    except Exception:
        logger.debug("Local call STT discovery failed", exc_info=True)
        _STT_BACKEND = None
    return _STT_BACKEND


def _get_tts() -> Any:
    global _TTS_BACKEND, _TTS_PROBED
    if _TTS_PROBED:
        return _TTS_BACKEND
    _TTS_PROBED = True
    try:
        from ultron.speech._tts_discovery import get_tts_backend

        _TTS_BACKEND = get_tts_backend()
    except Exception:
        logger.debug("Local call TTS discovery failed", exc_info=True)
        _TTS_BACKEND = None
    return _TTS_BACKEND


def _transcribe(wav: bytes) -> str:
    backend = _get_stt()
    if backend is None:
        return ""
    result = backend.transcribe(wav, format="wav")
    return " ".join(str(getattr(result, "text", "") or "").split())[:1000]


def _system_tts(text: str) -> bytes:
    """Offline fallback using the operating system's built-in voice."""
    clean = " ".join(str(text or "").split())[:2000]
    if not clean:
        return b""
    try:
        with tempfile.TemporaryDirectory(prefix="ultron-tts-") as tmp:
            output = os.path.join(tmp, "speech.wav")
            if sys.platform == "darwin" and shutil.which("say"):
                cmd = [
                    "say",
                    "-o",
                    output,
                    "--file-format=WAVE",
                    "--data-format=LEI16@16000",
                ]
                voice = os.environ.get("ULTRON_LOCAL_TTS_VOICE", "").strip()
                if voice:
                    cmd += ["-v", voice]
                cmd.append(clean)
                subprocess.run(
                    cmd, check=True, capture_output=True, timeout=30
                )
                return Path(output).read_bytes() if os.path.exists(output) else b""
            for exe in ("espeak-ng", "espeak"):
                if not shutil.which(exe):
                    continue
                subprocess.run(
                    [exe, "-w", output, clean],
                    check=True,
                    capture_output=True,
                    timeout=30,
                )
                return Path(output).read_bytes() if os.path.exists(output) else b""
            if sys.platform == "win32" and shutil.which("powershell"):
                script = (
                    "Add-Type -AssemblyName System.Speech; "
                    "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
                    f"$s.SetOutputToWaveFile('{output.replace(chr(39), chr(39) * 2)}'); "
                    "$s.Speak([Console]::In.ReadToEnd()); $s.Dispose()"
                )
                subprocess.run(
                    ["powershell", "-NoProfile", "-Command", script],
                    input=clean,
                    text=True,
                    check=True,
                    capture_output=True,
                    timeout=30,
                )
                return Path(output).read_bytes() if os.path.exists(output) else b""
    except Exception:
        logger.warning("System TTS fallback failed", exc_info=True)
    return b""


def _synthesize(text: str) -> bytes:
    backend = _get_tts()
    wav = b""
    if backend is not None:
        voice_id = ""
        speed = 1.0
        try:
            from ultron.core.config import load_config
            from ultron.speech._tts_discovery import (
                default_voice_for,
                voice_preferences,
            )

            config = load_config()
            preferred, voice_id, speed = voice_preferences(config)
            if getattr(backend, "backend_id", "") != preferred:
                voice_id = default_voice_for(getattr(backend, "backend_id", ""))
        except Exception:
            logger.debug("Could not read TTS voice preferences", exc_info=True)
        try:
            result = backend.synthesize(
                text,
                voice_id=voice_id,
                speed=speed,
                output_format="wav",
            )
            wav = bytes(getattr(result, "audio", b"") or b"")
        except Exception:
            logger.warning("Configured TTS backend failed", exc_info=True)
    if wav:
        return wav
    return _system_tts(text)


def _answer_timeout() -> float:
    """Time allowed for one local reply; Ollama can take longer than Twilio."""
    raw = os.environ.get("ULTRON_LOCAL_CALL_ANSWER_TIMEOUT", "").strip()
    try:
        value = float(raw) if raw else LOCAL_ANSWER_TIMEOUT_S
    except ValueError:
        value = LOCAL_ANSWER_TIMEOUT_S
    return max(1.0, min(120.0, value))


def _wav_duration_ms(wav: bytes) -> int:
    try:
        with wave.open(io.BytesIO(wav), "rb") as reader:
            frames = reader.getnframes()
            rate = reader.getframerate() or 1
            return max(250, int(frames * 1000 / rate))
    except Exception:
        return 1500


def _float_chunks_to_wav(chunks: list[array.array]) -> bytes:
    samples = array.array("h")
    for chunk in chunks:
        for value in chunk:
            try:
                f = float(value)
            except Exception:
                f = 0.0
            if f != f:  # NaN
                f = 0.0
            f = max(-1.0, min(1.0, f))
            samples.append(int(f * 32767))
    if sys.byteorder == "big":
        samples.byteswap()
    buf = io.BytesIO()
    with wave.open(buf, "wb") as writer:
        writer.setnchannels(1)
        writer.setsampwidth(2)
        writer.setframerate(SAMPLE_RATE)
        writer.writeframes(samples.tobytes())
    return buf.getvalue()


# -- call events ------------------------------------------------------------------


def _on_incoming(event: dict[str, Any], adapter: str) -> None:
    call_id = str(event.get("call_id") or "").strip()
    if not call_id or _session(call_id) is not None:
        return
    settings = call_assistant.load_settings()
    if not settings.get("local_calls", True):
        return
    caller = _caller_number(event)
    if not settings.get("enabled", True) or call_assistant._is_blocked(caller, settings):
        _send_adapter(adapter, {"type": "call.reject", "call_id": call_id, "reason": "declined"})
        return
    if event.get("is_video"):
        # Let the other linked devices ring for video calls.
        return
    raw_from = str(event.get("from") or event.get("caller") or caller)
    label = _contact_label(caller, raw_from)
    with _LOCK:
        sender = _ADAPTERS.get(adapter)
    quiet = call_assistant._in_quiet_hours(settings)
    _new_session(
        call_id,
        adapter=adapter,
        direction="inbound",
        caller=caller,
        label=label,
        sender=sender,
        quiet=quiet,
    )
    _send_adapter(adapter, {"type": "call.accept", "call_id": call_id})
    call_assistant._push_call_event(f"Incoming {adapter} call from {label}. Ultron is answering.")


def _on_dialed(event: dict[str, Any]) -> None:
    request_id = str(event.get("request_id") or "")
    call_id = str(event.get("call_id") or "").strip()
    if not call_id:
        return
    with _LOCK:
        waiter = _DIALING.get(request_id)
    if waiter is None:
        return
    adapter = str(event.get("adapter") or waiter.get("adapter") or "whatsapp")
    with _LOCK:
        sender = _ADAPTERS.get(adapter)
    session = _new_session(
        call_id,
        adapter=adapter,
        direction="outbound",
        caller=str(waiter.get("number") or ""),
        label=str(waiter.get("label") or ""),
        sender=sender,
    )
    session["outbound"] = waiter
    waiter["call_id"] = call_id


def _start_greeting(session: dict[str, Any]) -> None:
    if session.get("greeted") or session.get("ended"):
        return
    session["greeted"] = True
    settings = call_assistant.load_settings()
    if session["direction"] == "outbound":
        info = session.get("outbound") or {}
        text = f"{info.get('message') or ''} {info.get('question') or ''}".strip()
    elif session.get("quiet"):
        if settings.get("take_messages", True):
            text = settings["voicemail_prompt"]
            session["taking_message"] = True
        else:
            text = "Sorry, the assistant is not taking calls right now. Goodbye."
            session["end_after_greeting"] = True
    else:
        text = settings["greeting"]
    threading.Thread(
        target=_greet_worker,
        args=(session["call_id"], text),
        name="ultron-local-call-greet",
        daemon=True,
    ).start()


def _greet_worker(call_id: str, text: str) -> None:
    session = _session(call_id)
    if session is None or session.get("ended"):
        return
    if not text.strip():
        return
    _speak(session, text, then_end=bool(session.get("end_after_greeting")))


def _on_call_state(event: dict[str, Any], action: str) -> None:
    call_id = str(event.get("call_id") or "").strip()
    session = _session(call_id) if call_id else None
    if session is None:
        if action == "error":
            request_id = str(event.get("request_id") or "")
            with _LOCK:
                waiter = _DIALING.pop(request_id, None)
            if waiter is not None:
                waiter["error"] = str(event.get("message") or "Could not start the call")
                waiter["event"].set()
        return
    if action in ("accepted", "connected", "audio_ready", "audioReady", "streaming"):
        session["state"] = action
        if action in ("connected", "audio_ready", "audioReady", "streaming"):
            _start_greeting(session)
    elif action in ("ended", "rejected", "error"):
        _finish_session(session, action, str(event.get("reason") or event.get("message") or ""))


def _on_audio(event: dict[str, Any]) -> None:
    call_id = str(event.get("call_id") or "").strip()
    session = _session(call_id) if call_id else None
    if session is None or session.get("ended") or session.get("busy"):
        return
    raw = event.get("pcm")
    if not isinstance(raw, str) or not raw:
        return
    try:
        data = base64.b64decode(raw)
    except Exception:
        return
    if len(data) < 4 or len(data) % 4:
        data = data[: len(data) - (len(data) % 4)]
    if not data:
        return
    floats = array.array("f")
    floats.frombytes(data)
    if sys.byteorder != "little":
        floats.byteswap()
    if not floats:
        return

    rms = math.sqrt(sum(float(x) * float(x) for x in floats) / len(floats))
    dur = len(floats) / SAMPLE_RATE
    vad = session["vad"]
    voiced = rms >= VAD_THRESHOLD

    if voiced:
        if not vad["speaking"]:
            vad["speaking"] = True
            vad["speech"] = list(vad["pre"])
            vad["pre"] = []
            vad["speech_s"] = sum(len(c) for c in vad["speech"]) / SAMPLE_RATE
            vad["voiced"] = dur
            vad["silence"] = 0.0
        vad["speech"].append(floats)
        vad["speech_s"] += dur
        vad["voiced"] += dur
        vad["silence"] = 0.0
        if vad["speech_s"] >= MAX_SPEECH_S:
            _finish_utterance(session)
        return

    if vad["speaking"]:
        vad["speech"].append(floats)
        vad["speech_s"] += dur
        vad["silence"] += dur
        if vad["silence"] >= END_SILENCE_S:
            if vad["voiced"] >= MIN_VOICED_S:
                _finish_utterance(session)
            else:
                _reset_vad(vad)
        return

    vad["pre"].append(floats)
    if len(vad["pre"]) > PRE_ROLL_CHUNKS:
        vad["pre"] = vad["pre"][-PRE_ROLL_CHUNKS:]


def _reset_vad(vad: dict[str, Any]) -> None:
    vad["pre"] = []
    vad["speech"] = []
    vad["speaking"] = False
    vad["silence"] = 0.0
    vad["voiced"] = 0.0
    vad["speech_s"] = 0.0


def _finish_utterance(session: dict[str, Any]) -> None:
    if session.get("busy") or session.get("ended"):
        return
    vad = session["vad"]
    chunks = vad["speech"]
    _reset_vad(vad)
    if not chunks:
        return
    wav = _float_chunks_to_wav(chunks)
    session["busy"] = True
    threading.Thread(
        target=_utterance_worker,
        args=(session["call_id"], wav),
        name="ultron-local-call-turn",
        daemon=True,
    ).start()


def _speak(session: dict[str, Any], text: str, *, then_end: bool = False) -> bool:
    clean = call_assistant._clean_for_speech(text)
    if not clean:
        if then_end:
            _end_session(session, "completed")
        return False
    try:
        wav = _synthesize(clean)
    except Exception:
        logger.exception("Local call TTS failed")
        wav = b""
    if not wav:
        logger.warning("Local call has no TTS audio for reply")
        if then_end:
            _end_session(session, "completed")
        return False
    ms = _wav_duration_ms(wav)
    return _send_session(
        session,
        {
            "type": "call.say",
            "call_id": session["call_id"],
            "wav_b64": base64.b64encode(wav).decode("ascii"),
            "speak_ms": ms,
            "then_end": bool(then_end),
        },
    )


def _record_voicemail(session: dict[str, Any], text: str) -> None:
    session["voicemail_text"] = text
    session["recorded"] = True
    call_assistant.add_message(
        session["call_id"],
        session["caller"],
        transcription=text,
        history=[dict(m) for m in session["history"]],
        direction=session["direction"],
        local=True,
        adapter=session["adapter"],
        kind="voicemail",
    )
    label = session.get("label") or session.get("caller") or "an unknown caller"
    call_assistant._push_call_event(f"New voicemail from {label}. Check your calls.")
    call_assistant._notify(f"\U0001f4dd Voicemail from {label}: {text}")


def _finish_outbound(session: dict[str, Any], speech: str, answer: str) -> None:
    if session.get("outbound_done"):
        return
    session["outbound_done"] = True
    info = session.get("outbound") or {}
    call_id = session["call_id"]
    label = str(info.get("label") or session.get("label") or session.get("caller") or "")
    call_assistant.add_message(
        call_id,
        label,
        transcription=speech,
        history=[dict(m) for m in session["history"]],
        direction="outbound",
        answer=answer,
        message=str(info.get("message") or ""),
        local=True,
        adapter=session["adapter"],
    )
    result = {"speech": speech, "answer": answer}
    with _LOCK:
        _DIALING.pop(str(info.get("request_id") or ""), None)
    waiting = bool(info.get("waiting", True))
    info["waiting"] = False
    info["result"] = result
    info["event"].set()
    if not waiting:
        said = f' They said: "{speech}".' if speech else ""
        line = f"Call to {label}: answer was {answer}.{said}"
        call_assistant._push_call_event(line)
        call_assistant._notify(f"\U0001f4de {line}")


def _finish_session(session: dict[str, Any], reason: str, detail: str = "") -> None:
    if session.get("ended"):
        return
    session["ended"] = True
    session["state"] = reason
    _reset_vad(session["vad"])

    if session["direction"] == "outbound" and not session.get("outbound_done"):
        info = session.get("outbound") or {}
        session["outbound_done"] = True
        label = str(info.get("label") or session.get("label") or session.get("caller") or "")
        call_assistant.add_message(
            session["call_id"],
            label,
            transcription="",
            direction="outbound",
            answer="unanswered",
            message=str(info.get("message") or ""),
            local=True,
            adapter=session["adapter"],
        )
        result = {"speech": "", "answer": "unanswered", "status": reason or "ended"}
        with _LOCK:
            _DIALING.pop(str(info.get("request_id") or ""), None)
        waiting = bool(info.get("waiting", True))
        info["waiting"] = False
        info["result"] = result
        info["event"].set()
        if not waiting:
            line = f"Call to {label} was not answered ({reason or 'ended'})."
            call_assistant._push_call_event(line)
            call_assistant._notify(f"\U0001f4de {line}")

    elif session["direction"] == "inbound" and not session.get("recorded"):
        history = [dict(m) for m in session["history"]]
        if history:
            user_lines = [str(m.get("content") or "") for m in history if m.get("role") == "user"]
            session["recorded"] = True
            call_assistant.add_message(
                session["call_id"],
                session["caller"],
                transcription=user_lines[-1] if user_lines else "",
                history=history,
                direction="inbound",
                heard=True,
                local=True,
                adapter=session["adapter"],
                kind="call",
            )
    label = session.get("label") or session.get("caller") or "unknown caller"
    if reason == "ended":
        call_assistant._push_call_event(f"Call with {label} ended.")
    elif reason in ("rejected", "error"):
        suffix = f": {detail}" if detail else ""
        call_assistant._push_call_event(f"Call with {label} failed{suffix}.")


def _utterance_worker(call_id: str, wav: bytes) -> None:
    session = _session(call_id)
    if session is None:
        return
    try:
        try:
            text = _transcribe(wav)
        except Exception:
            logger.exception("Local call transcription failed")
            text = ""
        if session.get("ended"):
            return
        if not text:
            return
        settings = call_assistant.load_settings()

        if session["direction"] == "outbound":
            session["history"].append({"role": "user", "content": text})
            answer = call_assistant.classify_answer(text)
            _finish_outbound(session, text, answer)
            _speak(session, "Thank you. Goodbye.", then_end=True)
            return

        if not settings.get("enabled", True):
            _speak(session, "Sorry, the call assistant is now off. Goodbye.", then_end=True)
            return

        if session.get("taking_message"):
            session["history"].append({"role": "user", "content": text})
            _record_voicemail(session, text)
            _speak(session, "Thank you. Goodbye.", then_end=True)
            return

        session["history"].append({"role": "user", "content": text})
        session["turns"] += 1

        if call_assistant._BYE_RE.match(text):
            _speak(session, "Thank you for calling. Goodbye.", then_end=True)
            return
        if call_assistant._VOICEMAIL_RE.search(text) and settings.get("take_messages", True):
            session["taking_message"] = True
            _speak(session, settings["voicemail_prompt"])
            return
        if session["turns"] > int(settings.get("max_turns", 6)):
            if settings.get("take_messages", True):
                session["taking_message"] = True
                _speak(session, "I should let you leave a message now. " + settings["voicemail_prompt"])
            else:
                _speak(session, "I have to go now. Goodbye.", then_end=True)
            return

        history = [dict(m) for m in session["history"]]
        reply = call_assistant._bounded_reply(history, settings, _answer_timeout())
        if not reply:
            if settings.get("take_messages", True):
                session["taking_message"] = True
                _speak(session, "Sorry, I cannot answer that right now. " + settings["voicemail_prompt"])
            else:
                _speak(session, "Sorry, I cannot answer that right now. Goodbye.", then_end=True)
            return
        session["history"].append({"role": "assistant", "content": reply})
        _speak(session, reply)
    except Exception:
        logger.exception("Local call turn failed")
    finally:
        session = _session(call_id)
        if session is not None:
            session["busy"] = False


def _end_session(session: dict[str, Any], reason: str = "completed") -> None:
    if session.get("ended"):
        return
    _send_session(session, {"type": "call.end", "call_id": session["call_id"], "reason": reason})
    _finish_session(session, "ended", reason)


# -- public event entry point -----------------------------------------------------


def handle_bridge_event(
    event: dict[str, Any],
    send: Callable[[dict[str, Any]], None] | None = None,
) -> None:
    """Handle one call event from a local adapter (JSON dict)."""
    if not isinstance(event, dict):
        return
    adapter = str(event.get("adapter") or "whatsapp")
    if send is not None:
        register_adapter(adapter, send)
    event_type = str(event.get("type") or "")
    if event_type == "call":
        action = str(event.get("action") or "")
        if action == "incoming":
            _on_incoming(event, adapter)
        elif action == "dialed":
            _on_dialed(event)
        else:
            _on_call_state(event, action)
    elif event_type == "call.audio":
        _on_audio(event)


# -- outbound local calls ---------------------------------------------------------


def _dial_waiter(label: str, number: str, message: str, question: str) -> tuple[dict[str, Any] | None, str]:
    adapter = "whatsapp"
    with _LOCK:
        sender = _ADAPTERS.get(adapter)
    if sender is None:
        return None, "The local WhatsApp bridge is not connected."
    request_id = uuid.uuid4().hex[:12]
    waiter: dict[str, Any] = {
        "request_id": request_id,
        "adapter": adapter,
        "label": label,
        "number": number,
        "message": message,
        "question": question,
        "event": threading.Event(),
        "result": None,
        "error": "",
        "waiting": True,
        "call_id": "",
    }
    with _LOCK:
        _DIALING[request_id] = waiter
    cmd = {
        "type": "call.dial",
        "request_id": request_id,
        "adapter": adapter,
        "phone": number,
        "label": label,
        "duration_ms": 300000,
    }
    try:
        sender(cmd)
    except Exception as exc:
        with _LOCK:
            _DIALING.pop(request_id, None)
        return None, f"Could not start the call: {exc}"
    return waiter, ""


def place_local_call(
    label: str,
    number: str,
    message: str,
    question: str = "Please answer yes or no.",
    wait_seconds: Any = None,
) -> dict[str, Any]:
    """Place a local outbound call through the connected WhatsApp bridge."""
    waiter, error = _dial_waiter(label, number, message, question)
    if waiter is None:
        return {"ok": False, "error": error}
    wait = call_assistant._outbound_wait(wait_seconds)
    waiter["event"].wait(wait)
    if waiter.get("error"):
        return {"ok": False, "error": str(waiter["error"])}
    result = waiter.get("result")
    if result is None:
        with _LOCK:
            waiter["waiting"] = False
            _DIALING.pop(waiter["request_id"], None)
        return {"ok": True, "pending": True, "label": label, "to": number}
    return {"ok": True, "pending": False, "label": label, "to": number, **result}


def place_whatsapp_call(
    label: str,
    number: str,
    message: str,
    question: str = "Please answer yes or no.",
    wait_seconds: Any = None,
) -> dict[str, Any]:
    return place_local_call(label, number, message, question, wait_seconds)


__all__ = [
    "available_adapters",
    "can_place_call",
    "handle_bridge_event",
    "place_local_call",
    "place_whatsapp_call",
    "register_adapter",
    "status",
    "unregister_adapter",
]

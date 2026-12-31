"""Tests for local call answering without Twilio."""

from __future__ import annotations

import array
import base64
import io
import math
import threading
import time
import wave

import pytest

from ultron.channels.whatsapp_baileys import WhatsAppBaileysChannel
from ultron.server import call_assistant, local_calls

_REAL_SYNTHESIZE = local_calls._synthesize


def _wav_bytes(seconds: float = 0.2, rate: int = 16000) -> bytes:
    samples = array.array("h", [0] * int(rate * seconds))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as writer:
        writer.setnchannels(1)
        writer.setsampwidth(2)
        writer.setframerate(rate)
        writer.writeframes(samples.tobytes())
    return buf.getvalue()


def _pcm_b64(seconds: float, amplitude: float = 0.5, freq: float = 440.0) -> str:
    count = int(16000 * seconds)
    values = array.array(
        "f",
        (amplitude * math.sin(2 * math.pi * freq * i / 16000) for i in range(count)),
    )
    return base64.b64encode(values.tobytes()).decode("ascii")


@pytest.fixture
def local(tmp_path, monkeypatch):
    monkeypatch.setattr(call_assistant, "SETTINGS", tmp_path / "calls.json")
    monkeypatch.setattr(call_assistant, "MESSAGES", tmp_path / "messages.json")
    monkeypatch.setattr(call_assistant, "_SESSIONS", {})
    monkeypatch.setattr(local_calls, "_SESSIONS", {})
    monkeypatch.setattr(local_calls, "_DIALING", {})
    monkeypatch.setattr(local_calls, "_ADAPTERS", {})
    monkeypatch.setattr(local_calls, "_STT_BACKEND", None)
    monkeypatch.setattr(local_calls, "_STT_PROBED", False)
    monkeypatch.setattr(local_calls, "_TTS_BACKEND", None)
    monkeypatch.setattr(local_calls, "_TTS_PROBED", False)
    monkeypatch.setattr(call_assistant, "_push_call_event", lambda *_a, **_k: None)
    monkeypatch.setattr(call_assistant, "_notify", lambda *_a, **_k: None)
    monkeypatch.setattr(local_calls, "_transcribe", lambda _wav: "Hello Ultron")
    monkeypatch.setattr(local_calls, "_synthesize", lambda _text: _wav_bytes())
    return local_calls


def _wait_for(predicate, timeout: float = 2.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


def test_incoming_call_is_accepted_and_greeted(local):
    sent = []
    local.register_adapter("whatsapp", sent.append)
    local.handle_bridge_event(
        {
            "type": "call",
            "action": "incoming",
            "adapter": "whatsapp",
            "call_id": "C1",
            "caller_pn": "+919876543210",
            "is_video": False,
        }
    )
    assert {"type": "call.accept", "call_id": "C1"} in sent
    session = local._SESSIONS["C1"]
    assert session["direction"] == "inbound"

    local.handle_bridge_event(
        {"type": "call", "action": "connected", "call_id": "C1", "adapter": "whatsapp"}
    )
    assert _wait_for(lambda: any(c.get("type") == "call.say" for c in sent))
    say = next(c for c in sent if c.get("type") == "call.say")
    assert say["wav_b64"]
    assert say["call_id"] == "C1"


def test_caller_speech_gets_brain_reply_and_audio(local, monkeypatch):
    sent = []
    local.register_adapter("whatsapp", sent.append)
    monkeypatch.setattr(
        call_assistant, "_brain_reply", lambda history, settings: "It is two o'clock."
    )
    local.handle_bridge_event(
        {
            "type": "call",
            "action": "incoming",
            "adapter": "whatsapp",
            "call_id": "C2",
            "caller_pn": "+919876543210",
        }
    )
    session = local._SESSIONS["C2"]
    session["greeted"] = True
    # Quiet lead-in, voiced speech, then trailing silence.
    local.handle_bridge_event({"type": "call.audio", "call_id": "C2", "pcm": _pcm_b64(0.05, 0.0)})
    local.handle_bridge_event({"type": "call.audio", "call_id": "C2", "pcm": _pcm_b64(0.7, 0.5)})
    local.handle_bridge_event({"type": "call.audio", "call_id": "C2", "pcm": _pcm_b64(0.8, 0.0)})

    assert _wait_for(lambda: any(c.get("type") == "call.say" for c in sent))
    assert session["history"][-1] == {
        "role": "assistant",
        "content": "It is two o'clock.",
    }


def test_voicemail_intent_records_message(local):
    sent = []
    local.register_adapter("whatsapp", sent.append)
    local.handle_bridge_event(
        {
            "type": "call",
            "action": "incoming",
            "adapter": "whatsapp",
            "call_id": "C3",
            "caller_pn": "+919876543210",
        }
    )
    session = local._SESSIONS["C3"]
    session["greeted"] = True
    local._transcribe = lambda _wav: "Please take a message"  # type: ignore[assignment]
    local.handle_bridge_event({"type": "call.audio", "call_id": "C3", "pcm": _pcm_b64(0.7, 0.5)})
    local.handle_bridge_event({"type": "call.audio", "call_id": "C3", "pcm": _pcm_b64(0.8, 0.0)})
    assert _wait_for(lambda: session["taking_message"])
    assert _wait_for(lambda: any(c.get("type") == "call.say" for c in sent))

    local._transcribe = lambda _wav: "Call me back tomorrow"  # type: ignore[assignment]
    local.handle_bridge_event({"type": "call.audio", "call_id": "C3", "pcm": _pcm_b64(0.7, 0.5)})
    local.handle_bridge_event({"type": "call.audio", "call_id": "C3", "pcm": _pcm_b64(0.8, 0.0)})
    assert _wait_for(lambda: session["recorded"])
    messages = call_assistant.recent_messages(5)
    assert messages[0]["caller"] == "+919876543210"
    assert messages[0]["transcription"] == "Call me back tomorrow"
    assert messages[0]["heard"] is False


def test_blocked_caller_is_rejected(local):
    sent = []
    local.register_adapter("whatsapp", sent.append)
    call_assistant.save_settings({"blocked": ["+15550001111"]})
    local.handle_bridge_event(
        {
            "type": "call",
            "action": "incoming",
            "adapter": "whatsapp",
            "call_id": "C4",
            "caller_pn": "+15550001111",
        }
    )
    assert sent and sent[0]["type"] == "call.reject"
    assert "C4" not in local._SESSIONS


def test_local_calls_setting_off_leaves_call_alone(local):
    sent = []
    local.register_adapter("whatsapp", sent.append)
    call_assistant.save_settings({"local_calls": False})
    local.handle_bridge_event(
        {
            "type": "call",
            "action": "incoming",
            "adapter": "whatsapp",
            "call_id": "C5",
            "caller_pn": "+15550001111",
        }
    )
    assert sent == []
    assert "C5" not in local._SESSIONS


def test_outbound_call_asks_question_and_reports_yes(local, monkeypatch):
    sent = []
    result_box = {}

    def sender(cmd):
        sent.append(cmd)
        if cmd.get("type") == "call.dial":
            local.handle_bridge_event(
                {
                    "type": "call",
                    "action": "dialed",
                    "adapter": "whatsapp",
                    "request_id": cmd["request_id"],
                    "call_id": "OUT1",
                }
            )
            local.handle_bridge_event(
                {
                    "type": "call",
                    "action": "connected",
                    "adapter": "whatsapp",
                    "call_id": "OUT1",
                }
            )

    local.register_adapter("whatsapp", sender)
    monkeypatch.setattr(local_calls, "_synthesize", lambda _text: _wav_bytes())
    monkeypatch.setattr(local_calls, "_transcribe", lambda _wav: "Yes, that is fine")
    worker = threading.Thread(
        target=lambda: result_box.update(
            local.place_whatsapp_call("Mummy", "+919876543210", "I am skipping dinner.", "Is that okay?", wait_seconds=3)
        )
    )
    worker.start()
    assert _wait_for(lambda: "OUT1" in local._SESSIONS)
    session = local._SESSIONS["OUT1"]
    assert _wait_for(lambda: session["greeted"])
    local._utterance_worker("OUT1", _wav_bytes())
    worker.join(3)
    assert result_box.get("ok") is True
    assert result_box.get("answer") == "yes"
    assert result_box.get("speech") == "Yes, that is fine"
    assert any(c.get("type") == "call.say" and c.get("then_end") for c in sent)
    assert any(m.get("direction") == "outbound" and m.get("answer") == "yes" for m in call_assistant.recent_messages(5))


def test_call_contact_prefers_local_bridge_without_twilio(local, monkeypatch):
    from ultron.server import call_assistant as calls

    calls.save_settings({"contacts": {"Mummy": "+919876543210"}})
    for key in ("TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN", "TWILIO_PHONE_NUMBER"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(
        calls,
        "place_call",
        lambda *a, **k: {"ok": False, "error": "Twilio is not configured."},
    )
    local.register_adapter("whatsapp", lambda _cmd: None)
    seen = {}
    monkeypatch.setattr(
        local_calls,
        "place_local_call",
        lambda label, number, message, question: seen.update(
            label=label, number=number, message=message, question=question
        )
        or {
            "ok": True,
            "pending": False,
            "label": label,
            "to": number,
            "answer": "yes",
            "speech": "Yes",
        },
    )
    out = calls.call_contact_tool({"contact": "mummy", "message": "hi"})
    assert "YES" in out
    assert seen["number"] == "+919876543210"
    assert seen["label"] == "Mummy"


def test_whatsapp_channel_forwards_call_events(local, monkeypatch):
    channel = WhatsAppBaileysChannel()
    captured = []
    monkeypatch.setattr(local, "handle_bridge_event", lambda event, send=None: captured.append(event))
    channel._handle_bridge_event(
        {
            "type": "call",
            "action": "incoming",
            "call_id": "C6",
            "caller_pn": "+15550001111",
        }
    )
    assert captured and captured[0]["action"] == "incoming"


def test_local_calls_setting_round_trip(local):
    saved = call_assistant.save_settings({"local_calls": False})
    assert saved["local_calls"] is False
    assert call_assistant.load_settings()["local_calls"] is False
    local_status = call_assistant.status()["local"]
    assert local_status["enabled"] is False
    assert "normal phone" in local_status["normal_phone_note"].lower()


def test_local_call_can_use_ollama_model(local, monkeypatch):
    from ultron.server import ultron_brain

    saved = call_assistant.save_settings({"model": "qwen3.5:2b"})
    seen = {}

    def fake_chat(messages, tools, model=None, max_tokens=700):
        seen.update(messages=messages, tools=tools, model=model, max_tokens=max_tokens)
        return {"content": "Local hello."}

    monkeypatch.setattr(ultron_brain, "_chat", fake_chat)
    out = call_assistant._bounded_reply(
        [{"role": "user", "content": "hi"}],
        saved,
        local_calls._answer_timeout(),
    )
    assert out == "Local hello."
    assert seen["model"] == "qwen3.5:2b"
    assert seen["tools"] is False


def test_local_call_timeout_allows_slow_ollama(local, monkeypatch):
    monkeypatch.delenv("ULTRON_LOCAL_CALL_ANSWER_TIMEOUT", raising=False)
    assert local_calls._answer_timeout() >= 20.0
    monkeypatch.setenv("ULTRON_LOCAL_CALL_ANSWER_TIMEOUT", "3")
    assert local_calls._answer_timeout() == 3.0
    monkeypatch.setenv("ULTRON_LOCAL_CALL_ANSWER_TIMEOUT", "999")
    assert local_calls._answer_timeout() == 120.0


def test_system_tts_fallback_when_no_backend(local, monkeypatch):
    monkeypatch.setattr(local_calls, "_synthesize", _REAL_SYNTHESIZE)
    monkeypatch.setattr(local_calls, "_get_tts", lambda: None)
    monkeypatch.setattr(local_calls, "_system_tts", lambda text: _wav_bytes() + text.encode())
    out = local_calls._synthesize("Hello")
    assert out.startswith(_wav_bytes())
    assert out.endswith(b"Hello")


# -- WhatsApp bridge call protocol ---------------------------------------------


def test_whatsapp_bridge_call_say_command(local):
    sent = []
    local.register_adapter("whatsapp", sent.append)
    local.handle_bridge_event(
        {
            "type": "call",
            "action": "incoming",
            "adapter": "whatsapp",
            "call_id": "P1",
            "caller_pn": "+919876543210",
        }
    )
    session = local._SESSIONS["P1"]
    assert sent[0] == {"type": "call.accept", "call_id": "P1"}
    assert local._speak(session, "Hello there", then_end=True) is True
    say = sent[-1]
    assert set(say) == {
        "type",
        "call_id",
        "wav_b64",
        "speak_ms",
        "then_end",
    }
    assert say["call_id"] == "P1"
    assert say["then_end"] is True
    assert say["speak_ms"] >= 250
    assert base64.b64decode(say["wav_b64"]).startswith(b"RIFF")


def test_whatsapp_bridge_call_state_actions_greet_once(local):
    sent = []
    local.register_adapter("whatsapp", sent.append)
    local.handle_bridge_event(
        {
            "type": "call",
            "action": "incoming",
            "adapter": "whatsapp",
            "call_id": "P2",
            "caller_pn": "+919876543210",
        }
    )
    for action in ("accepted", "connected", "audio_ready", "streaming"):
        local.handle_bridge_event(
            {
                "type": "call",
                "action": action,
                "adapter": "whatsapp",
                "call_id": "P2",
            }
        )
    assert _wait_for(lambda: any(c.get("type") == "call.say" for c in sent))
    assert sum(1 for c in sent if c.get("type") == "call.say") == 1


def test_whatsapp_bridge_call_rejected_and_error_close_session(local):
    for action, call_id, expected in (
        ("rejected", "P3", "rejected"),
        ("ended", "P4", "ended"),
        ("error", "P5", "error"),
    ):
        local.register_adapter("whatsapp", lambda _cmd: None)
        local.handle_bridge_event(
            {
                "type": "call",
                "action": "incoming",
                "adapter": "whatsapp",
                "call_id": call_id,
                "caller_pn": "+919876543210",
            }
        )
        local.handle_bridge_event(
            {
                "type": "call",
                "action": action,
                "adapter": "whatsapp",
                "call_id": call_id,
                "reason": "rejected" if action == "rejected" else "",
                "message": "call error" if action == "error" else "",
            }
        )
        assert local._SESSIONS[call_id]["ended"] is True
        assert local._SESSIONS[call_id]["state"] == expected


def test_whatsapp_bridge_call_end_command_when_no_tts(local, monkeypatch):
    sent = []
    local.register_adapter("whatsapp", sent.append)
    local.handle_bridge_event(
        {
            "type": "call",
            "action": "incoming",
            "adapter": "whatsapp",
            "call_id": "P6",
            "caller_pn": "+919876543210",
        }
    )
    session = local._SESSIONS["P6"]
    session["greeted"] = True
    monkeypatch.setattr(local_calls, "_synthesize", lambda _text: b"")
    local.handle_bridge_event(
        {"type": "call.audio", "call_id": "P6", "pcm": "not-base64!!"}
    )
    local._speak(session, "Goodbye", then_end=True)
    assert sent[-1] == {
        "type": "call.end",
        "call_id": "P6",
        "reason": "completed",
    }
    assert session["ended"] is True


def test_whatsapp_bridge_call_audio_ignores_bad_payload(local):
    local.handle_bridge_event(
        {
            "type": "call",
            "action": "incoming",
            "adapter": "whatsapp",
            "call_id": "P7",
            "caller_pn": "+919876543210",
        }
    )
    session = local._SESSIONS["P7"]
    for event in (
        {"type": "call.audio", "call_id": "P7"},
        {"type": "call.audio", "call_id": "P7", "pcm": "not-base64!!"},
        {"type": "call.audio", "call_id": "P7", "pcm": base64.b64encode(b"abc").decode()},
        {"type": "call.audio", "call_id": "missing", "pcm": _pcm_b64(0.1)},
    ):
        local.handle_bridge_event(event)
    assert session["busy"] is False
    assert session["history"] == []


def test_whatsapp_bridge_call_dial_protocol_and_request_id_error(local):
    sent = []

    def sender(cmd):
        sent.append(cmd)
        if cmd.get("type") == "call.dial":
            local.handle_bridge_event(
                {
                    "type": "call",
                    "action": "error",
                    "adapter": "whatsapp",
                    "request_id": cmd["request_id"],
                    "message": "Dial failed: not on WhatsApp",
                }
            )

    local.register_adapter("whatsapp", sender)
    out = local.place_whatsapp_call(
        "Mummy", "+919876543210", "I am late.", "Is that okay?", wait_seconds=1
    )
    assert out == {"ok": False, "error": "Dial failed: not on WhatsApp"}
    assert len(sent) == 1
    dial = sent[0]
    assert set(dial) == {
        "type",
        "request_id",
        "adapter",
        "phone",
        "label",
        "duration_ms",
    }
    assert dial["type"] == "call.dial"
    assert dial["adapter"] == "whatsapp"
    assert dial["phone"] == "+919876543210"
    assert dial["label"] == "Mummy"
    assert dial["duration_ms"] == 300000
    assert local._DIALING == {}


def test_phone_adapter_path_is_removed(local):
    local.register_adapter("phone", lambda _cmd: None)
    assert local.can_place_call() is False
    local_status = local.status()
    assert "phone_available" not in local_status
    assert local_status["whatsapp_available"] is False
    assert local_status["normal_phone_note"] == (
        "Not set up. Normal phone calls need Twilio."
    )
    out = local.place_local_call(
        "Mummy", "+919876543210", "Hello", wait_seconds=0
    )
    assert out == {
        "ok": False,
        "error": "The local WhatsApp bridge is not connected.",
    }

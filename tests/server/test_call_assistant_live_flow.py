"""Signed webhook flow test: mirrors scripts/test_call_assistant.py simulate."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("twilio")

from fastapi import FastAPI
from fastapi.testclient import TestClient

from ultron.server import call_assistant
from ultron.server.webhook_routes import create_webhook_router


def _script():
    root = Path(__file__).resolve().parents[2]
    spec = importlib.util.spec_from_file_location(
        "test_call_assistant_script", root / "scripts" / "test_call_assistant.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def signed_client(tmp_path, monkeypatch):
    monkeypatch.setattr(call_assistant, "SETTINGS", tmp_path / "calls.json")
    monkeypatch.setattr(call_assistant, "MESSAGES", tmp_path / "messages.json")
    monkeypatch.setattr(call_assistant, "_SESSIONS", {})
    monkeypatch.setattr(call_assistant, "_OUTBOUND", {})
    app = FastAPI()
    app.include_router(
        create_webhook_router(bridge=object(), twilio_auth_token="test_token")
    )
    return TestClient(app), _script()


def test_signed_incoming_voicemail_flow(signed_client):
    client, script = signed_client
    base = "http://testserver"
    token = "test_token"
    sid = "CATEST1"
    caller = "+15550001111"
    incoming = script.signed_post(
        client,
        base,
        "/webhooks/twilio/voice",
        {"CallSid": sid, "From": caller, "To": "+15550002222"},
        token,
    )
    assert incoming.status_code == 200 and "<Gather" in incoming.text
    turn = script.signed_post(
        client,
        base,
        "/webhooks/twilio/voice/gather",
        {"CallSid": sid, "From": caller, "SpeechResult": "Please take a message"},
        token,
    )
    assert turn.status_code == 200 and "<Record" in turn.text
    rec = script.signed_post(
        client,
        base,
        "/webhooks/twilio/voice/recording",
        {
            "CallSid": sid,
            "From": caller,
            "RecordingUrl": "https://api.twilio.com/2010-04-01/Accounts/A/Recordings/RE1",
        },
        token,
    )
    assert rec.status_code == 200 and "Goodbye" in rec.text
    tr = script.signed_post(
        client,
        base,
        "/webhooks/twilio/voice/transcript",
        {
            "CallSid": sid,
            "From": caller,
            "TranscriptionText": "This is a test voicemail.",
        },
        token,
    )
    assert tr.status_code == 200 and tr.text == "OK"
    messages = call_assistant.recent_messages(5)
    assert len(messages) == 1
    assert messages[0]["transcription"] == "This is a test voicemail."
    assert messages[0]["recording_url"].endswith("/Recordings/RE1")

    # A wrong token must be refused.
    bad = script.signed_post(
        client,
        base,
        "/webhooks/twilio/voice",
        {"CallSid": sid, "From": caller},
        "wrong_token",
    )
    assert bad.status_code == 403


def test_signed_outbound_answer_and_status(signed_client, monkeypatch):
    import threading
    import time

    client, script = signed_client
    monkeypatch.setattr(call_assistant, "_record_outbound", lambda *a, **k: None)
    base = "http://testserver"
    token = "test_token"
    call_assistant._OUTBOUND["cid9"] = {
        "cid": "cid9",
        "call_sid": "CAO9",
        "to": "+919876543210",
        "label": "Mummy",
        "message": "Skipping dinner.",
        "question": "Is that okay?",
        "started": time.time(),
        "result": None,
        "done": threading.Event(),
        "waiting": False,
    }
    ans = script.signed_post(
        client,
        base,
        "/webhooks/twilio/voice/outbound_gather?cid=cid9",
        {"SpeechResult": "Yes, that is fine", "CallSid": "CAO9"},
        token,
    )
    assert ans.status_code == 200
    assert call_assistant._OUTBOUND["cid9"]["result"]["answer"] == "yes"
    assert call_assistant._OUTBOUND["cid9"]["done"].is_set()

    call_assistant._OUTBOUND["cid10"] = {
        "cid": "cid10",
        "call_sid": "CAO10",
        "to": "+919876543210",
        "label": "Mummy",
        "message": "Skipping dinner.",
        "question": "Is that okay?",
        "started": time.time(),
        "result": None,
        "done": threading.Event(),
        "waiting": False,
    }
    st = script.signed_post(
        client,
        base,
        "/webhooks/twilio/voice/outbound_status?cid=cid10",
        {"CallStatus": "no-answer", "CallSid": "CAO10"},
        token,
    )
    assert st.status_code == 200
    assert call_assistant._OUTBOUND["cid10"]["result"]["answer"] == "unanswered"

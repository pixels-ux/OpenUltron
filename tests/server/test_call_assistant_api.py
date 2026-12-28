"""API route tests for the call assistant settings and voicemail list."""

from __future__ import annotations

import pytest

pytest.importorskip("fastapi")

from fastapi import FastAPI
from fastapi.testclient import TestClient

from ultron.server import call_assistant, ultron_brain


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setattr(call_assistant, "SETTINGS", tmp_path / "calls.json")
    monkeypatch.setattr(call_assistant, "MESSAGES", tmp_path / "messages.json")
    monkeypatch.setattr(call_assistant, "_SESSIONS", {})
    monkeypatch.setattr(call_assistant, "_OUTBOUND", {})
    app = FastAPI()
    app.include_router(ultron_brain.ultron_router)
    return TestClient(app, base_url="http://127.0.0.1")


def test_call_models_route_lists_local_models(api, monkeypatch):
    class _Tags:
        def raise_for_status(self):
            return None

        def json(self):
            return {"models": [{"name": "qwen3.5:2b"}, {"name": "llama3.2:3b"}]}

    monkeypatch.setattr(ultron_brain.httpx, "get", lambda *a, **k: _Tags())
    body = api.get("/v1/ultron/calls/models").json()
    assert body["models"] == ["qwen3.5:2b", "llama3.2:3b"]


def test_calls_state_and_settings_routes(api):
    state = api.get("/v1/ultron/calls").json()
    assert state["setup"]["voice_webhook"] == (
        "http://127.0.0.1/webhooks/twilio/voice"
    )
    assert state["unheard"] == 0
    assert any(v["id"] == "Polly.Aditi" for v in state["setup"]["voices"])

    saved = api.post(
        "/v1/ultron/calls/settings",
        json={
            "voice": "Polly.Raveena",
            "blocked": ["+1 (555) 000-1111"],
            "notify_phone": "+91 98765 43210",
            "owner_name": "Shaurya",
            "greeting": "Hello from Ultron.",
            "voicemail_prompt": "Leave a message.",
            "take_messages": False,
            "quiet_start": "22:00",
            "quiet_end": "07:00",
        },
    )
    assert saved.status_code == 200
    body = saved.json()
    assert body["voice"] == "Polly.Raveena"
    assert body["blocked"] == ["+15550001111"]
    assert body["notify_phone"] == "+919876543210"
    assert body["owner_name"] == "Shaurya"
    assert body["greeting"] == "Hello from Ultron."
    assert body["voicemail_prompt"] == "Leave a message."
    assert body["take_messages"] is False
    assert body["quiet_start"] == "22:00" and body["quiet_end"] == "07:00"

    bad = api.post("/v1/ultron/calls/settings", json={"voice": "Polly.Nope"})
    assert bad.status_code == 400


def test_calls_heard_and_test_routes(api, monkeypatch):
    call_assistant.add_message("CA1", "+15550001111", transcription="Hi")
    state = api.get("/v1/ultron/calls").json()
    assert state["unheard"] == 1
    heard = api.post("/v1/ultron/calls/heard", json={})
    assert heard.status_code == 200
    assert heard.json() == {"changed": 1, "unheard": 0}

    seen = {}

    def fake_place(number, label, message, question, wait_seconds=None, **kw):
        seen.update(number=number, label=label, message=message, question=question)
        return {
            "ok": True,
            "pending": False,
            "label": label,
            "to": number,
            "answer": "yes",
            "speech": "Yes, okay",
        }

    call_assistant.save_settings({"contacts": {"Mummy": "+919876543210"}})
    monkeypatch.setattr(call_assistant, "place_call", fake_place)
    resp = api.post(
        "/v1/ultron/calls/test",
        json={
            "contact": "mummy",
            "message": "I am skipping dinner.",
            "question": "Is that okay?",
        },
    )
    assert resp.status_code == 200
    assert "YES" in resp.json()["result"]
    assert seen["number"] == "+919876543210"


def test_recording_route_returns_404_without_recording(api):
    resp = api.get("/v1/ultron/calls/recording", params={"call_sid": "MISSING"})
    assert resp.status_code == 404

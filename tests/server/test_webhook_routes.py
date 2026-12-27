"""Tests for webhook routes."""

from __future__ import annotations

import hashlib
import hmac
import json
from unittest.mock import MagicMock, patch

import pytest

pytest.importorskip("fastapi", reason="openjarvis[server] not installed")

from fastapi import FastAPI
from fastapi.testclient import TestClient

from ultron.server.webhook_routes import create_webhook_router


@pytest.fixture
def mock_bridge():
    bridge = MagicMock()
    bridge.handle_incoming.return_value = "Got it!"
    return bridge


class TestTwilioWebhook:
    @pytest.fixture
    def twilio_app(self, mock_bridge):
        app = FastAPI()
        router = create_webhook_router(
            bridge=mock_bridge,
            twilio_auth_token="test_token",
        )
        app.include_router(router)
        return app

    @pytest.fixture
    def twilio_client(self, twilio_app):
        return TestClient(twilio_app)

    def test_valid_twilio_webhook(self, twilio_client, mock_bridge):
        with patch(
            "ultron.server.webhook_routes._validate_twilio_signature",
            return_value=True,
        ):
            resp = twilio_client.post(
                "/webhooks/twilio",
                data={
                    "From": "+15551234567",
                    "Body": "hello ultron",
                    "MessageSid": "SM123",
                },
            )
        assert resp.status_code == 200
        assert "<Response>" in resp.text  # TwiML

    def test_invalid_signature_rejected(self, twilio_client):
        with patch(
            "ultron.server.webhook_routes._validate_twilio_signature",
            return_value=False,
        ):
            resp = twilio_client.post(
                "/webhooks/twilio",
                data={
                    "From": "+15551234567",
                    "Body": "hello",
                    "MessageSid": "SM123",
                },
            )
        assert resp.status_code == 403


class TestTwilioVoiceWebhook:
    @pytest.fixture
    def voice_client(self, tmp_path, monkeypatch):
        from ultron.server import call_assistant

        monkeypatch.setattr(call_assistant, "SETTINGS", tmp_path / "calls.json")
        monkeypatch.setattr(
            call_assistant, "MESSAGES", tmp_path / "messages.json"
        )
        monkeypatch.setattr(call_assistant, "_SESSIONS", {})
        monkeypatch.setattr(call_assistant, "_OUTBOUND", {})
        monkeypatch.setattr(
            call_assistant,
            "_brain_reply",
            lambda history, settings: "Hello from Ultron.",
        )
        app = FastAPI()
        router = create_webhook_router(
            bridge=MagicMock(), twilio_auth_token="test_token"
        )
        app.include_router(router)
        return TestClient(app)

    def test_voice_greets_answers_and_records_voicemail(self, voice_client):
        with patch(
            "ultron.server.webhook_routes._validate_twilio_signature",
            return_value=True,
        ):
            call = voice_client.post(
                "/webhooks/twilio/voice",
                data={
                    "CallSid": "CA1",
                    "From": "+15551234567",
                    "To": "+15557654321",
                },
            )
            assert call.status_code == 200
            assert "<Gather" in call.text

            turn = voice_client.post(
                "/webhooks/twilio/voice/gather",
                data={
                    "CallSid": "CA1",
                    "From": "+15551234567",
                    "SpeechResult": "What is the time?",
                },
            )
            assert turn.status_code == 200
            assert "Hello from Ultron." in turn.text

            rec = voice_client.post(
                "/webhooks/twilio/voice/recording",
                data={
                    "CallSid": "CA2",
                    "From": "+15551234567",
                    "RecordingUrl": "https://example.com/rec",
                },
            )
            assert rec.status_code == 200
            tr = voice_client.post(
                "/webhooks/twilio/voice/transcript",
                data={
                    "CallSid": "CA2",
                    "TranscriptionText": "Call me back",
                },
            )
            assert tr.status_code == 200
        from ultron.server import call_assistant

        msgs = call_assistant.recent_messages()
        assert msgs[0]["transcription"] == "Call me back"
        assert msgs[0]["recording_url"] == "https://example.com/rec"

    def test_voice_rejects_bad_signature(self, voice_client):
        with patch(
            "ultron.server.webhook_routes._validate_twilio_signature",
            return_value=False,
        ):
            resp = voice_client.post(
                "/webhooks/twilio/voice", data={"CallSid": "CA1"}
            )
        assert resp.status_code == 403

    def test_voice_outbound_gather_records_yes_no_answer(self, voice_client):
        import threading
        import time

        from ultron.server import call_assistant

        call_assistant._OUTBOUND["cid1"] = {
            "cid": "cid1",
            "call_sid": "CAO1",
            "to": "+919876543210",
            "label": "Mummy",
            "message": "I am skipping dinner.",
            "question": "Is that okay?",
            "started": time.time(),
            "result": None,
            "done": threading.Event(),
            "waiting": False,
        }
        with patch(
            "ultron.server.webhook_routes._validate_twilio_signature",
            return_value=True,
        ):
            resp = voice_client.post(
                "/webhooks/twilio/voice/outbound_gather?cid=cid1",
                data={"SpeechResult": "No, I am not happy", "CallSid": "CAO1"},
            )
        assert resp.status_code == 200
        assert "Thank you" in resp.text
        saved = call_assistant.recent_messages(1)[0]
        assert saved["direction"] == "outbound"
        assert saved["caller"] == "Mummy"
        assert saved["answer"] == "no"

    def test_voice_outbound_status_records_unanswered_call(self, voice_client):
        import threading
        import time

        from ultron.server import call_assistant

        call_assistant._OUTBOUND["cid2"] = {
            "cid": "cid2",
            "call_sid": "CAO2",
            "to": "+919876543210",
            "label": "Mummy",
            "message": "I am skipping dinner.",
            "question": "Is that okay?",
            "started": time.time(),
            "result": None,
            "done": threading.Event(),
            "waiting": False,
        }
        with patch(
            "ultron.server.webhook_routes._validate_twilio_signature",
            return_value=True,
        ):
            resp = voice_client.post(
                "/webhooks/twilio/voice/outbound_status?cid=cid2",
                data={"CallStatus": "busy", "CallSid": "CAO2"},
            )
        assert resp.status_code == 200
        assert call_assistant._OUTBOUND["cid2"]["result"]["answer"] == "unanswered"
        assert call_assistant._OUTBOUND["cid2"]["done"].is_set()
        saved = call_assistant.recent_messages(1)[0]
        assert saved["direction"] == "outbound"
        assert saved["answer"] == "unanswered"


class TestBlueBubblesWebhook:
    @pytest.fixture
    def bb_app(self, mock_bridge):
        app = FastAPI()
        router = create_webhook_router(
            bridge=mock_bridge,
            bluebubbles_password="bb_secret",
        )
        app.include_router(router)
        return app

    @pytest.fixture
    def bb_client(self, bb_app):
        return TestClient(bb_app)

    def test_valid_bluebubbles_webhook(self, bb_client, mock_bridge):
        resp = bb_client.post(
            "/webhooks/bluebubbles",
            json={
                "type": "new-message",
                "data": {
                    "handle": {"address": "user@icloud.com"},
                    "text": "hello from imessage",
                    "guid": "msg-123",
                },
            },
            headers={"Authorization": "bb_secret"},
        )
        assert resp.status_code == 200

    def test_wrong_password_rejected(self, bb_client):
        resp = bb_client.post(
            "/webhooks/bluebubbles",
            json={"type": "new-message", "data": {}},
            headers={"Authorization": "wrong_password"},
        )
        assert resp.status_code == 403


class TestWhatsAppWebhook:
    @pytest.fixture
    def wa_app(self, mock_bridge):
        app = FastAPI()
        router = create_webhook_router(
            bridge=mock_bridge,
            whatsapp_verify_token="wa_verify_123",
            whatsapp_app_secret="wa_secret",
        )
        app.include_router(router)
        return app

    @pytest.fixture
    def wa_client(self, wa_app):
        return TestClient(wa_app)

    def test_verification_challenge(self, wa_client):
        resp = wa_client.get(
            "/webhooks/whatsapp",
            params={
                "hub.mode": "subscribe",
                "hub.verify_token": "wa_verify_123",
                "hub.challenge": "challenge_string_42",
            },
        )
        assert resp.status_code == 200
        assert resp.text == "challenge_string_42"

    def test_verification_wrong_token(self, wa_client):
        resp = wa_client.get(
            "/webhooks/whatsapp",
            params={
                "hub.mode": "subscribe",
                "hub.verify_token": "wrong_token",
                "hub.challenge": "challenge_string_42",
            },
        )
        assert resp.status_code == 403

    def test_invalid_signature_rejected(self, wa_client):
        payload = {
            "entry": [
                {
                    "changes": [
                        {
                            "value": {
                                "messages": [
                                    {
                                        "from": "123",
                                        "text": {"body": "hi"},
                                        "id": "x",
                                        "type": "text",
                                    }
                                ]
                            }
                        }
                    ]
                }
            ]
        }
        body_bytes = json.dumps(payload).encode()
        resp = wa_client.post(
            "/webhooks/whatsapp",
            content=body_bytes,
            headers={
                "Content-Type": "application/json",
                "X-Hub-Signature-256": "sha256=invalid",
            },
        )
        assert resp.status_code == 403

    def test_valid_message_webhook(self, wa_client, mock_bridge):
        payload = {
            "entry": [
                {
                    "changes": [
                        {
                            "value": {
                                "messages": [
                                    {
                                        "from": "15551234567",
                                        "text": {"body": "hello wa"},
                                        "id": "wamid.abc123",
                                        "type": "text",
                                    }
                                ]
                            }
                        }
                    ]
                }
            ]
        }
        body_bytes = json.dumps(payload).encode()
        sig = hmac.new(b"wa_secret", body_bytes, hashlib.sha256).hexdigest()
        resp = wa_client.post(
            "/webhooks/whatsapp",
            content=body_bytes,
            headers={
                "Content-Type": "application/json",
                "X-Hub-Signature-256": f"sha256={sig}",
            },
        )
        assert resp.status_code == 200


class TestWebhooksFailClosed:
    """When a channel's secret/token is unset, webhooks must reject (403)."""

    def _client(self, mock_bridge, **kwargs):
        app = FastAPI()
        app.include_router(create_webhook_router(bridge=mock_bridge, **kwargs))
        return TestClient(app)

    def test_twilio_without_token_rejected(self, mock_bridge):
        c = self._client(mock_bridge)  # no twilio_auth_token
        resp = c.post(
            "/webhooks/twilio",
            data={"From": "+15551234567", "Body": "hi", "MessageSid": "SM1"},
        )
        assert resp.status_code == 403
        mock_bridge.handle_incoming.assert_not_called()

    def test_bluebubbles_without_password_rejected(self, mock_bridge):
        c = self._client(mock_bridge)  # no bluebubbles_password
        resp = c.post(
            "/webhooks/bluebubbles",
            json={"type": "new-message", "data": {}},
            headers={"Authorization": "anything"},
        )
        assert resp.status_code == 403

    def test_whatsapp_without_secret_rejected(self, mock_bridge):
        c = self._client(mock_bridge)  # no whatsapp_app_secret
        resp = c.post(
            "/webhooks/whatsapp",
            content=b"{}",
            headers={"Content-Type": "application/json"},
        )
        assert resp.status_code == 403

    def test_whatsapp_verify_without_token_rejected(self, mock_bridge):
        c = self._client(mock_bridge)  # no whatsapp_verify_token
        resp = c.get(
            "/webhooks/whatsapp",
            params={
                "hub.mode": "subscribe",
                "hub.verify_token": "",
                "hub.challenge": "x",
            },
        )
        assert resp.status_code == 403

"""Tests for the Twilio Voice call assistant."""

from __future__ import annotations

import pytest

from ultron.server import assistant_tools, call_assistant


@pytest.fixture
def calls(tmp_path, monkeypatch):
    monkeypatch.setattr(call_assistant, "SETTINGS", tmp_path / "calls.json")
    monkeypatch.setattr(call_assistant, "MESSAGES", tmp_path / "messages.json")
    monkeypatch.setattr(call_assistant, "_SESSIONS", {})
    monkeypatch.setattr(call_assistant, "_OUTBOUND", {})
    return call_assistant


def test_incoming_call_greets_and_gathers(calls):
    xml = calls.incoming_twiml("CA1", "+15550001111")
    assert xml.startswith("<?xml")
    assert "<Gather" in xml
    assert "/webhooks/twilio/voice/gather" in xml
    assert "Ultron" in xml


def test_caller_turn_uses_brain_without_tools_and_keeps_context(calls, monkeypatch):
    seen = []

    def fake_reply(history, settings):
        seen.append(list(history))
        return "It is two o'clock. Anything else?"

    monkeypatch.setattr(calls, "_brain_reply", fake_reply)
    calls.incoming_twiml("CA2", "+15550001111")
    xml = calls.answer_twiml("CA2", "+15550001111", "What time is it?")
    assert "It is two o'clock. Anything else?" in xml
    assert "<Gather" in xml
    assert seen[0][-1] == {"role": "user", "content": "What time is it?"}

    calls.answer_twiml("CA2", "+15550001111", "And the weather?")
    assert [m["role"] for m in seen[1]] == ["user", "assistant", "user"]


def test_caller_can_ask_for_voicemail(calls):
    xml = calls.answer_twiml("CA3", "+15550001111", "Please take a message")
    assert "<Record" in xml
    assert "/webhooks/twilio/voice/recording" in xml
    assert "/webhooks/twilio/voice/transcript" in xml


def test_voicemail_recording_and_transcript_are_saved(calls, monkeypatch):
    pushed = []
    monkeypatch.setattr(
        assistant_tools, "push_event", lambda kind, text: pushed.append((kind, text))
    )
    calls.incoming_twiml("CA4", "+15550001111")
    calls.answer_twiml("CA4", "+15550001111", "Please tell him I called")
    end = calls.recording_twiml(
        "CA4", "+15550001111", "https://api.twilio.com/recordings/RE1"
    )
    assert "Goodbye" in end
    calls.transcript_callback("CA4", "Hi, this is Ravi. Please call me back.")
    message = calls.recent_messages(1)[0]
    assert message["caller"] == "+15550001111"
    assert message["recording_url"] == "https://api.twilio.com/recordings/RE1"
    assert message["transcription"] == "Hi, this is Ravi. Please call me back."
    assert message["history"] == [
        {"role": "user", "content": "Please tell him I called"}
    ]
    assert pushed and pushed[0][0] == "call"
    assert "+15550001111" in pushed[0][1]


def test_bye_ends_the_call(calls):
    xml = calls.answer_twiml("CA5", "+15550001111", "Okay, bye")
    assert "<Gather" not in xml
    assert "Goodbye" in xml


def test_brain_failure_offers_voicemail(calls, monkeypatch):
    def fail(_history, _settings):
        raise RuntimeError("model down")

    monkeypatch.setattr(calls, "_brain_reply", fail)
    xml = calls.answer_twiml("CA6", "+15550001111", "Who won the match?")
    assert "<Record" in xml


def test_max_turns_offers_voicemail(calls, monkeypatch):
    monkeypatch.setattr(calls, "_brain_reply", lambda _h, _s: "One moment please.")
    calls.save_settings({"max_turns": 1})
    calls.incoming_twiml("CA7", "+15550001111")
    first = calls.answer_twiml("CA7", "+15550001111", "Hello?")
    assert "<Gather" in first
    second = calls.answer_twiml("CA7", "+15550001111", "Are you there?")
    assert "<Record" in second


def test_disabled_call_forwards_or_declines(calls):
    calls.save_settings({"enabled": False})
    assert "<Say" in calls.incoming_twiml("CA8", "+15550001111")
    calls.save_settings({"enabled": False, "forward_to": "+15559998888"})
    forwarded = calls.incoming_twiml("CA8", "+15550001111")
    assert "<Dial" in forwarded and "+15559998888" in forwarded


def test_settings_validation(calls):
    with pytest.raises(ValueError):
        calls.save_settings({"forward_to": "call me maybe"})
    saved = calls.save_settings({"forward_to": "+15559998888", "max_turns": 99})
    assert saved["forward_to"] + "|" + str(saved["max_turns"]) == (
        "+15559998888|12"
    )


def test_brain_check_calls_tool_reads_messages(calls):
    from ultron.server import ultron_brain

    calls.add_message("CA9", "+15550002222", transcription="Please call back")
    out = ultron_brain._run_tool_raw("t", "check_calls", {"limit": 3})
    assert "Please call back" in out


def test_slow_brain_times_out_to_voicemail(calls, monkeypatch):
    import threading

    release = threading.Event()

    def slow(_history, _settings):
        release.wait(2)
        return "Too late to say this."

    monkeypatch.setattr(calls, "_brain_reply", slow)
    monkeypatch.setattr(calls, "answer_timeout", lambda: 0.05)
    calls.incoming_twiml("CA10", "+15550001111")
    xml = calls.answer_twiml("CA10", "+15550001111", "What is the time?")
    release.set()
    assert "<Record" in xml
    assert "Too late" not in xml


def test_answer_timeout_stays_under_twilio_limit(calls, monkeypatch):
    monkeypatch.delenv("ULTRON_CALL_ANSWER_TIMEOUT", raising=False)
    assert 1.0 <= calls.answer_timeout() <= 12.0
    monkeypatch.setenv("ULTRON_CALL_ANSWER_TIMEOUT", "99")
    assert calls.answer_timeout() == 12.0
    monkeypatch.setenv("ULTRON_CALL_ANSWER_TIMEOUT", "3")
    assert calls.answer_timeout() == 3.0


def test_brain_reply_uses_local_model_with_short_limit(calls, monkeypatch):
    from ultron.server import ultron_brain

    seen = {}

    def fake_chat(messages, tools, model=None, max_tokens=700):
        seen.update(
            messages=messages, tools=tools, model=model, max_tokens=max_tokens
        )
        return {"content": "Hello."}

    monkeypatch.setattr(ultron_brain, "_chat", fake_chat)
    calls.save_settings({"model": "qwen3.5:2b"})
    out = calls._brain_reply(
        [{"role": "user", "content": "hi"}], calls.load_settings()
    )
    assert out == "Hello."
    assert seen["model"] == "qwen3.5:2b"
    assert seen["tools"] is False
    assert seen["max_tokens"] == 220


def test_brain_reply_defaults_to_local_ollama(calls, monkeypatch):
    from ultron.server import ultron_brain

    monkeypatch.delenv("ULTRON_CALL_MODEL", raising=False)
    monkeypatch.setattr(ultron_brain, "LOCAL_MODEL", "qwen3.5:2b")
    seen = []

    def fake_chat(messages, tools, model=None, max_tokens=700):
        seen.append(model)
        return {"content": "Local answer."}

    monkeypatch.setattr(ultron_brain, "_chat", fake_chat)
    calls.save_settings({"model": ""})
    out = calls._brain_reply(
        [{"role": "user", "content": "hi"}], calls.load_settings()
    )
    assert out == "Local answer."
    assert seen == ["qwen3.5:2b"]


def test_brain_reply_uses_cloud_backup_when_local_fails(calls, monkeypatch):
    from ultron.server import ultron_brain

    monkeypatch.delenv("ULTRON_CALL_MODEL", raising=False)
    monkeypatch.setattr(ultron_brain, "LOCAL_MODEL", "qwen3.5:2b")
    seen = []

    def fake_chat(messages, tools, model=None, max_tokens=700):
        seen.append(model)
        if model is not None:
            raise RuntimeError("ollama is off")
        return {"content": "Cloud answer."}

    monkeypatch.setattr(ultron_brain, "_chat", fake_chat)
    calls.save_settings({"model": ""})
    out = calls._brain_reply(
        [{"role": "user", "content": "hi"}], calls.load_settings()
    )
    assert out == "Cloud answer."
    assert seen == ["qwen3.5:2b", None]


def test_contacts_are_saved_and_resolved(calls):
    saved = calls.save_settings(
        {"contacts": {"Mummy": "+91 98765 43210"}, "public_url": "https://t.example/"}
    )
    assert saved["contacts"] == {"Mummy": "+919876543210"}
    assert saved["public_url"] == "https://t.example"
    assert calls.resolve_contact("mummy") == ("Mummy", "+919876543210")
    assert calls.resolve_contact("+15551234567")[1] == "+15551234567"
    with pytest.raises(ValueError):
        calls.save_settings({"contacts": {"Mummy": "12345"}})
    with pytest.raises(ValueError):
        calls.save_settings({"public_url": "not a url"})


def test_classify_answer():
    from ultron.server.call_assistant import classify_answer

    assert classify_answer("Yes, that is fine") == "yes"
    assert classify_answer("No problem") == "yes"
    assert classify_answer("No, I am not coming") == "no"
    assert classify_answer("Nahi, tell him no") == "no"
    assert classify_answer("Maybe later") == "unclear"
    assert classify_answer("") == "unclear"
    assert classify_answer("Han ji, tell her") == "yes"
    assert classify_answer("Haan") == "yes"


def test_outbound_call_says_message_and_reports_answer(calls, monkeypatch):
    import threading
    import time as _time

    monkeypatch.setenv("TWILIO_PHONE_NUMBER", "+15550009999")
    calls.save_settings(
        {"contacts": {"Mummy": "+919876543210"}, "public_url": "https://tunnel.example"}
    )
    sent = {}

    class FakeCalls:
        def create(self, **kwargs):
            sent.update(kwargs)
            return type("Call", (), {"sid": "CAOUT1"})()

    class FakeClient:
        calls = FakeCalls()

    def answer_later():
        for _ in range(200):
            if "twiml" in sent:
                break
            _time.sleep(0.01)
        assert "/webhooks/twilio/voice/outbound_gather?cid=" in sent["twiml"]
        assert "I am skipping dinner" in sent["twiml"]
        cid = sent["twiml"].split("cid=", 1)[1].split('"', 1)[0]
        calls.outbound_answer_twiml(cid, "Yes, that is okay")

    worker = threading.Thread(target=answer_later, daemon=True)
    worker.start()
    result = calls.place_call(
        "+919876543210",
        "Mummy",
        "I am skipping dinner.",
        "Is that okay?",
        wait_seconds=3,
        client=FakeClient(),
    )
    assert result["ok"] is True and result["answer"] == "yes"
    assert sent["to"] == "+919876543210"
    assert sent["from_"] == "+15550009999"
    saved = calls.recent_messages(1)[0]
    assert saved["direction"] == "outbound"
    assert saved["caller"] == "Mummy"
    assert saved["answer"] == "yes"
    assert "Yes, that is okay" in saved["transcription"]


def test_brain_call_contact_tool_uses_contacts(calls, monkeypatch):
    from ultron.server import ultron_brain

    calls.save_settings({"contacts": {"Mummy": "+919876543210"}})
    seen = {}

    def fake_place(number, label, message, question, wait_seconds=None, **kw):
        seen.update(number=number, label=label, message=message, question=question)
        return {
            "ok": True,
            "pending": False,
            "label": label,
            "to": number,
            "answer": "no",
            "speech": "No, I am out tonight",
        }

    monkeypatch.setattr(calls, "place_call", fake_place)
    out = ultron_brain._run_tool_raw(
        "t",
        "call_contact",
        {
            "contact": "mummy",
            "message": "I am skipping dinner",
            "question": "Is that okay?",
        },
        "call mummy and tell her I am skipping dinner",
    )
    assert "NO" in out
    assert seen["number"] == "+919876543210"
    assert seen["label"] == "Mummy"
    assert "No, I am out tonight" in out


def test_transcript_before_recording_keeps_one_message(calls):
    calls.incoming_twiml("CA11", "+15550001111")
    calls.transcript_callback("CA11", "Please call me back.")
    calls.recording_twiml(
        "CA11", "+15550001111", "https://api.twilio.com/recordings/RE2"
    )
    items = calls.recent_messages(5)
    assert len(items) == 1
    assert items[0]["caller"] == "+15550001111"
    assert items[0]["recording_url"] == "https://api.twilio.com/recordings/RE2"
    assert items[0]["transcription"] == "Please call me back."


def test_partial_contact_name_finds_saved_number(calls):
    calls.save_settings({"contacts": {"Mummy": "+919876543210"}})
    assert calls.resolve_contact("mum") == ("Mummy", "+919876543210")
    assert calls.resolve_contact("Mummy ji") == ("Mummy", "+919876543210")
    assert calls.resolve_contact("papa") == ("", "")


def test_unanswered_outbound_call_reports_not_answered(calls, monkeypatch):
    import threading
    import time as _time

    monkeypatch.setenv("TWILIO_PHONE_NUMBER", "+15550009999")
    calls.save_settings({"public_url": "https://tunnel.example"})
    sent = {}

    class FakeCalls:
        def create(self, **kwargs):
            sent.update(kwargs)
            return type("Call", (), {"sid": "CAOUT2"})()

    class FakeClient:
        calls = FakeCalls()

    def fail_call():
        for _ in range(200):
            if "status_callback" in sent:
                break
            _time.sleep(0.01)
        assert "/webhooks/twilio/voice/outbound_status?cid=" in sent[
            "status_callback"
        ]
        cid = sent["status_callback"].split("cid=", 1)[1]
        calls.outbound_status_twiml(cid, "no-answer")

    worker = threading.Thread(target=fail_call, daemon=True)
    worker.start()
    result = calls.place_call(
        "+919876543210", "Mummy", "Dinner is cancelled.", wait_seconds=3,
        client=FakeClient(),
    )
    assert result["ok"] is True and result["pending"] is False
    assert result["answer"] == "unanswered"
    assert result["status"] == "no-answer"
    saved = calls.recent_messages(1)[0]
    assert saved["direction"] == "outbound"
    assert saved["answer"] == "unanswered"


def test_call_contact_reports_unanswered(calls, monkeypatch):
    calls.save_settings({"contacts": {"Mummy": "+919876543210"}})

    def fake_place(number, label, message, question, wait_seconds=None, **kw):
        return {
            "ok": True,
            "pending": False,
            "label": label,
            "to": number,
            "answer": "unanswered",
            "speech": "",
            "status": "busy",
        }

    monkeypatch.setattr(calls, "place_call", fake_place)
    out = calls.call_contact_tool(
        {"contact": "mummy", "message": "I am skipping dinner"}
    )
    assert "not answered" in out and "busy" in out


def test_recording_audio_checks_source_and_fetch(calls, monkeypatch):
    import httpx

    calls.add_message("CA12", "+15550001111", recording_url="https://evil.example/r")
    with pytest.raises(ValueError):
        calls.recording_audio("CA12")
    calls.add_message(
        "CA13",
        "+15550001111",
        recording_url="https://api.twilio.com/2010-04-01/Accounts/AC/Recordings/RE1",
    )
    monkeypatch.delenv("TWILIO_ACCOUNT_SID", raising=False)
    with pytest.raises(ValueError):
        calls.recording_audio("CA13")
    monkeypatch.setenv("TWILIO_ACCOUNT_SID", "AC123")
    monkeypatch.setenv("TWILIO_AUTH_TOKEN", "tok")
    seen = {}

    def fake_get(url, **kwargs):
        seen.update(url=url, kwargs=kwargs)
        return type(
            "R",
            (),
            {"content": b"mp3", "raise_for_status": lambda self: None},
        )()

    monkeypatch.setattr(httpx, "get", fake_get)
    assert calls.recording_audio("CA13") == b"mp3"
    assert seen["url"].endswith("RE1.mp3")
    assert seen["kwargs"]["auth"] == ("AC123", "tok")


def test_state_and_status_report_setup_without_secrets(calls, monkeypatch):
    import json as _json
    import sys
    import types

    monkeypatch.setitem(sys.modules, "twilio", types.ModuleType("twilio"))
    for key in (
        "TWILIO_ACCOUNT_SID",
        "TWILIO_AUTH_TOKEN",
        "TWILIO_PHONE_NUMBER",
        "ULTRON_PUBLIC_URL",
    ):
        monkeypatch.delenv(key, raising=False)
    info = calls.status()
    assert info["inbound_ready"] is False
    assert "TWILIO_AUTH_TOKEN" in info["missing"]
    assert "Public URL" in info["missing"]
    assert info["voice_webhook"].endswith("/webhooks/twilio/voice")

    monkeypatch.setenv("TWILIO_ACCOUNT_SID", "ACsecret")
    monkeypatch.setenv("TWILIO_AUTH_TOKEN", "tok-secret")
    monkeypatch.setenv("TWILIO_PHONE_NUMBER", "+15550009999")
    calls.save_settings({"public_url": "https://tunnel.example"})
    info = calls.status()
    assert info["inbound_ready"] is True
    assert info["outbound_ready"] is True
    assert info["voice_webhook"] == (
        "https://tunnel.example/webhooks/twilio/voice"
    )
    blob = _json.dumps(calls.state())
    assert "tok-secret" not in blob and "ACsecret" not in blob


def test_recent_calls_text_and_instant_command(calls):
    from ultron.server import ultron_brain

    calls.incoming_twiml("CA20", "+15550001111")
    calls.answer_twiml("CA20", "+15550001111", "Please take a message")
    calls.recording_twiml("CA20", "+15550001111", "https://api.twilio.com/r/RE9")
    calls.transcript_callback("CA20", "Call me when you are free.")
    calls.add_message(
        "CA21",
        "Mummy",
        transcription="Yes okay",
        direction="outbound",
        answer="yes",
        message="Skipping dinner",
    )
    text = ultron_brain._recent_calls_text()
    assert "Voicemail from +15550001111" in text
    assert "Call me when you are free." in text
    assert "Call to Mummy: they said yes." in text
    fast = ultron_brain._instant("t", "check my voicemails")
    assert fast == text
    assert (
        ultron_brain._instant("t", "call mummy and tell her I am skipping dinner")
        is None
    )


def test_voice_choice_sets_say_and_language(calls):
    calls.save_settings({"voice": "Polly.Aditi"})
    greeting = calls.incoming_twiml("CA30", "+15550001111")
    assert 'voice="Polly.Aditi"' in greeting
    assert 'language="en-IN"' in greeting
    calls.save_settings({"voice": "Polly.Joanna"})
    voicemail = calls.answer_twiml("CA30", "+15550001111", "Please take a message")
    assert 'voice="Polly.Joanna"' in voicemail
    assert '<Record action=' in voicemail and 'language="en-US"' in voicemail
    with pytest.raises(ValueError):
        calls.save_settings({"voice": "Polly.Fake"})
    assert calls.load_settings()["voice"] == "Polly.Joanna"


def test_blocked_numbers_are_refused(calls):
    saved = calls.save_settings({"blocked": ["+1 (555) 000-1111"]})
    assert saved["blocked"] == ["+15550001111"]
    xml = calls.incoming_twiml("CA31", "+15550001111")
    assert "not accepted" in xml and "<Gather" not in xml
    turn = calls.answer_twiml("CA31", "+15550001111", "Hello?")
    assert "not accepted" in turn
    calls.save_settings({"public_url": "https://tunnel.example"})
    result = calls.place_call(
        "+15550001111", "Spam", "Hello", wait_seconds=1, client=object()
    )
    assert result["ok"] is False and "blocked" in result["error"]
    with pytest.raises(ValueError):
        calls.save_settings({"blocked": ["12345"]})
    # Other callers still work.
    allowed = calls.incoming_twiml("CA32", "+15550002222")
    assert "<Gather" in allowed


def test_unheard_voicemails_are_tracked_and_marked(calls):
    calls.add_message("CA40", "+15550001111", transcription="One")
    calls.add_message("CA41", "+15550002222", transcription="Two")
    calls.add_message("CA42", "+15550003333", transcription="Old", heard=True)
    assert calls.unheard_count() == 2
    assert calls.mark_heard("CA40") == 1
    assert calls.unheard_count() == 1
    assert calls.mark_heard() == 1
    assert calls.unheard_count() == 0
    state = calls.state()
    assert state["unheard"] == 0
    voices = {v["id"]: v["language"] for v in state["setup"]["voices"]}
    assert voices["Polly.Aditi"] == "en-IN"


def test_recent_calls_helper_lists_for_brief(calls):
    from ultron.server import assistant_tools

    calls.add_message(
        "CA22", "+15550002222", transcription="Hi there", direction="inbound"
    )
    out = assistant_tools._recent_calls(5)
    assert out[0]["who"] == "+15550002222"
    assert out[0]["text"] == "Hi there"


def test_voicemail_alert_goes_out_once_with_transcript(calls, monkeypatch):
    import threading

    from ultron.server import assistant_tools

    sent = []
    done = threading.Event()

    def fake_telegram(text):
        sent.append(text)
        done.set()

    monkeypatch.setattr(assistant_tools, "_telegram", fake_telegram)
    monkeypatch.setattr(assistant_tools, "push_event", lambda kind, text: None)
    monkeypatch.setattr(calls, "_send_sms", lambda text, settings=None: None)
    calls.incoming_twiml("CA23", "+15550001111")
    calls.answer_twiml("CA23", "+15550001111", "Please take a message")
    calls.recording_twiml("CA23", "+15550001111", "https://api.twilio.com/r/RE10")
    assert not sent  # one alert only, when the text is ready
    calls.transcript_callback("CA23", "Please call me back tomorrow.")
    assert done.wait(2)
    assert sent and "Voicemail from +15550001111" in sent[0]
    assert "Please call me back tomorrow." in sent[0]


def test_quiet_hours_send_calls_to_voicemail(calls, monkeypatch):
    from datetime import datetime

    saved = calls.save_settings({"quiet_start": "22:00", "quiet_end": "07:00"})
    assert saved["quiet_start"] == "22:00" and saved["quiet_end"] == "07:00"
    assert calls._in_quiet_hours(saved, datetime(2026, 1, 1, 23, 0)) is True
    assert calls._in_quiet_hours(saved, datetime(2026, 1, 1, 6, 59)) is True
    assert calls._in_quiet_hours(saved, datetime(2026, 1, 1, 12, 0)) is False
    day = calls.save_settings({"quiet_start": "09:00", "quiet_end": "17:00"})
    assert calls._in_quiet_hours(day, datetime(2026, 1, 1, 10, 0)) is True
    assert calls._in_quiet_hours(day, datetime(2026, 1, 1, 18, 0)) is False
    with pytest.raises(ValueError):
        calls.save_settings({"quiet_start": "10pm"})
    with pytest.raises(ValueError):
        calls.save_settings({"quiet_start": "22:00", "quiet_end": ""})

    monkeypatch.setattr(calls, "_in_quiet_hours", lambda _settings, _now=None: True)
    xml = calls.incoming_twiml("CA60", "+15550001111")
    assert "<Record" in xml and "<Gather" not in xml
    turn = calls.answer_twiml("CA60", "+15550001111", "Hello?")
    assert "<Record" in turn


def test_urgent_call_forwards_when_number_is_set(calls):
    calls.save_settings({"forward_to": "+15559998888"})
    calls.incoming_twiml("CA50", "+15550001111")
    xml = calls.answer_twiml("CA50", "+15550001111", "This is urgent, please")
    assert "<Dial timeout=\"30\">+15559998888</Dial>" in xml
    assert "Please hold" in xml

    calls.incoming_twiml("CA51", "+15550001111")
    normal = calls.answer_twiml("CA51", "+15550001111", "Please take a message")
    assert "<Record" in normal and "<Dial" not in normal
    assert calls._URGENT_RE.search("ASAP please")
    assert not calls._URGENT_RE.search("I have an important question")


def test_twiml_replies_are_well_formed_xml(calls, monkeypatch):
    import xml.etree.ElementTree as ET

    monkeypatch.setattr(calls, "_brain_reply", lambda _h, _s: "Yes & no <ok>.")
    calls.save_settings({"forward_to": "+15559998888"})
    calls.incoming_twiml("CA70", "+15550001111")
    replies = [
        calls.answer_twiml("CA70", "+15550001111", "What is the time?"),
        calls.answer_twiml("CA70", "+15550001111", "This is urgent"),
        calls.answer_twiml("CA70", "+15550001111", "Please take a message"),
        calls._gather("Hi", "Polly.Aditi", "en-IN"),
        calls._hangup("Bye"),
    ]
    calls.save_settings({"quiet_start": "22:00", "quiet_end": "07:00"})
    monkeypatch.setattr(calls, "_in_quiet_hours", lambda _s, _n=None: True)
    replies.append(calls.incoming_twiml("CA71", "+15550001111"))
    for xml in replies:
        assert ET.fromstring(xml).tag == "Response"


def test_blocked_list_allows_the_full_limit(calls):
    numbers = [f"+1555{i:07d}" for i in range(100)]
    saved = calls.save_settings({"blocked": numbers})
    assert len(saved["blocked"]) == 100
    with pytest.raises(ValueError):
        calls.save_settings({"blocked": numbers + ["+15559999999"]})


def test_sms_alert_uses_notify_phone_and_twilio(calls, monkeypatch):
    import sys
    import types

    monkeypatch.setenv("TWILIO_ACCOUNT_SID", "AC123")
    monkeypatch.setenv("TWILIO_AUTH_TOKEN", "tok")
    monkeypatch.setenv("TWILIO_PHONE_NUMBER", "+15550009999")
    saved = calls.save_settings({"notify_phone": "+91 98765 43210"})
    assert saved["notify_phone"] == "+919876543210"
    with pytest.raises(ValueError):
        calls.save_settings({"notify_phone": "12345"})
    sent = {}

    class FakeMessages:
        def create(self, **kwargs):
            sent.update(kwargs)
            return type("M", (), {"sid": "SM1"})()

    class FakeClient:
        def __init__(self, sid, token):
            sent["auth"] = (sid, token)
            self.messages = FakeMessages()

    rest = types.ModuleType("twilio.rest")
    rest.Client = FakeClient
    twilio_mod = types.ModuleType("twilio")
    twilio_mod.rest = rest
    monkeypatch.setitem(sys.modules, "twilio", twilio_mod)
    monkeypatch.setitem(sys.modules, "twilio.rest", rest)
    calls._send_sms("New voicemail from +15550001111")
    assert sent["to"] == "+919876543210"
    assert sent["from_"] == "+15550009999"
    assert "New voicemail" in sent["body"]
    assert sent["auth"] == ("AC123", "tok")


def test_live_test_script_signs_twilio_webhooks():
    import importlib.util
    from pathlib import Path

    pytest.importorskip("twilio")
    from twilio.request_validator import RequestValidator

    root = Path(__file__).resolve().parents[2]
    spec = importlib.util.spec_from_file_location(
        "test_call_assistant_script", root / "scripts" / "test_call_assistant.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    url = "http://127.0.0.1:8000/webhooks/twilio/voice"
    params = {"CallSid": "CA1", "From": "+15551234567", "SpeechResult": "yes"}
    sig = mod.twilio_signature("secret_token", url, params)
    assert RequestValidator("secret_token").validate(url, params, sig)
    assert not RequestValidator("other_token").validate(url, params, sig)


def test_call_without_twilio_opens_whatsapp_chat(calls, monkeypatch):
    calls.save_settings({"contacts": {"Mummy": "+919876543210"}})
    for key in ("TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN", "TWILIO_PHONE_NUMBER"):
        monkeypatch.delenv(key, raising=False)
    opened = []
    monkeypatch.setattr(
        calls, "_open_whatsapp_chat", lambda number: opened.append(number) or True
    )
    out = calls.call_contact_tool({"contact": "mummy", "message": "hi"})
    assert opened == ["+919876543210"]
    assert "WhatsApp" in out and "+919876543219" not in out
    assert "voice call button" in out and "can't join" in out


def test_call_contact_without_saved_contact_asks_for_number(calls, monkeypatch):
    from ultron.server import assistant_tools

    out = assistant_tools.run(
        "call_contact", {"contact": "mummy", "message": "hi"}, "call mummy"
    )
    assert "No phone number saved" in out
    blocked = assistant_tools.run(
        "call_contact",
        {"contact": "+919876543210", "message": "hi"},
        "what is the weather",
    )
    assert "explicitly asks" in blocked

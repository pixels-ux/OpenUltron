"""Status frames for the HUD orb: thinking effort and tool use in the reply stream."""

from __future__ import annotations

import json

import pytest

pytest.importorskip("fastapi")

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from ultron.server import assistant_tools, ultron_brain  # noqa: E402


def _script(rounds: int):
    """A fake model that calls one tool for `rounds` rounds, then answers."""
    state = {"n": 0}

    def chat_stream(_convo):
        state["n"] += 1
        if state["n"] <= rounds:
            call = {
                "id": f"c{state['n']}",
                "function": {"name": "open_app", "arguments": '{"name": "calc"}'},
            }
            return {"content": "", "tool_calls": [call]}
            yield  # pragma: no cover - makes this a generator
        yield "Done, "
        yield "sir."
        return {"content": "Done, sir."}

    return chat_stream


@pytest.fixture
def brain(monkeypatch):
    monkeypatch.setattr(ultron_brain, "_instant", lambda conv, said: None)
    monkeypatch.setattr(ultron_brain, "_prefetch", lambda conv, said: None)
    monkeypatch.setattr(
        ultron_brain, "_run_tool", lambda conv, name, args, said="": "ok"
    )
    monkeypatch.setattr(assistant_tools, "memory_facts", lambda: [])
    ultron_brain._DRAFTS.clear()
    ultron_brain._FINAL.clear()
    return ultron_brain


MSGS = [{"role": "user", "content": "open the calculator"}]


@pytest.mark.parametrize(
    ("rounds", "levels"),
    [(0, ["easy"]), (1, ["easy", "normal"]), (3, ["easy", "normal", "normal", "hard"])],
)
def test_effort_grows_with_tool_rounds(brain, monkeypatch, rounds, levels):
    monkeypatch.setattr(brain, "_chat_stream", _script(rounds))
    items = list(brain.reply_events("t", MSGS))
    efforts = [
        i["level"] for i in items if isinstance(i, dict) and i["type"] == "effort"
    ]
    assert efforts == levels
    tools = [
        (i["name"], i["phase"])
        for i in items
        if isinstance(i, dict) and i["type"] == "tool"
    ]
    assert tools == [("open_app", "start"), ("open_app", "end")] * rounds
    assert "".join(i for i in items if isinstance(i, str)).strip() == "Done, sir."


def test_reply_stream_is_text_only(brain, monkeypatch):
    monkeypatch.setattr(brain, "_chat_stream", _script(2))
    parts = list(brain.reply_stream("t", MSGS))
    assert all(isinstance(p, str) for p in parts)
    assert "".join(parts).strip() == "Done, sir."


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(ultron_brain.ultron_router)
    return TestClient(app, base_url="http://127.0.0.1")


def test_route_sends_frames_only_when_asked(brain, monkeypatch):
    monkeypatch.setattr(brain, "_chat_stream", _script(1))
    client = _client()
    plain = client.post("/v1/ultron/reply/stream", json={"messages": MSGS})
    assert plain.status_code == 200
    assert brain.EVENT_MARK not in plain.text
    assert plain.text.strip() == "Done, sir."

    monkeypatch.setattr(brain, "_chat_stream", _script(1))
    rich = client.post(
        "/v1/ultron/reply/stream", json={"messages": MSGS, "events": True}
    )
    text, frames = _split(rich.text, brain.EVENT_MARK)
    assert {"type": "tool", "name": "open_app", "phase": "start"} in frames
    assert {"type": "effort", "level": "normal", "round": 1} in frames
    assert text.strip() == "Done, sir."


def test_event_polling_respects_hud_listening():
    saved_at = assistant_tools._HUD_LISTENING["at"]
    assistant_tools._HUD_LISTENING["at"] = 0.0
    assistant_tools.pop_events()
    client = _client()
    prefix = "routing-probe-"

    def probe(resp):
        assert resp.status_code == 200
        return [
            e["text"] for e in resp.json()["events"] if e["text"].startswith(prefix)
        ]

    try:
        assistant_tools.push_event("brief", prefix + "first")
        d = client.get("/v1/ultron/events", params={"client": "desktop"})
        assert d.json()["hud_listening"] is False
        assert probe(d) == [prefix + "first"]

        assistant_tools.push_event("brief", prefix + "second")
        h = client.get(
            "/v1/ultron/events", params={"client": "hud", "listening": "false"}
        )
        assert probe(h) == []
        d2 = client.get("/v1/ultron/events", params={"client": "desktop"})
        assert probe(d2) == [prefix + "second"]

        assistant_tools.push_event("brief", prefix + "third")
        h2 = client.get(
            "/v1/ultron/events", params={"client": "hud", "listening": "true"}
        )
        assert h2.json()["hud_listening"] is True
        assert probe(h2) == [prefix + "third"]

        assistant_tools.push_event("reminder", prefix + "fourth")
        d3 = client.get("/v1/ultron/events", params={"client": "desktop"})
        assert d3.json()["hud_listening"] is True
        assert probe(d3) == []

        assistant_tools._HUD_LISTENING["at"] = 0.0
        d4 = client.get("/v1/ultron/events", params={"client": "desktop"})
        assert probe(d4) == [prefix + "fourth"]
    finally:
        assistant_tools._HUD_LISTENING["at"] = saved_at
        assistant_tools.pop_events()


def test_meeting_mode_sends_events_only_to_hud(monkeypatch):
    from ultron import power_mode

    saved = dict(assistant_tools._HUD_LISTENING)
    assistant_tools._HUD_LISTENING.update(at=0.0, seen=0.0, listen=0.0)
    monkeypatch.setattr(power_mode, "meeting_mode", lambda: True)
    assistant_tools.pop_events()
    client = _client()
    try:
        assistant_tools.push_event("reminder", "meeting note")
        d = client.get("/v1/ultron/events", params={"client": "desktop"})
        assert d.json()["meeting_mode"] is True
        assert d.json()["events"] == []

        h = client.get(
            "/v1/ultron/events", params={"client": "hud", "listening": "false"}
        )
        assert [e["text"] for e in h.json()["events"]] == ["meeting note"]
    finally:
        assistant_tools._HUD_LISTENING.clear()
        assistant_tools._HUD_LISTENING.update(saved)
        assistant_tools.pop_events()


def test_hud_listen_command_is_consumed_once():
    saved = dict(assistant_tools._HUD_LISTENING)
    assistant_tools._HUD_LISTENING.update(at=0.0, seen=0.0, listen=0.0)
    client = _client()
    try:
        # No HUD has polled yet, but the command waits for the next HUD poll.
        assert client.post("/v1/ultron/hud/listen").json() == {"ok": False}
        h = client.get(
            "/v1/ultron/events", params={"client": "hud", "listening": "false"}
        ).json()
        assert h["listen"] is True
        h2 = client.get(
            "/v1/ultron/events", params={"client": "hud", "listening": "false"}
        ).json()
        assert h2["listen"] is False

        assert client.post("/v1/ultron/hud/listen").json() == {"ok": True}
        h3 = client.get(
            "/v1/ultron/events", params={"client": "hud", "listening": "false"}
        ).json()
        assert h3["listen"] is True
    finally:
        assistant_tools._HUD_LISTENING.update(saved)


def _local_reply(content: str = "local answer"):
    return {"choices": [{"message": {"role": "assistant", "content": content}}]}


def test_local_fallback_fits_context_and_keeps_latest_user(monkeypatch):
    monkeypatch.setenv("ULTRON_NUM_CTX", "2048")
    sent = []

    class Resp:
        status_code = 200
        text = ""

        def raise_for_status(self):
            pass

        def json(self):
            return _local_reply()

    def post(_url, json, **_kwargs):
        sent.append(json)
        return Resp()

    monkeypatch.setattr(ultron_brain.httpx, "post", post)
    messages = [{"role": "system", "content": "You are Ultron."}]
    for i in range(30):
        messages.append({"role": "user", "content": f"old question {i} " + "x" * 600})
        messages.append(
            {"role": "assistant", "content": f"old answer {i} " + "y" * 600}
        )
    messages.append({"role": "user", "content": "latest question"})

    msg = ultron_brain._local(messages)
    assert msg["content"] == "local answer"
    payload = sent[0]
    fitted = payload["messages"]
    assert fitted[0] == {"role": "system", "content": "You are Ultron."}
    assert fitted[-1] == {"role": "user", "content": "latest question"}
    assert len(fitted) < len(messages)
    assert ultron_brain._messages_tokens(fitted) <= 2048 - payload["max_tokens"]


def test_cloud_failure_uses_local_model_with_fitted_context(monkeypatch):
    monkeypatch.setenv("ULTRON_NUM_CTX", "2048")
    sent = []

    class Resp:
        status_code = 200
        text = ""

        def raise_for_status(self):
            pass

        def json(self):
            return _local_reply("fallback answer")

    def cloud_down(*_args, **_kwargs):
        raise RuntimeError("401 invalid api key")

    def post(_url, json, **_kwargs):
        sent.append(json)
        return Resp()

    monkeypatch.setattr(ultron_brain.httpx, "stream", cloud_down)
    monkeypatch.setattr(ultron_brain.httpx, "post", post)
    messages = [{"role": "system", "content": "guard"}]
    for i in range(20):
        messages.append({"role": "user", "content": f"old {i} " + "a" * 500})
        messages.append({"role": "assistant", "content": f"reply {i} " + "b" * 500})
    messages.append({"role": "user", "content": "still here?"})

    parts = list(ultron_brain._chat_stream(messages))
    assert "".join(parts) == "fallback answer"
    assert sent[0]["reasoning_effort"] == "none"
    fitted = sent[0]["messages"]
    assert fitted[0]["content"] == "guard"
    assert fitted[-1] == {"role": "user", "content": "still here?"}
    assert ultron_brain._messages_tokens(fitted) <= 2048 - sent[0]["max_tokens"]


def test_local_fallback_retries_smaller_context(monkeypatch):
    monkeypatch.setenv("ULTRON_NUM_CTX", "4096")
    payloads = []

    class Resp:
        def __init__(self, status, text):
            self.status_code = status
            self.text = text

        def raise_for_status(self):
            if self.status_code >= 400:
                raise RuntimeError(self.text)

        def json(self):
            return _local_reply("ok after retry")

    def post(_url, json, **_kwargs):
        payloads.append(json)
        if len(payloads) == 1:
            return Resp(400, "maximum context length exceeded")
        return Resp(200, "")

    monkeypatch.setattr(ultron_brain.httpx, "post", post)
    messages = [
        {"role": "system", "content": "guard"},
        {"role": "user", "content": "hello " + "z" * 8000},
    ]
    msg = ultron_brain._local(messages)
    assert msg["content"] == "ok after retry"
    assert len(payloads) == 2
    assert ultron_brain._messages_tokens(
        payloads[1]["messages"]
    ) < ultron_brain._messages_tokens(payloads[0]["messages"])


def _split(body: str, mark: str) -> tuple[str, list[dict]]:
    """Separate answer text from status frames (mark + one JSON line)."""
    head, *rest = body.split(mark)
    text, frames = [head], []
    for chunk in rest:
        line, _, tail = chunk.partition("\n")
        frames.append(json.loads(line))
        text.append(tail)
    return "".join(text), frames

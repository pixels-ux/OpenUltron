"""Tests for conversation history search, daily thread recap and tools wiring."""

from __future__ import annotations

import time
from datetime import date

import pytest

fastapi = pytest.importorskip("fastapi")
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from ultron.server import api_routes, history_control  # noqa: E402
from ultron.sessions import store as session_store  # noqa: E402
from ultron.sessions.store import ConversationStore  # noqa: E402


@pytest.fixture()
def db_path(tmp_path, monkeypatch):
    path = tmp_path / "conversations.db"
    monkeypatch.setattr(session_store, "_default_db", lambda: path)
    return path


def test_record_search_read_and_forget(db_path):
    store = ConversationStore()
    try:
        store.record_exchange("conv-a", "Where is my passport?", "In the blue drawer.")
        store.record_exchange("conv-a", "Book a dentist visit", "Done for Friday.")
    finally:
        store.close()

    found = history_control.run("search_conversations", {"query": "passport"}, "")
    assert found["untrusted"] == "past conversations"
    assert found["data"]["results"][0]["snippet"].startswith("Where is my passport?")

    thread = history_control.run("read_thread", {}, "")
    assert len(thread["data"]["messages"]) == 4
    assert thread["data"]["messages"][0]["role"] == "user"

    listed = history_control.run("list_conversations", {}, "")
    assert listed["conversations"][0]["id"] == "conv-a"

    refused = history_control.run(
        "forget_conversations", {"query": "passport"}, "hello"
    )
    assert refused.startswith("Only forget")
    wiped = history_control.run(
        "forget_conversations", {"query": "passport"}, "forget my passport question"
    )
    assert wiped.startswith("Forgot 1 message")
    remaining = history_control.run("search_conversations", {"query": "passport"}, "")
    assert remaining["data"]["results"] == []


def test_daily_recap_reads_thread(db_path):
    store = ConversationStore()
    try:
        store.record_exchange("c1", "Remember to call mom", "Okay, noted.")
    finally:
        store.close()
    recap = history_control.daily_recap()
    assert recap.startswith("Today's thread:")
    assert "call mom" in recap


def test_sessions_routes_search_and_read(db_path):
    store = ConversationStore()
    try:
        store.record_exchange("conv-1", "Hello Ultron", "Hello sir.")
    finally:
        store.close()
    app = FastAPI()
    api_routes.include_all_routes(app)
    client = TestClient(app)
    listed = client.get("/v1/sessions")
    assert listed.status_code == 200
    assert listed.json()["sessions"][0]["id"] == "conv-1"
    searched = client.get("/v1/sessions/search", params={"q": "Ultron"})
    assert searched.status_code == 200
    assert searched.json()["results"]
    one = client.get("/v1/sessions/conv-1")
    assert one.status_code == 200
    assert one.json()["messages"][0]["content"] == "Hello Ultron"
    assert client.get("/v1/sessions/missing").status_code == 404
    assert client.get("/v1/sessions/search", params={"q": " "}).status_code == 400


def test_brain_saves_exchange_and_exposes_new_tools(db_path):
    from ultron.server import ultron_brain

    ultron_brain._save_exchange(
        "voice-test",
        [{"role": "user", "content": "What did I say?"}],
        "You asked what you said.",
    )
    store = ConversationStore()
    try:
        conv = store.get("voice-test")
    finally:
        store.close()
    assert conv is not None
    assert conv["messages"][0]["content"] == "What did I say?"

    # Briefs should not pollute conversation history.
    ultron_brain._save_exchange(
        "brief",
        [{"role": "user", "content": "Give me my morning brief."}],
        "Brief text.",
    )
    assert ConversationStore().get("brief") is None

    names = {
        t["function"]["name"] for mod in ultron_brain._modules() for t in mod.TOOLS
    }
    assert {
        "find_products",
        "find_food",
        "search_travel",
        "place_order",
        "book_table",
        "book_travel",
        "save_card",
        "make_doc",
        "make_slides",
        "make_spreadsheet",
        "make_dashboard",
        "make_whiteboard",
        "make_design",
        "make_pdf",
        "edit_image",
        "share_artifact",
        "list_apps",
        "read_app",
        "app_action",
        "call_mcp_tool",
        "watch_app",
        "search_conversations",
        "read_thread",
        "forget_conversations",
    } <= names


def test_history_ordering_limit_and_literal_search(db_path):
    store = ConversationStore()
    try:
        base = time.time() - 10
        store.record_exchange("c1", "first", "one", ts=base)
        store.record_exchange("c1", "second", "two", ts=base)
        conv = store.get("c1")
        assert [m["content"] for m in conv["messages"]] == [
            "first",
            "one",
            "second",
            "two",
        ]
        last_two = store.today_thread(limit=2)
        assert [m["content"] for m in last_two] == ["second", "two"]
        store.record_exchange("c2", "100% done", "ok", ts=base)
        hits = store.search("%")
        assert len(hits) == 1
        assert hits[0]["snippet"].startswith("100% done")
        assert store.search("100%")[0]["conversation_id"] == "c2"
    finally:
        store.close()


def test_get_limit_returns_latest_messages(db_path):
    store = ConversationStore()
    try:
        base = time.time() - 10
        for i in range(3):
            store.record_exchange("c1", f"user {i}", f"reply {i}", ts=base + i)
        conv = store.get("c1", limit=2)
        assert [m["content"] for m in conv["messages"]] == ["user 2", "reply 2"]
    finally:
        store.close()


def test_history_day_uses_local_date(db_path):
    store = ConversationStore()
    try:
        yesterday = time.time() - 86400 * 2
        store.record_exchange("c2", "Old", "Reply", ts=yesterday)
    finally:
        store.close()
    assert store_today_empty() is True
    day = date.fromtimestamp(time.time() - 86400 * 2).isoformat()
    thread = history_control.run("read_thread", {"day": day}, "")
    assert thread["data"]["messages"][0]["content"] == "Old"


def store_today_empty() -> bool:
    store = ConversationStore()
    try:
        return store.today_thread() == []
    finally:
        store.close()

"""Tests for local to-dos: assistant tools, gates and API routes."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

pytest.importorskip("fastapi")

from fastapi import FastAPI
from fastapi.testclient import TestClient

from ultron.server import assistant_tools, ultron_brain, ultron_safety


@pytest.fixture
def todos(tmp_path, monkeypatch):
    monkeypatch.setattr(ultron_safety, "DB_PATH", tmp_path / "ultron.db")
    return assistant_tools


def test_todo_crud_and_due_dates(todos):
    first = todos.todo_add("Buy milk", "tomorrow")
    second = todos.todo_add("Send report", "")
    assert first["id"] > 0
    assert first["done"] is False
    assert first["due"] == (date.today() + timedelta(days=1)).isoformat()

    open_items = todos.todo_list()
    assert [t["text"] for t in open_items] == ["Buy milk", "Send report"]

    done = todos.todo_complete(str(first["id"]))
    assert done is not None and done["done"] is True
    assert [t["text"] for t in todos.todo_list()] == ["Send report"]
    all_items = todos.todo_list(include_done=True)
    assert [t["text"] for t in all_items] == ["Send report", "Buy milk"]

    removed = todos.todo_delete("report")
    assert removed is not None and removed["id"] == second["id"]
    assert [t["text"] for t in todos.todo_list(include_done=True)] == ["Buy milk"]


def test_todo_lookup_escapes_wildcards_and_matches_done_items(todos):
    percent = todos.todo_add("Finish 100% report")
    other = todos.todo_add("Other task")
    assert todos.todo_delete("_") is None
    assert len(todos.todo_list()) == 2
    assert todos.todo_delete("100%")["id"] == percent["id"]

    todos.todo_complete(str(other["id"]))
    removed = todos.todo_delete("other")
    assert removed is not None and removed["id"] == other["id"]
    assert todos.todo_list(include_done=True) == []


def test_todo_due_validation(todos):
    with pytest.raises(ValueError):
        todos.todo_add("Bad due", "someday")
    with pytest.raises(ValueError):
        todos.todo_add("   ", "")
    item = todos.todo_add("Call home", "2026-12-31 18:30")
    assert item["due"] == "2026-12-31 18:30"


def test_todo_tools_need_user_request(todos):
    assert todos.run("add_todo", {"text": "Buy milk"}, "open google").startswith(
        "Only add to-dos"
    )
    added = todos.run(
        "add_todo",
        {"text": "Buy milk", "due": "today"},
        "add buy milk to my todo list",
    )
    assert "Added to-do" in added
    assert todos.run("complete_todo", {"id_or_text": "milk"}, "open google").startswith(
        "Only complete to-dos"
    )
    assert todos.run("delete_todo", {"id_or_text": "milk"}, "open google").startswith(
        "Only delete to-dos"
    )
    completed = todos.run(
        "complete_todo", {"id_or_text": "milk"}, "mark buy milk done"
    )
    assert completed == "Marked done: Buy milk"
    assert todos.run("list_todos", {}, "")["todos"] == []
    assert todos.run("delete_todo", {"id_or_text": "milk"}, "delete milk") == (
        "Deleted to-do: Buy milk"
    )


def test_todo_routes(todos):
    app = FastAPI()
    app.include_router(ultron_brain.ultron_router)
    client = TestClient(app, base_url="http://127.0.0.1")

    assert client.get("/v1/ultron/todos").json() == {"todos": []}

    response = client.post(
        "/v1/ultron/todos", json={"text": "Pay bill", "due": "2026-12-31"}
    )
    assert response.status_code == 200
    body = response.json()
    todo = body["todo"]
    assert todo["text"] == "Pay bill"
    assert todo["due"] == "2026-12-31"
    assert body["todos"][0]["id"] == todo["id"]

    bad = client.post("/v1/ultron/todos", json={"text": "X", "due": "someday"})
    assert bad.status_code == 400
    blank = client.post("/v1/ultron/todos", json={"text": "   "})
    assert blank.status_code == 400

    completed = client.post(
        "/v1/ultron/todos/complete", json={"id_or_text": str(todo["id"])}
    )
    assert completed.status_code == 200
    assert completed.json()["todo"]["done"] is True
    open_only = client.get("/v1/ultron/todos", params={"include_done": False})
    assert open_only.json() == {"todos": []}

    missing = client.post("/v1/ultron/todos/complete", json={"id_or_text": "nope"})
    assert missing.status_code == 404
    missing_delete = client.post(
        "/v1/ultron/todos/delete", json={"id_or_text": "nope"}
    )
    assert missing_delete.status_code == 404

    deleted = client.post(
        "/v1/ultron/todos/delete", json={"id_or_text": str(todo["id"])}
    )
    assert deleted.status_code == 200
    assert deleted.json()["todos"] == []

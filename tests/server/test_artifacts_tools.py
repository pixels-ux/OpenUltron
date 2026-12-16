"""Tests for artifacts: docs, slides, sheets, dashboards, media and sharing."""

from __future__ import annotations

import pytest

fastapi = pytest.importorskip("fastapi")
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from ultron import artifacts  # noqa: E402
from ultron.server import artifacts_control as control  # noqa: E402
from ultron.server import artifacts_routes  # noqa: E402


@pytest.fixture()
def app_env(tmp_path, monkeypatch):
    monkeypatch.setattr(artifacts, "get_config_dir", lambda: tmp_path)
    return tmp_path


def test_doc_is_escaped_and_served_by_token(app_env):
    res = control.run(
        "make_doc",
        {
            "title": "Plan <Team>",
            "content": "# Head\n- item <script>alert(1)</script>\nBody",
        },
        "",
    )
    meta = res["artifact"]
    assert meta["kind"] == "doc"
    assert (
        "<script>alert(1)</script>"
        not in artifacts.ArtifactStore().read(meta["token"])[1].decode()
    )
    assert "&lt;script&gt;" in artifacts.ArtifactStore().read(meta["token"])[1].decode()
    assert meta["share_url"].endswith(f"/v1/artifacts/{meta['token']}")

    app = FastAPI()
    app.include_router(artifacts_routes.router)
    client = TestClient(app)
    listed = client.get("/v1/artifacts")
    assert listed.status_code == 200
    assert listed.json()["artifacts"][0]["id"] == meta["id"]
    page = client.get(f"/v1/artifacts/{meta['token']}")
    assert page.status_code == 200
    assert "text/html" in page.headers["content-type"]
    assert client.get("/v1/artifacts/not-a-real-token").status_code == 404


def test_slides_sheets_dashboard_whiteboard_design(app_env):
    slides = control.run(
        "make_slides",
        {"title": "Deck", "slides": [{"title": "One", "bullets": ["a", "b"]}, "Two"]},
        "",
    )["artifact"]
    html = artifacts.ArtifactStore().read(slides["token"])[1].decode()
    assert html.count('class="slide') == 2
    assert "One" in html

    sheets = control.run(
        "make_spreadsheet",
        {
            "title": "Budget",
            "columns": ["Item", "Cost"],
            "rows": [["Tea", 5], ["Cake", 8]],
        },
        "",
    )["artifact"]
    csv_text = artifacts.ArtifactStore().read(sheets["token"])[1].decode()
    assert csv_text.splitlines()[0] == "Item,Cost"
    assert "Tea,5" in csv_text

    dash = control.run(
        "make_dashboard",
        {"title": "Sales", "metrics": [{"label": "Revenue", "value": 10, "unit": "k"}]},
        "",
    )["artifact"]
    dash_html = artifacts.ArtifactStore().read(dash["token"])[1].decode()
    assert "Revenue" in dash_html and "width:100%" in dash_html

    board = control.run(
        "make_whiteboard",
        {
            "title": "Flow",
            "nodes": [
                {"id": "a", "label": "Start"},
                {"id": "b", "label": "End", "x": 400},
            ],
            "edges": [["a", "b"]],
        },
        "",
    )["artifact"]
    svg = artifacts.ArtifactStore().read(board["token"])[1].decode()
    assert "<svg" in svg and "marker-end" in svg

    design = control.run(
        "make_design",
        {"title": "Launch", "subtitle": "Tomorrow <soon>", "accent": "#00aa88"},
        "",
    )["artifact"]
    design_svg = artifacts.ArtifactStore().read(design["token"])[1].decode()
    assert "Launch" in design_svg and "&lt;soon&gt;" in design_svg


def test_pdf_and_image_edit_when_pillow_is_installed(app_env):
    pytest.importorskip("PIL")
    from PIL import Image

    pdf = control.run(
        "make_pdf",
        {"title": "Report", "content": "Line one.\n\n" + "word " * 800},
        "",
    )["artifact"]
    data = artifacts.ArtifactStore().read(pdf["token"])[1]
    assert data.startswith(b"%PDF")

    src = app_env / "source.png"
    Image.new("RGB", (120, 80), (255, 0, 0)).save(src)
    edited = control.run(
        "edit_image",
        {
            "source_path": str(src),
            "operations": [
                {"op": "resize", "width": 60, "height": 40},
                {"op": "grayscale"},
                {"op": "text", "text": "hi", "x": 5, "y": 5, "size": 12},
            ],
        },
        "",
    )["artifact"]
    out = artifacts.ArtifactStore().read(edited["token"])[1]
    assert out.startswith(b"\x89PNG")
    with Image.open(app_env / "artifacts" / edited["id"] / edited["filename"]) as img:
        assert img.size == (60, 40)


def test_image_edit_rejects_bad_operations(app_env):
    result = control.run(
        "edit_image",
        {"source_path": "/no/such/file.png", "operations": [{"op": "crop"}]},
        "",
    )
    assert "couldn't do that" in result


def test_csv_formula_injection_and_bad_color_are_neutralized(app_env):
    sheets = control.run(
        "make_spreadsheet",
        {
            "title": "Safe",
            "columns": ["=Head"],
            "rows": [["=1+1"], ["@cmd"], ["-5"], ["plain"]],
        },
        "",
    )["artifact"]
    lines = artifacts.ArtifactStore().read(sheets["token"])[1].decode().splitlines()
    assert lines == ["'=Head", "'=1+1", "'@cmd", "-5", "plain"]

    board = control.run(
        "make_whiteboard",
        {
            "title": "Colors",
            "nodes": [{"label": "n", "color": "#12345"}],
        },
        "",
    )["artifact"]
    svg = artifacts.ArtifactStore().read(board["token"])[1].decode()
    assert 'fill="#12345"' not in svg
    assert 'fill="#171a24"' in svg


def test_share_link_and_email_confirmation(app_env, monkeypatch):
    meta = control.run("make_doc", {"title": "Notes", "content": "Hello"}, "")[
        "artifact"
    ]

    refused = control.run("share_artifact", {"artifact_id": meta["id"]}, "hello")
    assert refused.startswith("Only share")

    link = control.run(
        "share_artifact", {"artifact_id": meta["id"], "via": "link"}, "share it"
    )
    assert link["url"] == meta["share_url"]

    pending = control.run(
        "share_artifact",
        {"artifact_id": meta["id"], "via": "email", "to": "friend@example.com"},
        "email this document",
    )
    assert pending["action"] == "send_artifact_email"
    assert pending["args"]["to"] == "friend@example.com"

    sent = {}
    from ultron.server import ultron_brain

    monkeypatch.setattr(
        ultron_brain,
        "send_email",
        lambda to, subject, body: sent.update(to=to, subject=subject, body=body),
    )
    done = control.execute("send_artifact_email", pending["args"])
    assert done.startswith("Shared 'Notes'")
    assert sent["to"] == "friend@example.com"
    assert meta["share_url"] in sent["body"]

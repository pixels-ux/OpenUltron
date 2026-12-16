"""Tests for artifacts: docs, slides, sheets, dashboards, media and sharing."""

from __future__ import annotations

import os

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


def test_share_base_url_validates_public_url(app_env, monkeypatch):
    monkeypatch.delenv("ULTRON_API_PORT", raising=False)

    def base(raw, port=None):
        monkeypatch.setenv("ULTRON_PUBLIC_URL", raw)
        if port is None:
            monkeypatch.delenv("ULTRON_API_PORT", raising=False)
        else:
            monkeypatch.setenv("ULTRON_API_PORT", port)
        return artifacts.share_base_url()

    for bad in (
        "",
        "   ",
        "not-a-url",
        "example.com/share",
        "ftp://share.example.com",
        "javascript:alert(1)",
        "//share.example.com",
        "https://user:pass@share.example.com",
        "https://share.example.com/?token=1",
        "https://share.example.com/#part",
        "https://share.example.com/a/../b",
        "https://share.example.com:99999",
        "https://exa mple.com",
        "http://",
    ):
        assert base(bad) == "http://localhost:8000"
    assert base("", port="9123") == "http://localhost:9123"
    assert base("", port="bad") == "http://localhost:8000"
    assert base("", port="70000") == "http://localhost:8000"

    assert base("https://share.example.com/") == "https://share.example.com"
    assert base("http://localhost:9000") == "http://localhost:9000"
    assert base("https://share.example.com/ultron/") == (
        "https://share.example.com/ultron"
    )
    assert base("http://[::1]:9000") == "http://[::1]:9000"
    monkeypatch.setenv("ULTRON_PUBLIC_URL", "https://share.example.com/")
    assert artifacts.share_url("tok") == "https://share.example.com/v1/artifacts/tok"


def test_direct_image_edit_and_tool(app_env):
    pytest.importorskip("PIL")
    from PIL import Image

    from ultron.tools.image_edit import ImageEditTool

    src = app_env / "direct.png"
    Image.new("RGB", (120, 80), (10, 20, 30)).save(src)
    meta = artifacts.edit_image(
        str(src),
        [
            {"op": "crop", "x": 10, "y": 10, "w": 100, "h": 60},
            {"op": "resize", "width": 50, "height": 30},
            {"op": "rotate", "degrees": 90},
            {"op": "flip", "direction": "vertical"},
            {"op": "blur", "radius": 1},
            {"op": "brightness", "factor": 1.2},
            {"op": "contrast", "factor": 1.1},
            {"op": "grayscale"},
            {"op": "text", "text": "ok", "x": 2, "y": 2, "size": 10},
        ],
        title="Direct",
    )
    assert meta["title"] == "Direct"
    assert meta["kind"] == "image"
    with Image.open(app_env / "artifacts" / meta["id"] / meta["filename"]) as img:
        assert img.size == (30, 50)

    result = ImageEditTool().execute(
        source_path=str(src),
        operations=[{"op": "resize", "width": 20, "height": 10}],
        title="Tool",
    )
    assert result.success is True
    assert result.metadata["kind"] == "image"
    bad = ImageEditTool().execute(source_path="", operations=[])
    assert bad.success is False and "source" in bad.content
    bad2 = ImageEditTool().execute(source_path=str(src), operations="resize")
    assert bad2.success is False and "list" in bad2.content


def test_direct_image_edit_rejects_bad_operations(app_env):
    pytest.importorskip("PIL")
    from PIL import Image

    src = app_env / "bad.png"
    Image.new("RGB", (20, 20), (0, 0, 0)).save(src)
    bad_cases = (
        ([], "at least one"),
        ([{"op": "blur"}] * 41, "Too many"),
        (["resize"], "must be an object"),
        ([{"op": "paint"}], "Unknown image edit"),
        ([{"op": "crop", "x": -1, "y": 0, "w": 5, "h": 5}], "crop needs"),
        ([{"op": "resize", "width": 0, "height": 5}], "resize needs"),
        ([{"op": "flip", "direction": "sideways"}], "flip direction"),
        ([{"op": "brightness", "factor": 9}], "brightness factor"),
        ([{"op": "blur", "radius": 999}], "blur radius"),
    )
    for operations, message in bad_cases:
        with pytest.raises(ValueError, match=message):
            artifacts.edit_image(str(src), operations)
    with pytest.raises(ValueError, match="Image not found"):
        artifacts.edit_image(str(app_env / "missing.png"), [{"op": "grayscale"}])


def test_pdf_uses_windows_font_when_other_fonts_missing(app_env, monkeypatch):
    pytest.importorskip("PIL")
    from PIL import ImageFont

    real_truetype = ImageFont.truetype
    font_file = next(
        (
            p
            for p in (
                "/System/Library/Fonts/Supplemental/Arial.ttf",
                "/Library/Fonts/Arial.ttf",
                "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
                "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
                "C:/Windows/Fonts/arial.ttf",
            )
            if os.path.isfile(p)
        ),
        None,
    )
    if font_file is None:
        pytest.skip("no TrueType font on this system")
    seen = []

    def fake_truetype(path, size):
        seen.append(str(path))
        if str(path).replace("\\", "/").lower().startswith("c:/windows/fonts/"):
            return real_truetype(font_file, size)
        raise OSError("missing font")

    monkeypatch.setattr(ImageFont, "truetype", fake_truetype)
    pdf = artifacts.create_artifact("pdf", "Fonts", content="Hello PDF")
    data = artifacts.ArtifactStore().read(pdf["token"])[1]
    assert data.startswith(b"%PDF")
    assert any(
        path.replace("\\", "/").lower().startswith("c:/windows/fonts/") for path in seen
    )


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


def test_design_svg_escapes_before_truncating(app_env):
    title = "x" * 69 + "&" + "y" * 20
    design = control.run("make_design", {"title": title, "subtitle": "A & B"}, "")[
        "artifact"
    ]
    svg = artifacts.ArtifactStore().read(design["token"])[1].decode()
    assert "&amp;" in svg
    assert "&amp;y" not in svg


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

"""Ultron file tools: real Word documents, document reading, and folder sorting."""

from __future__ import annotations

import zipfile
from pathlib import Path

from docx import Document

from ultron.server import assistant_tools


def _docx_text(path: Path) -> str:
    doc = Document(str(path))
    return "\n".join(p.text for p in doc.paragraphs)


def test_create_docx_writes_real_word_file(tmp_path, monkeypatch):
    monkeypatch.setattr(assistant_tools, "_HOME", tmp_path)

    result = assistant_tools.run(
        "create_docx",
        {
            "title": "Cyber Security",
            "content": (
                "# Introduction\n"
                "This is a short guide.\n"
                "- Use strong passwords\n"
                "- Enable multi-factor login\n"
            ),
            "filename": "Cyber Security",
            "folder": "Documents/Guides",
        },
        "write a document about cyber security and save it",
    )

    path = tmp_path / "Documents" / "Guides" / "Cyber Security.docx"
    assert "Created Word document" in str(result)
    assert path.is_file()
    with zipfile.ZipFile(path) as package:
        assert "word/document.xml" in package.namelist()
        assert "[Content_Types].xml" in package.namelist()
    text = _docx_text(path)
    assert "Cyber Security" in text
    assert "This is a short guide." in text
    assert "Use strong passwords" in text


def test_create_docx_asks_before_replacing_file(tmp_path, monkeypatch):
    monkeypatch.setattr(assistant_tools, "_HOME", tmp_path)
    target = tmp_path / "Documents" / "Report.docx"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"old")

    pending = assistant_tools.run(
        "create_docx",
        {
            "title": "New Report",
            "content": "new body",
            "filename": "Report",
            "folder": "Documents",
        },
        "write Report",
    )
    assert isinstance(pending, dict)
    assert pending["action"] == "create_docx"
    assert "already exists" in pending["confirm"]
    assert target.read_bytes() == b"old"

    result = assistant_tools.execute(pending["action"], pending["args"])
    assert "Created Word document" in result
    assert "new body" in _docx_text(target)


def test_create_docx_uses_requested_filename_when_model_omits_it(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(assistant_tools, "_HOME", tmp_path)
    said = "Create a document and save it with filename exactly Cyber Security.docx"
    args = {
        "title": "Cyber Security Basics",
        "content": "body text",
        "folder": "Documents/Guides",
    }
    first = assistant_tools.run("create_docx", args, said)
    assert "Created Word document" in str(first)
    target = tmp_path / "Documents" / "Guides" / "Cyber Security.docx"
    assert target.is_file()
    assert "body text" in _docx_text(target)

    second = assistant_tools.run("create_docx", args, said)
    assert "already created" in str(second)
    assert not isinstance(second, dict)


def test_write_file_and_read_document(tmp_path, monkeypatch):
    monkeypatch.setattr(assistant_tools, "_HOME", tmp_path)

    saved = assistant_tools.run(
        "write_file",
        {"filename": "notes.txt", "content": "hello local file", "folder": "Desktop"},
        "save code or notes",
    )
    path = tmp_path / "Desktop" / "notes.txt"
    assert "Saved" in str(saved)
    assert path.read_text() == "hello local file"

    assistant_tools._LAST_FILES[:] = [path]
    read = assistant_tools.run("read_document", {"number": 1}, "read it")
    assert read["data"]["text"] == "hello local file"


def test_find_and_read_new_downloaded_docx(tmp_path, monkeypatch):
    monkeypatch.setattr(assistant_tools, "_HOME", tmp_path)
    downloads = tmp_path / "Downloads"
    downloads.mkdir()
    path = downloads / "Security Review.docx"
    assistant_tools._write_docx_file(
        path, "Security Review", "The report finds two open ports."
    )

    found = assistant_tools.run(
        "find_files", {"folder": "Downloads", "kind": "docx"}, "review downloads"
    )
    assert found["data"][0]["file"] == "Downloads/Security Review.docx"

    read = assistant_tools.run("read_document", {"number": 1}, "review downloads")
    assert "two open ports" in read["data"]["text"]


def test_organize_files_previews_then_moves_by_category(tmp_path, monkeypatch):
    monkeypatch.setattr(assistant_tools, "_HOME", tmp_path)
    base = tmp_path / "Downloads" / "To Sort"
    base.mkdir(parents=True)
    for name in ("a.pdf", "b.docx", "c.jpg", "d.zip", "e.py", "misc.xyz"):
        (base / name).write_text(name)
    (base / ".hidden").write_text("skip")
    (base / "secret_password.txt").write_text("skip")

    pending = assistant_tools.run(
        "organize_files", {"folder": "Downloads/To Sort"}, "organise my files"
    )
    assert isinstance(pending, dict)
    assert pending["action"] == "organize_files"
    assert pending["confirm"].count("files") >= 1
    assert (base / "a.pdf").exists()

    result = assistant_tools.execute(pending["action"], pending["args"])
    assert "Organized 6 files" in result
    assert (base / "Documents" / "a.pdf").exists()
    assert (base / "Documents" / "b.docx").exists()
    assert (base / "Images" / "c.jpg").exists()
    assert (base / "Archives" / "d.zip").exists()
    assert (base / "Code" / "e.py").exists()
    assert (base / "Other" / "misc.xyz").exists()
    assert (base / ".hidden").exists()
    assert (base / "secret_password.txt").exists()


def test_file_tools_stay_inside_home(tmp_path, monkeypatch):
    monkeypatch.setattr(assistant_tools, "_HOME", tmp_path)
    outside = tmp_path.parent / "outside-ultron-test"

    result = assistant_tools.run(
        "create_docx",
        {"title": "Bad", "content": "x", "folder": str(outside)},
        "write outside",
    )
    assert "inside your home folder" in str(result)
    assert not (outside / "Bad.docx").exists()

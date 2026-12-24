"""Ultron file tools: real Word documents, document reading, and folder sorting."""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest
from docx import Document

from ultron.server import assistant_tools


def _docx_text(path: Path) -> str:
    doc = Document(str(path))
    return "\n".join(p.text for p in doc.paragraphs)


def _write_simple_pdf(path: Path, text: str) -> None:
    """Write a small valid one-page PDF with a single text line."""
    safe = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    content = f"BT /F1 18 Tf 72 720 Td ({safe}) Tj ET".encode("latin-1")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>"
        ),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        f"<< /Length {len(content)} >>\nstream\n".encode()
        + content
        + b"\nendstream",
    ]
    parts = [b"%PDF-1.4\n", b"%\xe2\xe3\xcf\xd3\n"]
    offsets = [0]
    for number, body in enumerate(objects, start=1):
        offsets.append(sum(len(part) for part in parts))
        parts.append(f"{number} 0 obj\n".encode() + body + b"\nendobj\n")
    xref_at = sum(len(part) for part in parts)
    xref = ["xref", f"0 {len(objects) + 1}", "0000000000 65535 f "]
    xref.extend(f"{offset:010d} 00000 n " for offset in offsets[1:])
    parts.append(
        ("\n".join(xref) + f"\ntrailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n")
        .encode()
        + f"startxref\n{xref_at}\n%%EOF\n".encode()
    )
    path.write_bytes(b"".join(parts))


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


def test_find_and_read_new_downloaded_pdf(tmp_path, monkeypatch):
    monkeypatch.setattr(assistant_tools, "_HOME", tmp_path)
    downloads = tmp_path / "Downloads"
    downloads.mkdir()
    path = downloads / "Report.pdf"
    _write_simple_pdf(path, "Review code: PDF-TEST-1234")

    found = assistant_tools.run(
        "find_files", {"folder": "Downloads", "kind": "pdf"}, "review downloads"
    )
    assert found["data"][0]["file"] == "Downloads/Report.pdf"

    read = assistant_tools.run("read_document", {"number": 1}, "review downloads")
    text = read["data"]["text"]
    assert "[PDF, 1 pages]" in text
    assert "PDF-TEST-1234" in text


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


def test_file_tools_refuse_symlinks(tmp_path, monkeypatch):
    monkeypatch.setattr(assistant_tools, "_HOME", tmp_path)
    docs = tmp_path / "Documents"
    docs.mkdir()
    real = docs / "real.txt"
    real.write_text("keep this")
    link = docs / "link.txt"
    try:
        link.symlink_to("real.txt")
    except OSError:
        pytest.skip("symlinks are not available on this system")

    write = assistant_tools.run(
        "write_file",
        {"filename": "link.txt", "content": "replace", "folder": "Documents"},
        "write link.txt",
    )
    assert "link" in str(write).lower()
    assert real.read_text() == "keep this"

    real_doc = docs / "Real.docx"
    real_doc.write_bytes(b"keep doc")
    doc_link = docs / "Link.docx"
    doc_link.symlink_to("Real.docx")
    created = assistant_tools.run(
        "create_docx",
        {
            "title": "Link",
            "content": "replace",
            "filename": "Link.docx",
            "folder": "Documents",
        },
        "create Link.docx",
    )
    assert "link" in str(created).lower()
    assert real_doc.read_bytes() == b"keep doc"

    assistant_tools._LAST_FILES[:] = [link]
    read = assistant_tools.run("read_document", {"number": 1}, "read link.txt")
    assert "link" in str(read).lower()
    assert "keep this" not in str(read)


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

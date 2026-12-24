"""Ultron file tools: real Word documents, document reading, and folder sorting."""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest
from docx import Document

from ultron.server import assistant_tools


@pytest.fixture(autouse=True)
def _isolated_undo(tmp_path, monkeypatch):
    monkeypatch.setattr(assistant_tools, "_UNDO_FILE", tmp_path / "file_undo.json")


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

    undone = assistant_tools.run("undo_file_action", {}, "undo")
    assert "restored 6 file(s)" in str(undone)
    assert (base / "a.pdf").exists()
    assert (base / "misc.xyz").exists()
    assert not (base / "Documents" / "a.pdf").exists()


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


def test_create_pdf_and_read_it(tmp_path, monkeypatch):
    monkeypatch.setattr(assistant_tools, "_HOME", tmp_path)
    result = assistant_tools.run(
        "create_pdf",
        {
            "title": "Test Report",
            "content": "# Summary\nHello PDF world\n- point one",
            "filename": "Report.pdf",
            "folder": "Downloads",
        },
        "save Report.pdf",
    )
    assert "Created PDF" in str(result)
    path = tmp_path / "Downloads" / "Report.pdf"
    assert path.is_file()
    assert path.read_bytes().startswith(b"%PDF")
    found = assistant_tools.run(
        "find_files", {"folder": "Downloads", "kind": "pdf"}, "review"
    )
    assert found["data"][0]["file"] == "Downloads/Report.pdf"
    read = assistant_tools.run("read_document", {"number": 1}, "review")
    text = read["data"]["text"]
    assert "Summary" in text
    assert "Hello PDF world" in text
    assert "point one" in text


def test_create_xlsx_and_read_it(tmp_path, monkeypatch):
    from openpyxl import load_workbook

    monkeypatch.setattr(assistant_tools, "_HOME", tmp_path)
    result = assistant_tools.run(
        "create_xlsx",
        {
            "filename": "Scores.xlsx",
            "folder": "Downloads",
            "title": "Scores",
            "content": "Name,Score\nAlice,10\nBob,20\n",
        },
        "save Scores.xlsx",
    )
    assert "Created Excel spreadsheet" in str(result)
    path = tmp_path / "Downloads" / "Scores.xlsx"
    wb = load_workbook(str(path))
    try:
        assert wb.sheetnames == ["Scores"]
        assert wb["Scores"]["A2"].value == "Alice"
        assert wb["Scores"]["B3"].value == "20"
    finally:
        wb.close()
    found = assistant_tools.run(
        "find_files", {"folder": "Downloads", "kind": "xlsx"}, "review"
    )
    assert found["data"][0]["file"] == "Downloads/Scores.xlsx"
    read = assistant_tools.run("read_document", {"number": 1}, "review")
    text = read["data"]["text"]
    assert "[Sheet: Scores]" in text
    assert "Alice | 10" in text


def test_create_pptx_and_read_it(tmp_path, monkeypatch):
    from pptx import Presentation

    monkeypatch.setattr(assistant_tools, "_HOME", tmp_path)
    result = assistant_tools.run(
        "create_pptx",
        {
            "title": "Quarterly Plan",
            "content": "# Goals\n- Grow sales\n- Hire team\n# Next Steps\n- Launch",
            "filename": "Plan.pptx",
            "folder": "Downloads",
        },
        "save Plan.pptx",
    )
    assert "Created PowerPoint presentation" in str(result)
    path = tmp_path / "Downloads" / "Plan.pptx"
    assert len(Presentation(str(path)).slides) == 3
    found = assistant_tools.run(
        "find_files", {"folder": "Downloads", "kind": "pptx"}, "review"
    )
    assert found["data"][0]["file"] == "Downloads/Plan.pptx"
    read = assistant_tools.run("read_document", {"number": 1}, "review")
    text = read["data"]["text"]
    assert "Goals" in text
    assert "Grow sales" in text
    assert "Next Steps" in text


def test_edit_rename_delete_and_undo(tmp_path, monkeypatch):
    monkeypatch.setattr(assistant_tools, "_HOME", tmp_path)
    docs = tmp_path / "Documents"
    docs.mkdir()
    path = docs / "notes.txt"
    path.write_text("hello world", encoding="utf-8")

    pending = assistant_tools.run(
        "edit_file",
        {
            "filename": "notes.txt",
            "folder": "Documents",
            "action": "replace",
            "find": "world",
            "content": "Ultron",
        },
        "edit notes.txt",
    )
    assert pending["action"] == "edit_file"
    result = assistant_tools.execute(pending["action"], pending["args"])
    assert "Updated notes.txt" in result
    assert path.read_text(encoding="utf-8") == "hello Ultron"

    pending = assistant_tools.run(
        "edit_file",
        {
            "filename": "notes.txt",
            "folder": "Documents",
            "action": "append",
            "content": "line two",
        },
        "add line two",
    )
    assistant_tools.execute(pending["action"], pending["args"])
    assert path.read_text(encoding="utf-8") == "hello Ultron\nline two"

    pending = assistant_tools.run(
        "rename_file",
        {
            "filename": "notes.txt",
            "folder": "Documents",
            "new_name": "renamed.txt",
        },
        "rename notes.txt",
    )
    result = assistant_tools.execute(pending["action"], pending["args"])
    assert "Renamed" in result
    renamed = docs / "renamed.txt"
    assert renamed.is_file() and not path.exists()

    undo = assistant_tools.run("undo_file_action", {}, "undo")
    assert "restored 1 file" in str(undo)
    assert path.is_file() and not renamed.exists()

    pending = assistant_tools.run(
        "delete_file", {"filename": "notes.txt", "folder": "Documents"}, "delete it"
    )
    result = assistant_tools.execute(pending["action"], pending["args"])
    assert "Trash" in result
    assert not path.exists()

    undo = assistant_tools.run("undo_file_action", {}, "undo")
    assert "restored 1 file" in str(undo)
    assert path.is_file()
    assert "hello Ultron" in path.read_text(encoding="utf-8")


def test_search_review_and_compare_documents(tmp_path, monkeypatch):
    monkeypatch.setattr(assistant_tools, "_HOME", tmp_path)
    downloads = tmp_path / "Downloads"
    downloads.mkdir()
    first = downloads / "alpha.txt"
    second = downloads / "beta.txt"
    first.write_text("Project alpha budget is 500 dollars", encoding="utf-8")
    second.write_text("Project beta launch is Friday", encoding="utf-8")

    search = assistant_tools.run(
        "search_documents", {"query": "budget", "folder": "Downloads"}, "review"
    )
    matches = search["data"]["matches"]
    assert matches[0]["file"] == "Downloads/alpha.txt"
    assert "budget" in matches[0]["snippet"].lower()

    review = assistant_tools.run(
        "review_downloads", {"folder": "Downloads"}, "review"
    )
    files = {doc["file"] for doc in review["data"]["documents"]}
    assert {"Downloads/alpha.txt", "Downloads/beta.txt"} <= files

    assistant_tools._LAST_FILES[:] = [first, second]
    compared = assistant_tools.run(
        "compare_documents", {"first": 1, "second": 2}, "compare"
    )
    docs = compared["data"]["documents"]
    assert "Project alpha budget" in docs[0]["text"]
    assert "Friday" in docs[1]["text"]


def test_read_image_uses_ocr(tmp_path, monkeypatch):
    monkeypatch.setattr(assistant_tools, "_HOME", tmp_path)
    downloads = tmp_path / "Downloads"
    downloads.mkdir()
    (downloads / "scan.png").write_bytes(b"not a real image")
    monkeypatch.setattr(
        assistant_tools, "_ocr_image_file", lambda path: "Scanned words 123"
    )
    found = assistant_tools.run(
        "find_files", {"folder": "Downloads", "kind": "png"}, "review"
    )
    assert found["data"][0]["file"] == "Downloads/scan.png"
    read = assistant_tools.run("read_document", {"number": 1}, "review")
    assert "Scanned words 123" in read["data"]["text"]


def test_read_scanned_pdf_falls_back_to_ocr(tmp_path, monkeypatch):
    monkeypatch.setattr(assistant_tools, "_HOME", tmp_path)
    downloads = tmp_path / "Downloads"
    downloads.mkdir()
    _write_simple_pdf(downloads / "scan.pdf", "")
    monkeypatch.setattr(assistant_tools, "_MAC", True)
    monkeypatch.setattr(
        assistant_tools, "_ocr_pdf_file", lambda path, max_chars: "OCR page words"
    )
    assistant_tools.run(
        "find_files", {"folder": "Downloads", "kind": "pdf"}, "review"
    )
    read = assistant_tools.run("read_document", {"number": 1}, "review")
    text = read["data"]["text"]
    assert "OCR" in text
    assert "OCR page words" in text


def test_windows_ocr_uses_powershell(tmp_path, monkeypatch):
    import base64

    class _Result:
        returncode = 0
        stderr = ""
        stdout = "Windows OCR text\n"

    path = tmp_path / "scan.png"
    path.write_bytes(b"not a real image")
    calls = {}

    def fake_run(cmd, **kwargs):
        calls["cmd"] = cmd
        return _Result()

    monkeypatch.setattr(assistant_tools, "_WIN", True)
    monkeypatch.setattr(assistant_tools, "_MAC", False)
    monkeypatch.setattr(assistant_tools.subprocess, "run", fake_run)

    result = assistant_tools._ocr_image_file(path)
    assert result == "Windows OCR text"
    cmd = calls["cmd"]
    assert cmd[0] == "powershell"
    index = cmd.index("-EncodedCommand")
    script = base64.b64decode(cmd[index + 1]).decode("utf-16-le")
    assert "Windows.Media.Ocr.OcrEngine" in script
    assert str(path.resolve()) in script


def test_windows_trash_and_undo(tmp_path, monkeypatch):
    monkeypatch.setattr(assistant_tools, "_HOME", tmp_path)
    monkeypatch.setattr(assistant_tools, "_MAC", False)
    monkeypatch.setattr(assistant_tools, "_WIN", True)
    monkeypatch.setattr(assistant_tools.sys, "platform", "win32")
    docs = tmp_path / "Documents"
    docs.mkdir()
    path = docs / "note.txt"
    path.write_text("windows note", encoding="utf-8")

    pending = assistant_tools.run(
        "delete_file", {"filename": "note.txt", "folder": "Documents"}, "delete it"
    )
    result = assistant_tools.execute(pending["action"], pending["args"])
    assert "Trash" in result
    assert not path.exists()
    trashed = list((tmp_path / "trash").iterdir())
    assert len(trashed) == 1
    assert trashed[0].read_text(encoding="utf-8") == "windows note"

    undo = assistant_tools.run("undo_file_action", {}, "undo")
    assert "restored 1 file" in str(undo)
    assert path.read_text(encoding="utf-8") == "windows note"


def test_clean_filename_handles_windows_reserved_names():
    assert assistant_tools._clean_filename("CON") == "_CON"
    assert assistant_tools._clean_filename("nul", ".txt") == "_nul.txt"

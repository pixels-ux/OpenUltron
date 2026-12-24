"""Gmail draft and send flow with safe file attachments."""

from __future__ import annotations

from pathlib import Path

from ultron.server import ultron_brain


class _FakeSMTP:
    sent: list[object] = []

    def __init__(self, *_args, **_kwargs):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def login(self, _user, _password):
        pass

    def send_message(self, message):
        _FakeSMTP.sent.append(message)


def test_resolve_attachments_checks_safety(tmp_path):
    docs = tmp_path / "Documents"
    docs.mkdir()
    report = docs / "Report.pdf"
    report.write_bytes(b"pdf-data")
    secret = docs / "password.txt"
    secret.write_text("hidden")
    appdata = tmp_path / "AppData"
    appdata.mkdir()
    (appdata / "data.txt").write_text("hidden")
    outside = tmp_path.parent / "outside-mail-test.txt"
    outside.write_text("outside")
    link = docs / "link.pdf"
    try:
        link.symlink_to("Report.pdf")
    except OSError:
        link = None

    paths, err = ultron_brain._resolve_attachments(["Documents/Report.pdf"], tmp_path)
    assert err is None
    assert paths == [report.resolve()]

    for bad in (
        ["../outside-mail-test.txt"],
        [str(outside)],
        ["Documents/password.txt"],
        ["Documents/missing.pdf"],
        ["AppData/data.txt"],
    ):
        paths, err = ultron_brain._resolve_attachments(bad, tmp_path)
        assert err is not None
        assert paths == []
    if link is not None:
        paths, err = ultron_brain._resolve_attachments(
            ["Documents/link.pdf"], tmp_path
        )
        assert err is not None
        assert paths == []
    outside.unlink(missing_ok=True)


def test_send_email_adds_attachment(tmp_path, monkeypatch):
    attachment = tmp_path / "Report.txt"
    attachment.write_text("report body", encoding="utf-8")
    _FakeSMTP.sent = []
    monkeypatch.setattr(ultron_brain, "_creds", lambda: ("me@example.org", "app-pass"))
    monkeypatch.setattr(ultron_brain.smtplib, "SMTP_SSL", _FakeSMTP)

    ultron_brain.send_email(
        "friend@company.org",
        "Report",
        "See attached.",
        [str(attachment)],
    )

    assert len(_FakeSMTP.sent) == 1
    message = _FakeSMTP.sent[0]
    assert message["To"] == "friend@company.org"
    assert message.get_body(preferencelist=("plain",)).get_content().strip() == (
        "See attached."
    )
    parts = list(message.iter_attachments())
    assert len(parts) == 1
    assert parts[0].get_filename() == "Report.txt"
    assert parts[0].get_content().strip() == "report body"


def test_draft_email_holds_attachment_until_yes(tmp_path, monkeypatch):
    docs = tmp_path / "Documents"
    docs.mkdir()
    report = docs / "Plan.pdf"
    report.write_bytes(b"plan data")
    _FakeSMTP.sent = []
    ultron_brain._DRAFTS.clear()
    monkeypatch.setattr(ultron_brain, "_creds", lambda: ("me@example.org", "app-pass"))
    monkeypatch.setattr(ultron_brain.smtplib, "SMTP_SSL", _FakeSMTP)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))

    try:
        result = ultron_brain._run_tool_raw(
            "mail-test",
            "draft_email",
            {
                "to": "friend@company.org",
                "subject": "Plan",
                "body": "Please review the plan.",
                "attachments": ["Documents/Plan.pdf"],
            },
            "send the plan to friend@company.org",
        )
        assert "Draft saved with 1 attachment" in result
        draft = ultron_brain._DRAFTS["mail-test"]
        assert draft["attachments"] == [str(report.resolve())]
        assert _FakeSMTP.sent == []

        announcement = ultron_brain._announce(draft)
        assert "Plan.pdf" in announcement
        reply = ultron_brain._approved("mail-test", draft, "send")
        assert "with 1 attachment" in str(reply)
        assert len(_FakeSMTP.sent) == 1
        assert [p.get_filename() for p in _FakeSMTP.sent[0].iter_attachments()] == [
            "Plan.pdf"
        ]
    finally:
        ultron_brain._DRAFTS.clear()

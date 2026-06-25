"""Tests for ops.py send subcommand."""
import base64
from email import message_from_bytes

import pytest

from ops import cmd_send, build_message, OpsError


def _decode_raw(raw_b64: str):
    """Decode URL-safe base64 raw message; tolerate missing padding."""
    pad = (-len(raw_b64)) % 4
    raw_bytes = base64.urlsafe_b64decode(raw_b64.encode() + b"=" * pad)
    return message_from_bytes(raw_bytes)


def test_build_message_minimal():
    msg = build_message(
        from_addr="you@example.com",
        to="teammate@example.com",
        subject="hi",
        body="hello teammate",
    )
    # From may include display name; check email is present
    assert "you@example.com" in msg["From"]
    assert msg["To"] == "teammate@example.com"
    assert msg["Subject"] == "hi"
    assert msg.get_content().strip() == "hello teammate"


def test_build_message_with_reply_headers():
    msg = build_message(
        from_addr="you@example.com",
        to="teammate@example.com",
        subject="Re: hi",
        body="ack",
        in_reply_to="<orig@mail.gmail.com>",
    )
    assert msg["In-Reply-To"] == "<orig@mail.gmail.com>"
    assert msg["References"] == "<orig@mail.gmail.com>"


def test_build_message_with_attachment(tmp_path):
    pdf = tmp_path / "S2-report.pdf"
    pdf.write_bytes(b"%PDF-1.4 fake pdf bytes")
    msg = build_message(
        from_addr="you@example.com",
        to="client@partner.example",
        subject="S2 週報",
        body="附上本週報告。",
        attachments=[str(pdf)],
    )
    assert msg.is_multipart(), "message with attachment must be multipart"
    atts = list(msg.iter_attachments())
    assert len(atts) == 1
    assert atts[0].get_filename() == "S2-report.pdf"
    assert atts[0].get_content_type() == "application/pdf"
    assert atts[0].get_payload(decode=True) == b"%PDF-1.4 fake pdf bytes"
    # body still intact alongside the attachment
    assert "附上本週報告" in msg.get_body(preferencelist=("plain",)).get_content()


def test_build_message_missing_attachment_raises(tmp_path):
    with pytest.raises(OpsError) as e:
        build_message(
            from_addr="you@example.com", to="x@y.com",
            subject="s", body="b", attachments=[str(tmp_path / "nope.pdf")],
        )
    assert e.value.exit_code == 3


def test_cmd_send_to_team_name_resolves(fake_service, monkeypatch):
    monkeypatch.setattr("ops.build_service",
                          lambda account, interactive=True: fake_service)
    monkeypatch.setenv("OPS_TEST_GIT_EMAIL", "you@example.com")

    class Args:
        account = None
        to = "teammate"
        subject = "test"
        body = "hi"
        reply_to_thread = None
        in_reply_to = None
    cmd_send(Args())

    assert len(fake_service.sent_log) == 1
    raw = _decode_raw(fake_service.sent_log[0]["raw"])
    assert raw["To"] == "teammate@example.com"
    assert raw["Subject"] == "test"


def test_cmd_send_label_optin_applies_to_sent_message_specifically(fake_service, monkeypatch):
    """--label ops 顯式帶上時,label 貼到指定 sent message(spec §3.3 rule 3:opt-in)。"""
    monkeypatch.setattr("ops.build_service",
                          lambda account, interactive=True: fake_service)
    monkeypatch.setenv("OPS_TEST_GIT_EMAIL", "you@example.com")

    class Args:
        account = None
        to = "teammate"
        subject = "x"
        body = "y"
        reply_to_thread = None
        in_reply_to = None
        label = "ops"
    cmd_send(Args())

    sent_id = fake_service.sent_log[-1]["id"]
    ops_label_id = fake_service.labels_db["ops"]
    assert ops_label_id in fake_service.messages_db[sent_id]["labelIds"]
    target_modifies = [m for m in fake_service.modify_log if m["id"] == sent_id]
    assert len(target_modifies) == 1
    assert ops_label_id in target_modifies[0]["add"]


def test_cmd_send_with_reply_to_thread(fake_service, monkeypatch):
    monkeypatch.setattr("ops.build_service",
                          lambda account, interactive=True: fake_service)
    monkeypatch.setenv("OPS_TEST_GIT_EMAIL", "you@example.com")

    class Args:
        account = None
        to = "teammate"
        subject = "Re: x"
        body = "ack"
        reply_to_thread = "thread99"
        in_reply_to = "<orig@mail.gmail.com>"
    cmd_send(Args())

    sent = fake_service.sent_log[0]
    assert sent["threadId"] == "thread99"
    raw = _decode_raw(sent["raw"])
    assert raw["In-Reply-To"] == "<orig@mail.gmail.com>"
    assert raw["References"] == "<orig@mail.gmail.com>"


def test_cmd_send_default_subject_when_missing(fake_service, monkeypatch):
    monkeypatch.setattr("ops.build_service",
                          lambda account, interactive=True: fake_service)
    monkeypatch.setenv("OPS_TEST_GIT_EMAIL", "you@example.com")

    class Args:
        account = None
        to = "teammate"
        subject = None
        body = "hi"
        reply_to_thread = None
        in_reply_to = None
    cmd_send(Args())
    raw = _decode_raw(fake_service.sent_log[0]["raw"])
    assert raw["Subject"] == "(no subject)"


def test_cmd_send_includes_display_name_in_from(fake_service, monkeypatch):
    monkeypatch.setattr("ops.build_service",
                          lambda account, interactive=True: fake_service)
    monkeypatch.setenv("OPS_TEST_GIT_EMAIL", "you@example.com")

    class Args:
        account = None
        to = "teammate"
        subject = "x"
        body = "y"
        reply_to_thread = None
        in_reply_to = None
    cmd_send(Args())
    raw = _decode_raw(fake_service.sent_log[0]["raw"])
    assert "You" in raw["From"]
    assert "you@example.com" in raw["From"]


def test_cmd_send_body_file_read(fake_service, monkeypatch, tmp_path):
    monkeypatch.setattr("ops.build_service",
                          lambda account, interactive=True: fake_service)
    monkeypatch.setenv("OPS_TEST_GIT_EMAIL", "you@example.com")
    bf = tmp_path / "body.txt"
    bf.write_text("本週報告內文，多行。\n第二行。", encoding="utf-8")

    class Args:
        account = None
        to = "teammate"
        subject = "週報"
        body = None
        body_file = str(bf)
        reply_to_thread = None
        in_reply_to = None
    cmd_send(Args())
    raw = _decode_raw(fake_service.sent_log[0]["raw"])
    assert "第二行" in raw.get_payload(decode=True).decode("utf-8")


def test_cmd_send_no_body_raises(fake_service, monkeypatch):
    monkeypatch.setattr("ops.build_service",
                          lambda account, interactive=True: fake_service)
    monkeypatch.setenv("OPS_TEST_GIT_EMAIL", "you@example.com")

    class Args:
        account = None
        to = "teammate"
        subject = "x"
        body = None
        body_file = None
        reply_to_thread = None
        in_reply_to = None
    with pytest.raises(OpsError):
        cmd_send(Args())


def test_cmd_send_unknown_recipient_raises(fake_service, monkeypatch):
    monkeypatch.setattr("ops.build_service",
                          lambda account, interactive=True: fake_service)
    monkeypatch.setenv("OPS_TEST_GIT_EMAIL", "you@example.com")

    class Args:
        account = None
        to = "bob"
        subject = "x"
        body = "y"
        reply_to_thread = None
        in_reply_to = None
    with pytest.raises(OpsError) as e:
        cmd_send(Args())
    assert e.value.exit_code == 4


def test_cmd_send_no_label_by_default(fake_service, monkeypatch):
    """不帶 --label 的通用寄信:乾淨送出、零 label modify call(spec §3.3 rule 3)。"""
    monkeypatch.setattr("ops.build_service",
                          lambda account, interactive=True: fake_service)
    monkeypatch.setenv("OPS_TEST_GIT_EMAIL", "you@example.com")

    class Args:
        account = None
        to = "teammate"
        subject = "hi"
        body = "generic mail"
        reply_to_thread = None
        in_reply_to = None
    cmd_send(Args())

    assert len(fake_service.sent_log) == 1
    assert fake_service.modify_log == []

"""Tests for ops.py check subcommand."""
import json

import pytest

from ops import cmd_check


def _setup(fake_service, monkeypatch):
    monkeypatch.setattr("ops.build_service",
                          lambda account, interactive=True: fake_service)
    monkeypatch.setenv("OPS_TEST_GIT_EMAIL", "you@example.com")
    fake_service.labels_db["ops"] = "Label_ops"


def test_check_returns_empty_when_no_unread(fake_service, capsys, monkeypatch):
    _setup(fake_service, monkeypatch)
    class Args:
        account = None
    cmd_check(Args())
    assert capsys.readouterr().out.strip() == "[]"


def test_check_returns_ops_unread_from_team(fake_service, capsys, monkeypatch):
    _setup(fake_service, monkeypatch)
    fake_service.inject_inbox_message(
        from_addr="teammate@example.com",
        subject="Dek 進度", body_text="hello", labels=["ops"],
    )
    class Args:
        account = None
    cmd_check(Args())
    data = json.loads(capsys.readouterr().out.strip())
    assert len(data) == 1
    item = data[0]
    assert item["from"] == "teammate@example.com"
    assert item["subject"] == "Dek 進度"
    assert item["body"] == "hello"
    for k in ["id", "thread_id", "message_id", "date"]:
        assert k in item


def test_check_excludes_already_read(fake_service, capsys, monkeypatch):
    _setup(fake_service, monkeypatch)
    mid = fake_service.inject_inbox_message(
        from_addr="teammate@example.com",
        subject="read me", body_text="x", labels=["ops"],
    )
    fake_service.users().messages().modify(
        userId="me", id=mid, body={"removeLabelIds": ["UNREAD"]}
    ).execute()
    class Args:
        account = None
    cmd_check(Args())
    assert capsys.readouterr().out.strip() == "[]"


def test_check_excludes_self_sender(fake_service, capsys, monkeypatch):
    """Regression test for -from:me filter (Fake-supported)."""
    _setup(fake_service, monkeypatch)
    fake_service.inject_inbox_message(
        from_addr="you@example.com",  # self
        subject="self echo", body_text="x", labels=["ops"],
    )
    fake_service.inject_inbox_message(
        from_addr="teammate@example.com",
        subject="real", body_text="y", labels=["ops"],
    )
    class Args:
        account = None
    cmd_check(Args())
    data = json.loads(capsys.readouterr().out.strip())
    assert len(data) == 1
    assert data[0]["from"] == "teammate@example.com"


def test_check_extracts_multipart_body(fake_service, capsys, monkeypatch):
    """Gmail web composes multipart/alternative — body lives in parts[0]."""
    _setup(fake_service, monkeypatch)
    fake_service.inject_inbox_message(
        from_addr="teammate@example.com",
        subject="from web",
        body_text="multipart content",
        labels=["ops"],
        multipart=True,
    )
    class Args:
        account = None
    cmd_check(Args())
    data = json.loads(capsys.readouterr().out.strip())
    assert len(data) == 1
    assert data[0]["body"] == "multipart content"


def test_extract_body_data_handles_null_body():
    """CRIT-2: Gmail can return body:null on forwarded mail. Must not crash."""
    from ops import _extract_body_data
    assert _extract_body_data({"body": None, "parts": []}) == ""
    assert _extract_body_data({"body": None, "parts": None}) == ""
    assert _extract_body_data({"body": None}) == ""
    assert _extract_body_data(None) == ""
    assert _extract_body_data({}) == ""


def test_extract_body_data_prefers_text_plain_over_html_at_same_level():
    """CRIT-A regression: Gmail web may emit parts in HTML-first order.

    Naive recursion would return HTML bytes (rendered as raw markup in Claude).
    Must prefer text/plain at each level regardless of parts order.
    """
    import base64
    from ops import _extract_body_data

    plain_b64 = base64.urlsafe_b64encode(b"plain body").decode().rstrip("=")
    html_b64 = base64.urlsafe_b64encode(b"<p>html body</p>").decode().rstrip("=")

    payload_html_first = {
        "mimeType": "multipart/alternative",
        "body": {},
        "parts": [
            {"mimeType": "text/html", "body": {"data": html_b64}},
            {"mimeType": "text/plain", "body": {"data": plain_b64}},
        ],
    }
    assert _extract_body_data(payload_html_first) == plain_b64

    # I-1: also assert plain-first ordering returns same (don't rely on Fake's
    # deterministic order to coincidentally cover this — explicit test).
    payload_plain_first = {
        "mimeType": "multipart/alternative",
        "body": {},
        "parts": [
            {"mimeType": "text/plain", "body": {"data": plain_b64}},
            {"mimeType": "text/html", "body": {"data": html_b64}},
        ],
    }
    assert _extract_body_data(payload_plain_first) == plain_b64

    # Also verify nested multipart: outer multipart/mixed wraps inner multipart/alternative
    payload_nested = {
        "mimeType": "multipart/mixed",
        "body": {},
        "parts": [
            {"mimeType": "application/octet-stream", "body": {}},
            {
                "mimeType": "multipart/alternative",
                "body": {},
                "parts": [
                    {"mimeType": "text/html", "body": {"data": html_b64}},
                    {"mimeType": "text/plain", "body": {"data": plain_b64}},
                ],
            },
        ],
    }
    assert _extract_body_data(payload_nested) == plain_b64


def test_extract_body_data_empty_text_plain_wins_over_populated_html():
    """I-2 policy: explicit text/plain (even empty) wins over text/html.

    Rationale: ops use case = team text messages. If sender chose text/plain
    part, surface its body (even empty) rather than fall back to HTML markup.
    """
    import base64
    from ops import _extract_body_data

    html_b64 = base64.urlsafe_b64encode(b"<p>html body</p>").decode().rstrip("=")
    payload = {
        "mimeType": "multipart/alternative",
        "body": {},
        "parts": [
            {"mimeType": "text/plain", "body": {"data": ""}},  # empty plain
            {"mimeType": "text/html", "body": {"data": html_b64}},
        ],
    }
    # I-2: returns empty string (the empty plain), NOT the HTML
    assert _extract_body_data(payload) == ""


def test_cmd_check_calls_build_service_non_interactive(fake_service, monkeypatch):
    """CRIT-1 regression: cmd_check MUST pass interactive=False so background
    loop ticks never trigger browser OAuth flow when token is missing/expired.

    Previous bug: cmd_check called build_service(account) with default
    interactive=True, which would launch flow.run_local_server() and hijack
    the user's terminal mid-conversation. Fix: explicit interactive=False;
    SKILL.md handles the non-zero exit gracefully.
    """
    monkeypatch.setenv("OPS_TEST_GIT_EMAIL", "you@example.com")
    fake_service.labels_db["ops"] = "Label_ops"

    calls = []
    def _spy(account, interactive=True):
        calls.append({"account": account, "interactive": interactive})
        return fake_service
    monkeypatch.setattr("ops.build_service", _spy)

    class Args:
        account = None
    cmd_check(Args())

    assert len(calls) == 1
    assert calls[0]["interactive"] is False, \
        f"cmd_check must call build_service(interactive=False), got: {calls[0]}"

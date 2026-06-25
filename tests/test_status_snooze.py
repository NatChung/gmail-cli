"""Tests for status + snooze subcommands."""
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest

from ops import cmd_snooze, cmd_status, is_snoozed, _snooze_path, snooze_remaining_minutes


def test_snooze_writes_iso_file(isolated_config, capsys, monkeypatch):
    monkeypatch.setenv("OPS_TEST_GIT_EMAIL", "you@example.com")
    class Args:
        account = None
        minutes = 30
    cmd_snooze(Args())

    f = _snooze_path()
    assert f.exists()
    parsed = datetime.fromisoformat(f.read_text().strip())
    now = datetime.now(timezone.utc)
    assert now + timedelta(minutes=29) <= parsed <= now + timedelta(minutes=31)
    assert "snoozed" in capsys.readouterr().out.lower()


def test_is_snoozed_true_when_future(isolated_config):
    future = (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat()
    _snooze_path().write_text(future)
    assert is_snoozed() is True


def test_is_snoozed_false_when_past(isolated_config):
    past = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat()
    _snooze_path().write_text(past)
    assert is_snoozed() is False


def test_is_snoozed_false_when_no_file(isolated_config):
    assert is_snoozed() is False


def test_snooze_remaining_minutes(isolated_config):
    future = (datetime.now(timezone.utc) + timedelta(minutes=42)).isoformat()
    _snooze_path().write_text(future)
    assert 41 <= snooze_remaining_minutes() <= 42


def test_status_when_token_missing_does_not_trigger_oauth(isolated_config, capsys, monkeypatch):
    """C2 regression: status must short-circuit on missing token, not call build_service at all.

    CRIT-1 fix: previous version's monkeypatched sentinel was never invoked
    (cmd_status short-circuits before reaching build_service), so the assertion
    inside the sentinel could never fire — vacuous pass. Now use a spy that
    records calls; assert calls list stays empty.
    """
    monkeypatch.setenv("OPS_TEST_GIT_EMAIL", "you@example.com")
    calls = []
    def _spy(account, interactive=True):
        calls.append({"account": account, "interactive": interactive})
        from ops import OpsError, EXIT_AUTH_NEEDED
        raise OpsError("no token", EXIT_AUTH_NEEDED)
    monkeypatch.setattr("ops.build_service", _spy)

    class Args:
        account = None
    cmd_status(Args())

    # CRIT-1: real assertion — build_service must NOT have been called at all
    assert calls == [], f"cmd_status called build_service when token missing: {calls}"
    out = capsys.readouterr().out
    assert "MISSING" in out
    assert "auth" in out


def test_status_prints_oneliner_with_unread_count(isolated_config, fake_service, capsys, monkeypatch):
    monkeypatch.setattr("ops.build_service",
                          lambda account, interactive=True: fake_service)
    monkeypatch.setenv("OPS_TEST_GIT_EMAIL", "you@example.com")
    # Fake token presence to bypass MISSING branch
    (isolated_config / "token-you@example.com.json").write_text("{}")
    fake_service.labels_db["ops"] = "Label_ops"
    fake_service.inject_inbox_message("teammate@example.com", "a", "1", labels=["ops"])
    fake_service.inject_inbox_message("teammate@example.com", "b", "2", labels=["ops"])

    class Args:
        account = None
    cmd_status(Args())

    out = capsys.readouterr().out
    assert "auth: OK" in out
    assert "unread: 2" in out
    assert "snoozed: no" in out

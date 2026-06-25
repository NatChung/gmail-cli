"""Tests for pure helpers in ops.py."""
import os
import stat

import pytest

from ops import (
    TEAM,
    resolve_recipient,
    get_default_account,
    chmod_secure,
    OpsError,
)


def test_resolve_recipient_by_name():
    assert resolve_recipient("teammate") == "teammate@example.com"
    assert resolve_recipient("you") == "you@example.com"
    assert resolve_recipient("colleague") == "colleague@example.com"


def test_resolve_recipient_passthrough_full_email():
    assert resolve_recipient("client@partner.example") == "client@partner.example"


def test_resolve_recipient_unknown_raises():
    with pytest.raises(OpsError) as e:
        resolve_recipient("bob")
    assert e.value.exit_code == 4


def test_get_default_account_uses_git(monkeypatch):
    monkeypatch.setenv("OPS_TEST_GIT_EMAIL", "you@example.com")
    assert get_default_account() == "you@example.com"


def test_get_default_account_unknown_raises(monkeypatch):
    monkeypatch.setenv("OPS_TEST_GIT_EMAIL", "stranger@example.com")
    with pytest.raises(OpsError) as e:
        get_default_account()
    assert e.value.exit_code == 6


def test_get_default_account_empty_raises(monkeypatch):
    monkeypatch.setenv("OPS_TEST_GIT_EMAIL", "")
    with pytest.raises(OpsError) as e:
        get_default_account()
    assert e.value.exit_code == 6


def test_chmod_secure_sets_600(tmp_path):
    f = tmp_path / "secret.json"
    f.write_text("{}")
    f.chmod(0o644)
    chmod_secure(f)
    mode = stat.S_IMODE(os.stat(f).st_mode)
    assert mode == 0o600

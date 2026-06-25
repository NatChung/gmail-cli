"""Tests for auth + label creation + token refresh failure."""
from unittest.mock import MagicMock, patch

import pytest

from ops import cmd_auth, get_or_create_label, build_service, OPS_LABEL, OpsError, EXIT_AUTH_NEEDED


def test_get_or_create_label_returns_existing_id(fake_service):
    fake_service.labels_db["ops"] = "Label_42"
    label_id = get_or_create_label(fake_service, "ops")
    assert label_id == "Label_42"


def test_get_or_create_label_creates_when_missing(fake_service):
    assert "ops" not in fake_service.labels_db
    label_id = get_or_create_label(fake_service, "ops")
    assert "ops" in fake_service.labels_db
    assert label_id == fake_service.labels_db["ops"]


def test_cmd_auth_creates_label_and_prints(fake_service, capsys, monkeypatch):
    monkeypatch.setattr("ops.build_service", lambda account, interactive=True: fake_service)
    monkeypatch.setenv("OPS_TEST_GIT_EMAIL", "you@example.com")

    class Args:
        account = None
    cmd_auth(Args())

    out = capsys.readouterr().out
    assert "authenticated" in out
    assert "ops" in out
    assert OPS_LABEL in fake_service.labels_db


def test_build_service_no_creds_raises(isolated_config):
    # isolated_config = tmp_path, no credentials.json present
    with pytest.raises(OpsError) as e:
        build_service("you@example.com")
    assert e.value.exit_code == 5  # EXIT_CREDS_MISSING


def test_build_service_interactive_false_no_token_raises_auth_needed(isolated_config):
    """When interactive=False and token missing, raise — DON'T open browser."""
    (isolated_config / "credentials.json").write_text("{}")
    with pytest.raises(OpsError) as e:
        build_service("you@example.com", interactive=False)
    assert e.value.exit_code == EXIT_AUTH_NEEDED


def test_build_service_refresh_failure_noninteractive_raises_auth_needed(isolated_config, monkeypatch):
    """Expired creds + refresh fails + interactive=False → EXIT_AUTH_NEEDED(loop 不可開 browser)。"""
    (isolated_config / "credentials.json").write_text("{}")
    (isolated_config / "token-you@example.com.json").write_text('{}')

    fake_creds = MagicMock()
    fake_creds.valid = False
    fake_creds.expired = True
    fake_creds.refresh_token = "rt"
    fake_creds.refresh.side_effect = Exception("network down")

    with patch("google.oauth2.credentials.Credentials.from_authorized_user_file",
               return_value=fake_creds):
        with pytest.raises(OpsError) as e:
            build_service("you@example.com", interactive=False)
    assert e.value.exit_code == EXIT_AUTH_NEEDED
    assert "refresh" in str(e.value).lower()


def test_build_service_refresh_failure_interactive_falls_back_to_browser(isolated_config, monkeypatch):
    """Revoked refresh token + interactive=True → fallback 到 browser OAuth、不可死循環。

    Regression: 2026-06-11 a personal account token 被 Google 撤銷後,`ops.py auth` 自己也
    raise「Re-run: ops.py auth」— auth 命令救不回壞 token。
    """
    (isolated_config / "credentials.json").write_text("{}")
    (isolated_config / "token-you@example.com.json").write_text('{}')

    fake_old = MagicMock()
    fake_old.valid = False
    fake_old.expired = True
    fake_old.refresh_token = "rt"
    fake_old.refresh.side_effect = Exception("invalid_grant: Token has been expired or revoked.")

    fake_new = MagicMock()
    fake_new.valid = True
    fake_new.to_json.return_value = "{}"

    fake_flow = MagicMock()
    fake_flow.run_local_server.return_value = fake_new

    with patch("google.oauth2.credentials.Credentials.from_authorized_user_file",
               return_value=fake_old), \
         patch("google_auth_oauthlib.flow.InstalledAppFlow.from_client_secrets_file",
               return_value=fake_flow), \
         patch("googleapiclient.discovery.build") as mock_build:
        build_service("you@example.com", interactive=True)

    fake_flow.run_local_server.assert_called_once()
    mock_build.assert_called_once()
    # 新 token 已寫回
    assert (isolated_config / "token-you@example.com.json").read_text() == "{}"

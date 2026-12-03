"""OAuth tests never load production credentials or contact Google."""

import json
import os
from unittest.mock import MagicMock

import pytest
from google.auth.exceptions import RefreshError

from caluna.auth.google_auth import GoogleAuth, GoogleAuthorizationRequiredError
from caluna.config.models import GoogleConfig


def test_invalid_token_in_headless_service_never_opens_browser(tmp_path, monkeypatch, mocker):
    path = tmp_path / "synthetic-token.json"
    path.write_text("{}")
    monkeypatch.setenv("CALUNA_GOOGLE_TOKEN_FILE", str(path))
    mocker.patch("caluna.auth.google_auth.sys.stdin.isatty", return_value=False)
    creds = MagicMock(valid=False, expired=True, refresh_token="synthetic")
    creds.refresh.side_effect = RefreshError("invalid_grant: synthetic expired")
    mocker.patch("caluna.auth.google_auth.Credentials.from_authorized_user_info", return_value=creds)
    flow = mocker.patch("caluna.auth.google_auth.InstalledAppFlow")
    with pytest.raises(GoogleAuthorizationRequiredError):
        GoogleAuth(GoogleConfig()).get_credentials()
    flow.from_client_secrets_file.assert_not_called()
    assert path.read_text() == "{}"


def test_missing_token_in_headless_service_requires_authorization(tmp_path, monkeypatch, mocker):
    monkeypatch.setenv("CALUNA_GOOGLE_TOKEN_FILE", str(tmp_path / "missing.json"))
    mocker.patch("caluna.auth.google_auth.sys.stdin.isatty", return_value=False)
    flow = mocker.patch("caluna.auth.google_auth.InstalledAppFlow")
    with pytest.raises(GoogleAuthorizationRequiredError):
        GoogleAuth(GoogleConfig()).get_credentials()
    flow.from_client_secrets_file.assert_not_called()


def test_refreshed_token_is_saved_atomically_with_private_permissions(tmp_path, monkeypatch, mocker):
    path = tmp_path / "synthetic-token.json"
    path.write_text("{}")
    path.chmod(0o644)
    monkeypatch.setenv("CALUNA_GOOGLE_TOKEN_FILE", str(path))
    mocker.patch("caluna.auth.google_auth.sys.stdin.isatty", return_value=False)
    creds = MagicMock(valid=False, expired=True, refresh_token="synthetic")
    creds.refresh.side_effect = lambda request: setattr(creds, "valid", True)
    creds.to_json.return_value = '{"synthetic": "new"}'
    mocker.patch("caluna.auth.google_auth.Credentials.from_authorized_user_info", return_value=creds)
    flow = mocker.patch("caluna.auth.google_auth.InstalledAppFlow")
    assert GoogleAuth(GoogleConfig()).get_credentials() is creds
    assert json.loads(path.read_text()) == {"synthetic": "new"}
    if os.name == 'posix':
        assert path.stat().st_mode & 0o777 == 0o600
    assert list(tmp_path.glob(".caluna-token-*")) == []
    flow.from_client_secrets_file.assert_not_called()


def test_failed_atomic_replacement_preserves_existing_token(tmp_path, monkeypatch, mocker):
    path = tmp_path / "synthetic-token.json"
    path.write_text("original-synthetic")
    monkeypatch.setenv("CALUNA_GOOGLE_TOKEN_FILE", str(path))
    mocker.patch("caluna.auth.google_auth.os.replace", side_effect=OSError("synthetic failure"))
    creds = MagicMock()
    creds.to_json.return_value = "replacement-synthetic"
    with pytest.raises(OSError):
        GoogleAuth(GoogleConfig())._save_credentials(creds)
    assert path.read_text() == "original-synthetic"
    assert list(tmp_path.glob(".caluna-token-*")) == []


@pytest.mark.parametrize("retryable", [False, True])
def test_transient_refresh_failure_preserves_token_and_does_not_start_consent(tmp_path, monkeypatch, mocker, retryable):
    from google.auth.exceptions import TransportError
    path = tmp_path / "synthetic-token.json"
    path.write_text("{}")
    monkeypatch.setenv("CALUNA_GOOGLE_TOKEN_FILE", str(path))
    mocker.patch("caluna.auth.google_auth.sys.stdin.isatty", return_value=True)
    error = RefreshError("synthetic unavailable", retryable=True) if retryable else TransportError("synthetic offline")
    creds = MagicMock(valid=False, expired=True, refresh_token="synthetic")
    creds.refresh.side_effect = error
    mocker.patch("caluna.auth.google_auth.Credentials.from_authorized_user_info", return_value=creds)
    flow = mocker.patch("caluna.auth.google_auth.InstalledAppFlow")
    with pytest.raises(type(error)):
        GoogleAuth(GoogleConfig()).get_credentials()
    flow.from_client_secrets_file.assert_not_called()
    assert path.read_text() == "{}"

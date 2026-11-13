"""Google authentication handling."""

import json
import logging
import os
import sys
import tempfile
from pathlib import Path

import keyring
from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request
from google.oauth2 import service_account
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow

from caluna.config.defaults import DEFAULT_GOOGLE_SCOPES, KEYRING_SERVICE_GOOGLE
from caluna.utils.errors import safe_error

logger = logging.getLogger(__name__)


from caluna.config.models import GoogleConfig


SERVICE_ACCOUNT_ENV_VAR = "CALUNA_GOOGLE_SERVICE_ACCOUNT_FILE"


class GoogleAuthorizationRequiredError(RuntimeError):
    """Google authorization must be renewed from an interactive terminal."""


class GoogleAuth:
    """Handles Google OAuth authentication and token storage."""

    def __init__(self, config: GoogleConfig, username: str = "default"):
        """Initialize Google Auth.
        
        Args:
            config: GoogleConfig containing path to the OAuth client secrets JSON file.
            username: A unique identifier for the keyring entry.
        """
        self.config = config
        self.client_secrets_file = Path(config.client_secrets_file)
        self.username = username
        self.scopes = DEFAULT_GOOGLE_SCOPES

    def get_credentials(self) -> Credentials:
        """Get valid Google credentials.

        A service account key takes precedence when one is configured, and
        short-circuits OAuth entirely: no consent screen, no refresh token, and
        therefore nothing that expires. This is what a scheduled service needs.

        Google expires refresh tokens after seven days for OAuth clients whose
        consent screen is still in "Testing", which is what silently broke this
        service between 12 and 15 September 2026 — reconnected on the 5th,
        dead on the 12th, noticed on the 15th.

        Falls back to the keyring or token file, then to the interactive flow,
        exactly as before.
        """
        service_account_creds = self._service_account_credentials()
        if service_account_creds is not None:
            return service_account_creds

        creds = None
        
        # Load token either from a server-side file or from the system keyring.
        token_file = os.environ.get("CALUNA_GOOGLE_TOKEN_FILE")

        try:
            if token_file:
                token_path = Path(token_file)
                token_json = (
                    token_path.read_text(encoding="utf-8")
                    if token_path.exists()
                    else None
                )
            else:
                token_json = keyring.get_password(
                    KEYRING_SERVICE_GOOGLE, self.username
                )
        except Exception as e:
            logger.warning(f"Failed to load Google token: {safe_error(e)}")
            token_json = None

        if token_json:
            try:
                creds = Credentials.from_authorized_user_info(
                    json.loads(token_json), self.scopes
                )  # type: ignore[no-untyped-call]
            except Exception as e:
                logger.warning(f"Failed to parse Google token: {safe_error(e)}")
                creds = None

        # If there are no valid credentials available, let the user log in.
        if not creds or not creds.valid:
            if creds and creds.expired and creds.refresh_token:
                logger.info("Refreshing expired Google credentials...")
                try:
                    creds.refresh(Request())
                except Exception as e:
                    logger.warning(f"Failed to refresh token: {safe_error(e)}")
                    # Network/server failures should be retried by the next run,
                    # without asking the user to replace valid credentials.
                    if not isinstance(e, RefreshError) or getattr(e, "retryable", False):
                        raise
                    creds = None

            if not creds or not creds.valid:
                if not sys.stdin.isatty():
                    raise GoogleAuthorizationRequiredError(
                        "Renew Google authorization from an interactive terminal; "
                        "the scheduled service cannot request consent."
                    )
                logger.info("Starting interactive Google OAuth flow...")
                if not self.client_secrets_file.exists():
                    raise FileNotFoundError(
                        f"Client secrets file not found: {self.client_secrets_file}. "
                        "Please download it from Google Cloud Console."
                    )
                
                flow = InstalledAppFlow.from_client_secrets_file(
                    str(self.client_secrets_file), self.scopes
                )
                creds = flow.run_local_server(port=0)

            # Save the credentials for the next run
            self._save_credentials(creds)
            
        return creds  # type: ignore[no-any-return]

    def _service_account_credentials(self) -> Credentials | None:
        """Load a service account key, when one is configured.

        Returns None when no key is configured, so the caller falls through to
        the OAuth path. A configured but unusable key raises instead: silently
        falling back would send a scheduled run into an interactive flow that
        cannot succeed, and the real cause would be lost.
        """
        key_file = os.environ.get(SERVICE_ACCOUNT_ENV_VAR)
        if not key_file:
            return None

        key_path = Path(key_file)
        if not key_path.exists():
            raise FileNotFoundError(
                f"Service account key not found: {key_path}. "
                f"Unset {SERVICE_ACCOUNT_ENV_VAR} to fall back to OAuth."
            )

        try:
            credentials = service_account.Credentials.from_service_account_file(  # type: ignore[no-untyped-call]
                str(key_path), scopes=self.scopes
            )
        except Exception as e:
            raise RuntimeError(
                f"Unusable service account key at {key_path}: {safe_error(e)}"
            ) from e

        logger.info("Using Google service account credentials.")
        # Service account credentials satisfy the same interface as the OAuth
        # ones for every caller here; the declared return type follows the
        # module's existing convention rather than introducing a union.
        return credentials  # type: ignore[no-any-return]

    def _save_credentials(self, creds: Credentials) -> None:
        """Save Google credentials to a token file or the system keyring."""
        try:
            token_json = creds.to_json()  # type: ignore[no-untyped-call]
            token_file = os.environ.get("CALUNA_GOOGLE_TOKEN_FILE")

            if token_file:
                token_path = Path(token_file)
                token_path.parent.mkdir(parents=True, exist_ok=True)
                temporary_path = None
                try:
                    # NamedTemporaryFile is private (0600) from creation onward.
                    with tempfile.NamedTemporaryFile(
                        mode="w", encoding="utf-8", dir=token_path.parent,
                        prefix=".caluna-token-", delete=False,
                    ) as temporary:
                        temporary_path = Path(temporary.name)
                        temporary.write(token_json)
                        temporary.flush()
                        os.fsync(temporary.fileno())
                    os.replace(temporary_path, token_path)
                finally:
                    if temporary_path is not None:
                        temporary_path.unlink(missing_ok=True)
                logger.debug("Google credentials saved to token file.")
            else:
                keyring.set_password(
                    KEYRING_SERVICE_GOOGLE, self.username, token_json
                )
                logger.debug("Google credentials saved to keyring successfully.")
        except Exception as e:
            logger.error(f"Failed to save Google credentials: {safe_error(e)}")
            raise

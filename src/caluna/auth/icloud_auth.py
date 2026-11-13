"""
iCloud authentication.
"""

import os
import keyring
from caluna.config.models import ICloudConfig
from caluna.config.defaults import KEYRING_SERVICE_ICLOUD

class ICloudAuth:
    """Handles iCloud authentication."""
    def __init__(self, config: ICloudConfig) -> None:
        self.config = config
        
    def get_credentials(self) -> tuple[str, str, str]:
        """Returns (username, password, server)."""
        password = os.environ.get("ICLOUD_PASSWORD")
        if not password:
            try:
                password = keyring.get_password(
                    KEYRING_SERVICE_ICLOUD, self.config.username
                )
            except Exception:
                password = None
        if not password:
            raise ValueError(
                f"No iCloud password found for {self.config.username}. "
                "Set ICLOUD_PASSWORD env var or store in keyring."
            )
        return (self.config.username, password, self.config.server)

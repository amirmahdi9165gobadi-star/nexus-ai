"""Secure credential storage using OS keyring."""

import keyring
from keyring.errors import KeyringError


class SecretVault:
    """Manages API keys and secrets securely via the system keyring."""

    SERVICE_NAME = "nexus-ai"

    def __init__(self, service_name: str = SERVICE_NAME) -> None:
        self.service_name = service_name

    def set_secret(self, key: str, value: str) -> None:
        """Store a secret in the system keyring."""
        keyring.set_password(self.service_name, key, value)

    def get_secret(self, key: str) -> str | None:
        """Retrieve a secret from the system keyring."""
        try:
            return keyring.get_password(self.service_name, key)
        except KeyringError:
            return None

    def delete_secret(self, key: str) -> bool:
        """Delete a secret if it exists."""
        try:
            keyring.delete_password(self.service_name, key)
            return True
        except KeyringError:
            return False

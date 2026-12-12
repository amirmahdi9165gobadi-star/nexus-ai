from __future__ import annotations

import logging
import os
import secrets

import keyring

logger = logging.getLogger("nexus.security.vault")

SERVICE_NAME = "NexusAI_Desktop_Assistant"
GEMINI_KEY_ACCOUNT = "gemini_api_key"
LOCAL_API_TOKEN_ACCOUNT = "local_api_bearer_token"
PROVIDER_KEY_ACCOUNTS = {
    "gemini": GEMINI_KEY_ACCOUNT,
    "openai_compat": "provider_api_key_openai_compat",
}


class SecretVaultError(Exception):
    pass


class SecretVault:
    def __init__(self, service_name: str = SERVICE_NAME) -> None:
        self.service_name = service_name

    @staticmethod
    def validate_gemini_key(api_key: str) -> bool:
        cleaned = api_key.strip()
        return len(cleaned) >= 20 and cleaned.startswith("AIza")

    def set_gemini_api_key(self, api_key: str) -> None:
        cleaned = api_key.strip()
        if not self.validate_gemini_key(cleaned):
            raise ValueError("فرمت کلید Gemini API نامعتبر است (باید با AIza شروع شود).")
        try:
            keyring.set_password(self.service_name, GEMINI_KEY_ACCOUNT, cleaned)
            logger.info("کلید Gemini API با موفقیت در Windows Credential Locker ذخیره شد.")
        except Exception as exc:
            logger.error("Secure credential storage failed (%s)", type(exc).__name__)
            raise SecretVaultError(
                "Could not store the credential in the operating-system vault."
            ) from exc

    def get_gemini_api_key(self) -> str | None:
        try:
            stored = keyring.get_password(self.service_name, GEMINI_KEY_ACCOUNT)
            if stored and self.validate_gemini_key(stored.strip()):
                return stored.strip()
        except Exception as exc:
            logger.warning(
                "Credential vault unavailable (%s); checking environment fallback",
                type(exc).__name__,
            )

        env_key = os.environ.get("GEMINI_API_KEY", "").strip()
        return env_key if self.validate_gemini_key(env_key) else None

    def delete_gemini_api_key(self) -> bool:
        try:
            keyring.delete_password(self.service_name, GEMINI_KEY_ACCOUNT)
            logger.info("کلید Gemini API از مخزن امن حذف شد.")
            return True
        except Exception as exc:
            logger.warning("Credential deletion failed (%s)", type(exc).__name__)
            return False

    def set_provider_api_key(self, provider: str, api_key: str) -> None:
        """Persist a provider BYOK credential only in the OS credential vault."""
        provider_id = provider.strip().casefold()
        account = PROVIDER_KEY_ACCOUNTS.get(provider_id)
        if account is None:
            raise ValueError("This provider does not accept a stored API key")
        cleaned = api_key.strip()
        if provider_id == "gemini":
            self.set_gemini_api_key(cleaned)
            return
        if not cleaned or len(cleaned) > 4096 or any(ord(char) < 32 for char in cleaned):
            raise ValueError("API key is empty or contains invalid characters")
        try:
            keyring.set_password(self.service_name, account, cleaned)
        except Exception as exc:
            logger.error("Provider credential storage failed (%s)", type(exc).__name__)
            raise SecretVaultError("Could not store provider credentials in the OS vault.") from exc

    def get_provider_api_key(self, provider: str) -> str | None:
        provider_id = provider.strip().casefold()
        account = PROVIDER_KEY_ACCOUNTS.get(provider_id)
        if account is None:
            return None
        if provider_id == "gemini":
            return self.get_gemini_api_key()
        try:
            value = keyring.get_password(self.service_name, account)
        except Exception as exc:
            logger.warning("Provider credential lookup failed (%s)", type(exc).__name__)
            return None
        return value if value and len(value) <= 4096 else None

    def delete_provider_api_key(self, provider: str) -> bool:
        provider_id = provider.strip().casefold()
        account = PROVIDER_KEY_ACCOUNTS.get(provider_id)
        if account is None:
            return False
        if provider_id == "gemini":
            return self.delete_gemini_api_key()
        try:
            keyring.delete_password(self.service_name, account)
            return True
        except Exception as exc:
            logger.warning("Provider credential deletion failed (%s)", type(exc).__name__)
            return False

    def get_or_create_local_api_token(self) -> str:
        """Return a persistent random bearer token held only in the OS credential vault."""
        try:
            token = keyring.get_password(self.service_name, LOCAL_API_TOKEN_ACCOUNT)
            if token and len(token) >= 32:
                return token
            token = secrets.token_urlsafe(32)
            keyring.set_password(self.service_name, LOCAL_API_TOKEN_ACCOUNT, token)
            return token
        except Exception as exc:
            logger.error("Local API credential storage unavailable (%s)", type(exc).__name__)
            raise SecretVaultError("The local API token could not be loaded securely.") from exc

    def has_gemini_api_key(self) -> bool:
        return bool(self.get_gemini_api_key())

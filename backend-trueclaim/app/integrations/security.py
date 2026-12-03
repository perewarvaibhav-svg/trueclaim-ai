"""Security utilities for encrypting OAuth tokens and verifying platform webhook signatures."""

import base64
import hashlib
import hmac
import json
from typing import Any

from cryptography.fernet import Fernet, InvalidToken

from app.core.config import Settings
from app.core.exceptions import ConfigurationError, IntegrationError
from app.core.logging import get_logger


logger = get_logger(__name__)


class CredentialEncryptor:
    """Encrypts and decrypts OAuth credentials at rest using Fernet symmetric encryption."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._fernet = self._build_fernet(settings)

    @staticmethod
    def _build_fernet(settings: Settings) -> Fernet:
        raw_key = settings.credential_encryption_key
        if raw_key:
            try:
                key_bytes = raw_key.encode("utf-8")
                # Support either a valid 44-char Fernet key or derive deterministic 32-byte key via SHA-256
                try:
                    return Fernet(key_bytes)
                except Exception:
                    digest = hashlib.sha256(key_bytes).digest()
                    return Fernet(base64.urlsafe_b64encode(digest))
            except Exception as exc:
                raise ConfigurationError(
                    f"Invalid TRUECLAIM_CREDENTIAL_ENCRYPTION_KEY: {exc}"
                ) from exc

        if settings.environment.lower() == "production" and not settings.is_mock_mode:
            raise ConfigurationError(
                "TRUECLAIM_CREDENTIAL_ENCRYPTION_KEY must be configured in production."
            )

        # Ephemeral dev/test session key (never hardcoded as a static production secret)
        logger.warning(
            "TRUECLAIM_CREDENTIAL_ENCRYPTION_KEY is not set; using ephemeral session Fernet key for dev/test."
        )
        return Fernet(Fernet.generate_key())

    def encrypt_dict(self, payload: dict[str, Any]) -> str:
        """Serialize and encrypt a credential dictionary."""
        serialized = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
        return self._fernet.encrypt(serialized).decode("utf-8")

    def decrypt_dict(self, token: str) -> dict[str, Any]:
        """Decrypt an encrypted credential string back into a dictionary."""
        try:
            plaintext = self._fernet.decrypt(token.encode("utf-8"))
            return dict(json.loads(plaintext.decode("utf-8")))
        except InvalidToken as exc:
            raise IntegrationError(
                "Stored credentials could not be decrypted with current encryption key."
            ) from exc


def verify_hmac_sha256_base64(payload_bytes: bytes, signature: str | None, secret: str | None) -> bool:
    """Verify base64-encoded HMAC-SHA256 signature (used by Shopify and WooCommerce)."""
    if not signature or not secret:
        return False
    digest = hmac.new(secret.encode("utf-8"), payload_bytes, hashlib.sha256).digest()
    expected = base64.b64encode(digest).decode("utf-8")
    return hmac.compare_digest(expected, signature.strip())


def verify_hmac_sha256_hex(payload_bytes: bytes, signature: str | None, secret: str | None) -> bool:
    """Verify hex-encoded HMAC-SHA256 signature (used by Shopify OAuth query & Amazon/n8n shared HMAC)."""
    if not signature or not secret:
        return False
    expected = hmac.new(secret.encode("utf-8"), payload_bytes, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected.lower(), signature.strip().lower())


def compute_payload_sha256(payload_bytes: bytes) -> str:
    """Compute SHA-256 hex digest of raw webhook payload for deduplication."""
    return hashlib.sha256(payload_bytes).hexdigest()

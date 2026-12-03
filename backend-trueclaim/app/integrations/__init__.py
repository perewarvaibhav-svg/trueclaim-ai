"""E-commerce integration package exports."""

from app.integrations.base import BasePlatformAdapter, FetchedReturnPage, OAuthTokenBundle
from app.integrations.registry import PlatformAdapterRegistry
from app.integrations.security import CredentialEncryptor

__all__ = [
    "BasePlatformAdapter",
    "CredentialEncryptor",
    "FetchedReturnPage",
    "OAuthTokenBundle",
    "PlatformAdapterRegistry",
]

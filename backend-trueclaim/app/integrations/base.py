"""Abstract platform adapter contract, shared pagination/retry executor, and data structures."""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
import time
from typing import Any, Callable, TypeVar

import httpx

from app.core.config import Settings
from app.core.exceptions import IntegrationError, PlatformRateLimitError
from app.core.logging import get_logger
from app.db.models import PlatformType
from app.schemas.integrations import PlatformCapabilitiesSchema
from app.schemas.return_data import ReturnAnalysisPayload


logger = get_logger(__name__)
T = TypeVar("T")


@dataclass(frozen=True)
class OAuthTokenBundle:
    """Internal OAuth credential payload (encrypted immediately; never returned to frontend)."""

    access_token: str
    refresh_token: str | None = None
    token_type: str = "Bearer"
    expires_at: datetime | None = None
    scopes: list[str] = field(default_factory=list)
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class FetchedReturnPage:
    """Raw platform records + cursor pagination metadata."""

    raw_records: list[dict[str, Any]]
    next_cursor: str | None = None
    has_more: bool = False
    is_mock: bool = False


class BasePlatformAdapter(ABC):
    """Abstract base class for modular e-commerce platform adapters."""

    platform: PlatformType

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    @abstractmethod
    def capabilities(self) -> PlatformCapabilitiesSchema:
        """Return platform capability metadata and constraints."""

    @abstractmethod
    def is_mock_adapter_active(self, force_mock: bool | None = None) -> bool:
        """Return True if mock adapter mode should be used instead of live API calls."""

    @abstractmethod
    def build_oauth_authorization_url(
        self,
        store_identifier: str,
        store_domain: str | None,
        state: str,
        redirect_uri: str,
        scopes: list[str] | None = None,
    ) -> str:
        """Build OAuth consent URL for redirecting the merchant."""

    @abstractmethod
    def exchange_oauth_code(
        self,
        code: str,
        store_identifier: str,
        store_domain: str | None,
        redirect_uri: str,
        query_params: dict[str, str] | None = None,
        use_mock: bool = False,
    ) -> OAuthTokenBundle:
        """Exchange authorization code for OAuth access/refresh tokens."""

    @abstractmethod
    def fetch_returns_page(
        self,
        store_identifier: str,
        store_domain: str | None,
        credentials: dict[str, Any],
        cursor: str | None = None,
        limit: int = 25,
        use_mock: bool = False,
    ) -> FetchedReturnPage:
        """Fetch a single paginated batch of returns/refunds from the platform."""

    @abstractmethod
    def normalize_return_event(
        self,
        raw_payload: dict[str, Any],
        store_identifier: str,
    ) -> ReturnAnalysisPayload:
        """Convert external platform payload into TrueClaim's standard 5-entity ReturnAnalysisPayload."""

    @abstractmethod
    def verify_webhook_signature(
        self,
        raw_body: bytes,
        headers: dict[str, str],
    ) -> bool:
        """Verify platform webhook authenticity signature."""

    @abstractmethod
    def extract_webhook_event_metadata(
        self,
        raw_payload: dict[str, Any],
        headers: dict[str, str],
    ) -> tuple[str, str, str]:
        """Extract (topic, external_event_id, store_identifier) from incoming webhook."""

    def execute_with_retries(self, operation_name: str, fn: Callable[[], T]) -> T:
        """Execute an HTTP/API operation with exponential backoff on 429/5xx transient failures."""
        max_retries = max(self._settings.integration_max_retries, 0)
        backoff_base = max(self._settings.integration_backoff_base_seconds, 0.01)
        last_exc: Exception | None = None

        for attempt in range(max_retries + 1):
            try:
                return fn()
            except httpx.HTTPStatusError as exc:
                status_code = exc.response.status_code
                last_exc = exc
                if status_code == 429:
                    retry_after = exc.response.headers.get("Retry-After")
                    delay = (
                        float(retry_after)
                        if retry_after and retry_after.replace(".", "", 1).isdigit()
                        else backoff_base * (2**attempt)
                    )
                    if attempt < max_retries:
                        logger.warning(
                            "Rate limited on %s (%s); retrying in %.2fs (attempt %d/%d)",
                            self.platform.value,
                            operation_name,
                            delay,
                            attempt + 1,
                            max_retries,
                        )
                        time.sleep(min(delay, 5.0))
                        continue
                    raise PlatformRateLimitError(
                        f"{self.platform.value} API rate limit exceeded during {operation_name}."
                    ) from exc

                if status_code >= 500 and attempt < max_retries:
                    delay = backoff_base * (2**attempt)
                    logger.warning(
                        "Transient %s error (%d) on %s; retrying in %.2fs",
                        self.platform.value,
                        status_code,
                        operation_name,
                        delay,
                    )
                    time.sleep(min(delay, 5.0))
                    continue

                raise IntegrationError(
                    f"{self.platform.value} API request failed ({status_code}) during {operation_name}."
                ) from exc
            except httpx.RequestError as exc:
                last_exc = exc
                if attempt < max_retries:
                    time.sleep(min(backoff_base * (2**attempt), 5.0))
                    continue
                raise IntegrationError(
                    f"Network error communicating with {self.platform.value} during {operation_name}: {exc}"
                ) from exc

        raise IntegrationError(
            f"{self.platform.value} operation {operation_name} failed after retries: {last_exc}"
        )

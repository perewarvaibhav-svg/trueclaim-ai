"""WooCommerce REST API v3 & WC Auth platform adapter."""

from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlencode

import httpx

from app.core.exceptions import IntegrationError
from app.db.models import PlatformType
from app.integrations.base import (
    BasePlatformAdapter,
    FetchedReturnPage,
    OAuthTokenBundle,
)
from app.integrations.security import verify_hmac_sha256_base64
from app.schemas.integrations import PlatformCapabilitiesSchema
from app.schemas.return_data import (
    CustomerInput,
    OrderInput,
    OrderItemInput,
    ProductInput,
    ReturnAnalysisPayload,
    ReturnRequestInput,
)


class WooCommerceAdapter(BasePlatformAdapter):
    """Adapter for WooCommerce REST API v3, WC Auth handshake, and signed webhooks."""

    platform = PlatformType.WOOCOMMERCE

    def capabilities(self) -> PlatformCapabilitiesSchema:
        return PlatformCapabilitiesSchema(
            platform=self.platform,
            display_name="WooCommerce",
            supports_oauth=True,
            supports_webhooks=True,
            supports_incremental_sync=True,
            pii_restricted=False,
            requires_platform_approval=False,
            credential_env_vars=[
                "TRUECLAIM_WOOCOMMERCE_CLIENT_KEY",
                "TRUECLAIM_WOOCOMMERCE_CLIENT_SECRET",
                "TRUECLAIM_WOOCOMMERCE_WEBHOOK_SECRET",
            ],
            limitations_note=(
                "Requires merchant WordPress site with HTTPS enabled and WooCommerce REST API v3 "
                "application authorization (/wc-auth/v1/authorize)."
            ),
            mock_mode_available=True,
        )

    def is_mock_adapter_active(self, force_mock: bool | None = None) -> bool:
        if force_mock is not None:
            return force_mock
        has_live = bool(
            self._settings.woocommerce_client_key and self._settings.woocommerce_client_secret
        )
        return self._settings.is_mock_mode or not has_live

    @staticmethod
    def _normalize_store_url(store_identifier: str, store_domain: str | None) -> str:
        raw = (store_domain or store_identifier).strip().rstrip("/")
        if not raw.startswith(("http://", "https://")):
            raw = f"https://{raw}"
        return raw

    def build_oauth_authorization_url(
        self,
        store_identifier: str,
        store_domain: str | None,
        state: str,
        redirect_uri: str,
        scopes: list[str] | None = None,
    ) -> str:
        base_url = self._normalize_store_url(store_identifier, store_domain)
        params = urlencode(
            {
                "app_name": "TrueClaim Returns Intelligence",
                "scope": "read",
                "user_id": state,
                "return_url": f"{redirect_uri}?state={state}&store_identifier={store_identifier}",
                "callback_url": redirect_uri,
            }
        )
        return f"{base_url}/wc-auth/v1/authorize?{params}"

    def exchange_oauth_code(
        self,
        code: str,
        store_identifier: str,
        store_domain: str | None,
        redirect_uri: str,
        query_params: dict[str, str] | None = None,
        use_mock: bool = False,
    ) -> OAuthTokenBundle:
        if self.is_mock_adapter_active(use_mock):
            return OAuthTokenBundle(
                access_token=f"ck_mock_{store_identifier}_{code[:8]}",
                refresh_token=f"cs_mock_{store_identifier}_{code[:8]}",
                token_type="Basic",
                scopes=["read"],
                extra={"store_url": self._normalize_store_url(store_identifier, store_domain)},
            )

        consumer_key = (query_params or {}).get("consumer_key") or self._settings.woocommerce_client_key
        consumer_secret = (query_params or {}).get("consumer_secret") or self._settings.woocommerce_client_secret
        if not consumer_key or not consumer_secret:
            raise IntegrationError("WooCommerce consumer_key/consumer_secret missing in callback or config.")

        return OAuthTokenBundle(
            access_token=consumer_key,
            refresh_token=consumer_secret,
            token_type="Basic",
            scopes=["read"],
            extra={"store_url": self._normalize_store_url(store_identifier, store_domain)},
        )

    def fetch_returns_page(
        self,
        store_identifier: str,
        store_domain: str | None,
        credentials: dict[str, Any],
        cursor: str | None = None,
        limit: int = 25,
        use_mock: bool = False,
    ) -> FetchedReturnPage:
        if self.is_mock_adapter_active(use_mock):
            return self._mock_returns_page(cursor)

        consumer_key = credentials.get("access_token")
        consumer_secret = credentials.get("refresh_token")
        if not consumer_key or not consumer_secret:
            raise IntegrationError("Missing WooCommerce API credentials for sync.")

        store_url = self._normalize_store_url(
            store_identifier, credentials.get("store_url") or store_domain
        )
        page = int(cursor) if cursor and cursor.isdigit() else 1

        def _fetch() -> tuple[list[dict[str, Any]], int]:
            with httpx.Client(timeout=self._settings.integration_request_timeout_seconds) as client:
                resp = client.get(
                    f"{store_url}/wp-json/wc/v3/orders",
                    auth=(str(consumer_key), str(consumer_secret)),
                    params={"status": "refunded", "page": page, "per_page": min(limit, 100)},
                )
                resp.raise_for_status()
                total_pages = int(resp.headers.get("X-WP-TotalPages", "1"))
                return list(resp.json()), total_pages

        orders, total_pages = self.execute_with_retries("fetch_wc_orders", _fetch)
        next_cursor = str(page + 1) if page < total_pages else None
        return FetchedReturnPage(
            raw_records=orders,
            next_cursor=next_cursor,
            has_more=next_cursor is not None,
            is_mock=False,
        )

    def normalize_return_event(
        self,
        raw_payload: dict[str, Any],
        store_identifier: str,
    ) -> ReturnAnalysisPayload:
        order = raw_payload.get("order", raw_payload)
        refunds = order.get("refunds") or []
        refund = raw_payload.get("refund") or (refunds[0] if refunds else {})
        line_items = order.get("line_items") or []
        item = line_items[0] if line_items else {}
        billing = order.get("billing") or {}
        shipping = order.get("shipping") or {}

        now = datetime.now(timezone.utc)
        order_placed = _wc_dt(order.get("date_created_gmt") or order.get("date_created"), now - timedelta(days=6))
        delivered = _wc_dt(order.get("date_completed_gmt"), None)
        requested_at = _wc_dt(refund.get("date_created_gmt") or order.get("date_modified_gmt"), now)
        if requested_at < order_placed:
            requested_at = order_placed

        qty = max(int(item.get("quantity", 1)), 1)
        unit_price = max(float(item.get("price") or order.get("total", 40.0)), 0.01)
        refund_amount = abs(float(refund.get("total", unit_price)))
        reason_text = str(refund.get("reason") or order.get("customer_note") or "").strip()

        return ReturnAnalysisPayload(
            return_request=ReturnRequestInput(
                return_id=f"wc_{store_identifier}_{refund.get('id', order.get('id', 'ret'))}",
                reason_code=_infer_wc_reason(reason_text),
                reason_text=reason_text,
                requested_at=requested_at,
                return_channel="portal",
                evidence_photos_count=0,
                claimed_condition="unknown",
                refund_method="original_payment",
                requested_refund_amount=round(refund_amount, 2),
            ),
            customer=CustomerInput(
                customer_id=f"wc_cust_{order.get('customer_id', 'guest')}",
                account_created_at=order_placed - timedelta(days=14),
                total_orders_count=max(int(order.get("customer_total_orders", 1)), 1),
                total_returns_count=max(int(order.get("customer_total_returns", 1)), 1),
                returns_last_30d=1,
                returns_last_90d=1,
                lifetime_spend=max(float(order.get("total", unit_price)), 0.0),
                lifetime_refund_amount=round(refund_amount, 2),
                verified_email=bool(billing.get("email")),
                country_code=str(billing.get("country") or "US")[:3],
            ),
            order=OrderInput(
                order_id=f"wc_ord_{order.get('id', 'unknown')}",
                order_placed_at=order_placed,
                delivered_at=delivered if delivered and delivered >= order_placed else None,
                total_amount=max(float(order.get("total", unit_price)), 0.01),
                currency=str(order.get("currency", "USD"))[:3].upper(),
                payment_method="card",
                discount_amount=max(float(order.get("discount_total", 0.0)), 0.0),
                is_first_order=(int(order.get("customer_id", 0)) == 0),
                shipping_country=str(shipping.get("country") or billing.get("country") or "US")[:3],
            ),
            order_item=OrderItemInput(
                order_item_id=f"wc_item_{item.get('id', '1')}",
                quantity_ordered=qty,
                quantity_returned=1,
                unit_price=unit_price,
            ),
            product=ProductInput(
                product_id=f"wc_prod_{item.get('product_id', 'unknown')}",
                sku=str(item.get("sku") or f"WC-{item.get('product_id', '0')}"),
                category=str(item.get("category") or "general").lower(),
            ),
        )

    def verify_webhook_signature(self, raw_body: bytes, headers: dict[str, str]) -> bool:
        lowered = {k.lower(): v for k, v in headers.items()}
        signature = lowered.get("x-wc-webhook-signature")
        secret = self._settings.woocommerce_webhook_secret or self._settings.woocommerce_client_secret
        if secret:
            return verify_hmac_sha256_base64(raw_body, signature, secret)
        if self._settings.is_mock_mode and lowered.get("x-trueclaim-mock-signature") == "valid":
            return True
        return False

    def extract_webhook_event_metadata(
        self, raw_payload: dict[str, Any], headers: dict[str, str]
    ) -> tuple[str, str, str]:
        lowered = {k.lower(): v for k, v in headers.items()}
        topic = lowered.get("x-wc-webhook-topic", "order.updated")
        event_id = lowered.get("x-wc-webhook-delivery-id") or str(raw_payload.get("id") or "unknown")
        source = lowered.get("x-wc-webhook-source") or "mock-woo-store.example.com"
        return topic, event_id, source

    @staticmethod
    def _mock_returns_page(cursor: str | None) -> FetchedReturnPage:
        now = datetime.now(timezone.utc)
        sample = {
            "id": 44021,
            "customer_id": 88,
            "currency": "EUR",
            "total": "79.00",
            "discount_total": "0.00",
            "date_created_gmt": (now - timedelta(days=4)).isoformat(),
            "date_completed_gmt": (now - timedelta(days=2)).isoformat(),
            "billing": {"country": "DE", "email": "buyer@example.de"},
            "shipping": {"country": "DE"},
            "line_items": [
                {
                    "id": 12,
                    "product_id": 650,
                    "sku": "WC-SHOE-42",
                    "quantity": 1,
                    "price": "79.00",
                    "category": "footwear",
                }
            ],
            "refunds": [
                {
                    "id": 991,
                    "total": "-79.00",
                    "reason": "Schuhe fallen zu klein aus, Größe passt nicht.",
                    "date_created_gmt": now.isoformat(),
                }
            ],
        }
        return FetchedReturnPage(
            raw_records=[sample] if cursor is None else [],
            next_cursor=None,
            has_more=False,
            is_mock=True,
        )


def _wc_dt(value: Any, fallback: datetime | None) -> datetime | None:  # type: ignore[override]
    if not value:
        return fallback
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return fallback


def _infer_wc_reason(text: str) -> str:
    low = text.lower()
    if any(w in low for w in ("size", "klein", "groß", "fit", "passt")):
        return "wrong_size"
    if any(w in low for w in ("wrong", "falsch")):
        return "wrong_item"
    if any(w in low for w in ("defect", "broken", "kaputt")):
        return "defective"
    return "other"

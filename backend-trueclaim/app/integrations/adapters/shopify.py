"""Shopify Admin API & OAuth platform adapter."""

from datetime import datetime, timedelta, timezone
import re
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
from app.integrations.security import verify_hmac_sha256_base64, verify_hmac_sha256_hex
from app.schemas.integrations import PlatformCapabilitiesSchema
from app.schemas.return_data import (
    CustomerInput,
    OrderInput,
    OrderItemInput,
    ProductInput,
    ReturnAnalysisPayload,
    ReturnRequestInput,
)


_NEXT_PAGE_INFO_RE = re.compile(r'<[^>]*page_info=([^&>]+)[^>]*>;\s*rel="next"')

_SHOPIFY_DEFAULT_SCOPES = ["read_orders", "read_returns", "read_customers", "read_products"]


class ShopifyAdapter(BasePlatformAdapter):
    """Adapter for Shopify Admin API, OAuth 2.0, and signed webhooks."""

    platform = PlatformType.SHOPIFY

    def capabilities(self) -> PlatformCapabilitiesSchema:
        return PlatformCapabilitiesSchema(
            platform=self.platform,
            display_name="Shopify",
            supports_oauth=True,
            supports_webhooks=True,
            supports_incremental_sync=True,
            pii_restricted=False,
            requires_platform_approval=True,
            credential_env_vars=[
                "TRUECLAIM_SHOPIFY_CLIENT_ID",
                "TRUECLAIM_SHOPIFY_CLIENT_SECRET",
                "TRUECLAIM_SHOPIFY_WEBHOOK_SECRET",
            ],
            limitations_note=(
                "Requires Shopify Partner App approval for protected customer data scopes "
                "(read_customers, read_orders) in live production stores."
            ),
            mock_mode_available=True,
        )

    def is_mock_adapter_active(self, force_mock: bool | None = None) -> bool:
        if force_mock is not None:
            return force_mock
        has_live_creds = bool(
            self._settings.shopify_client_id and self._settings.shopify_client_secret
        )
        return self._settings.is_mock_mode or not has_live_creds

    @staticmethod
    def _normalize_shop_domain(store_identifier: str, store_domain: str | None) -> str:
        domain = (store_domain or store_identifier).strip().lower()
        domain = domain.removeprefix("https://").removeprefix("http://").rstrip("/")
        if "." not in domain:
            domain = f"{domain}.myshopify.com"
        return domain

    def build_oauth_authorization_url(
        self,
        store_identifier: str,
        store_domain: str | None,
        state: str,
        redirect_uri: str,
        scopes: list[str] | None = None,
    ) -> str:
        shop_domain = self._normalize_shop_domain(store_identifier, store_domain)
        client_id = self._settings.shopify_client_id or "mock-shopify-client-id"
        scope_str = ",".join(scopes or _SHOPIFY_DEFAULT_SCOPES)
        params = urlencode(
            {
                "client_id": client_id,
                "scope": scope_str,
                "redirect_uri": redirect_uri,
                "state": state,
            }
        )
        return f"https://{shop_domain}/admin/oauth/authorize?{params}"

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
                access_token=f"shpat_mock_{store_identifier}_{code[:8]}",
                token_type="Bearer",
                scopes=_SHOPIFY_DEFAULT_SCOPES,
                extra={"shop_domain": self._normalize_shop_domain(store_identifier, store_domain)},
            )

        if not self._settings.shopify_client_id or not self._settings.shopify_client_secret:
            raise IntegrationError(
                "Shopify client credentials are not configured (TRUECLAIM_SHOPIFY_CLIENT_ID / SECRET)."
            )

        # Verify Shopify OAuth callback HMAC if present in query params
        if query_params and "hmac" in query_params:
            received_hmac = query_params["hmac"]
            filtered = sorted(
                (k, v) for k, v in query_params.items() if k not in {"hmac", "signature"}
            )
            message = "&".join(f"{k}={v}" for k, v in filtered).encode("utf-8")
            if not verify_hmac_sha256_hex(
                message, received_hmac, self._settings.shopify_client_secret
            ):
                raise IntegrationError("Shopify OAuth callback HMAC verification failed.")

        shop_domain = self._normalize_shop_domain(store_identifier, store_domain)
        token_url = f"https://{shop_domain}/admin/oauth/access_token"

        def _exchange() -> dict[str, Any]:
            with httpx.Client(timeout=self._settings.integration_request_timeout_seconds) as client:
                resp = client.post(
                    token_url,
                    json={
                        "client_id": self._settings.shopify_client_id,
                        "client_secret": self._settings.shopify_client_secret,
                        "code": code,
                    },
                )
                resp.raise_for_status()
                return dict(resp.json())

        data = self.execute_with_retries("oauth_token_exchange", _exchange)
        return OAuthTokenBundle(
            access_token=str(data["access_token"]),
            token_type="Bearer",
            scopes=[s.strip() for s in str(data.get("scope", "")).split(",") if s.strip()],
            extra={"shop_domain": shop_domain},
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
            return self._mock_returns_page(store_identifier, cursor, limit)

        access_token = credentials.get("access_token")
        if not access_token:
            raise IntegrationError("Missing decrypted Shopify access_token for sync.")

        shop_domain = self._normalize_shop_domain(
            store_identifier, credentials.get("shop_domain") or store_domain
        )
        base_url = f"https://{shop_domain}/admin/api/{self._settings.shopify_api_version}/orders.json"
        params: dict[str, Any] = {"limit": min(limit, 250), "status": "any"}
        if cursor:
            params = {"limit": min(limit, 250), "page_info": cursor}
        else:
            params["financial_status"] = "partially_refunded,refunded"

        def _fetch() -> tuple[list[dict[str, Any]], str | None]:
            with httpx.Client(timeout=self._settings.integration_request_timeout_seconds) as client:
                resp = client.get(
                    base_url,
                    headers={"X-Shopify-Access-Token": str(access_token)},
                    params=params,
                )
                resp.raise_for_status()
                body = resp.json()
                link_header = resp.headers.get("Link", "")
                match = _NEXT_PAGE_INFO_RE.search(link_header)
                next_cursor = match.group(1) if match else None
                return list(body.get("orders", [])), next_cursor

        orders, next_cursor = self.execute_with_retries("fetch_orders_refunds", _fetch)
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
        """Convert Shopify Order+Refund / Return JSON into TrueClaim's standard 5-entity schema."""
        order_data = raw_payload.get("order", raw_payload)
        refunds = order_data.get("refunds") or []
        refund_obj = raw_payload.get("refund") or (refunds[0] if refunds else {})
        refund_lines = refund_obj.get("refund_line_items") or []
        first_refund_line = refund_lines[0] if refund_lines else {}
        line_items = order_data.get("line_items") or []
        line_item = first_refund_line.get("line_item") or (line_items[0] if line_items else {})
        customer_data = order_data.get("customer") or raw_payload.get("customer") or {}
        shipping_addr = order_data.get("shipping_address") or {}

        now_iso = datetime.now(timezone.utc)
        order_placed = _parse_dt(order_data.get("created_at"), fallback=now_iso - timedelta(days=7))
        delivered_at = _parse_dt(order_data.get("closed_at"), fallback=None)
        requested_at = _parse_dt(refund_obj.get("created_at"), fallback=now_iso)
        if requested_at < order_placed:
            requested_at = order_placed
        account_created = _parse_dt(
            customer_data.get("created_at"), fallback=order_placed - timedelta(days=30)
        )
        if account_created > order_placed:
            account_created = order_placed

        qty_ordered = max(int(line_item.get("quantity", 1)), 1)
        qty_returned = max(min(int(first_refund_line.get("quantity", 1)), qty_ordered), 1)
        unit_price = max(float(line_item.get("price", order_data.get("total_price", 25.0))), 0.01)

        total_orders = max(int(customer_data.get("orders_count", 1)), 1)
        total_returns = int(customer_data.get("returns_count", 1))
        returns_30d = min(int(customer_data.get("returns_last_30d", 1)), total_returns)
        returns_90d = max(returns_30d, min(int(customer_data.get("returns_last_90d", returns_30d)), total_returns))

        refund_amount = float(
            first_refund_line.get("subtotal")
            or sum(float(t.get("amount", 0.0)) for t in refund_obj.get("transactions", []))
            or unit_price * qty_returned
        )

        reason_text = str(refund_obj.get("note") or raw_payload.get("reason_text") or "").strip()
        raw_reason_code = str(
            first_refund_line.get("restock_type")
            or raw_payload.get("reason_code")
            or "other"
        ).lower()
        reason_code = _map_shopify_reason(raw_reason_code, reason_text)

        return ReturnAnalysisPayload(
            return_request=ReturnRequestInput(
                return_id=f"shp_{store_identifier}_{refund_obj.get('id', order_data.get('id', 'ret'))}",
                reason_code=reason_code,
                reason_text=reason_text,
                language=raw_payload.get("language"),
                requested_at=requested_at,
                return_channel="portal",
                evidence_photos_count=int(raw_payload.get("evidence_photos_count", 0)),
                claimed_condition="defective" if "defect" in reason_code else "unknown",
                refund_method="original_payment",
                requested_refund_amount=round(max(refund_amount, 0.0), 2),
            ),
            customer=CustomerInput(
                customer_id=f"shp_cust_{customer_data.get('id', 'guest')}",
                account_created_at=account_created,
                total_orders_count=total_orders,
                total_returns_count=total_returns,
                returns_last_30d=returns_30d,
                returns_last_90d=returns_90d,
                lifetime_spend=max(float(customer_data.get("total_spent", order_data.get("total_price", unit_price))), 0.0),
                lifetime_refund_amount=max(float(customer_data.get("lifetime_refund_amount", 0.0)), 0.0),
                verified_email=bool(customer_data.get("verified_email", True)),
                prior_abusive_flags=int(customer_data.get("prior_abusive_flags", 0)),
                chargeback_count=int(customer_data.get("chargeback_count", 0)),
                country_code=str(
                    (customer_data.get("default_address") or {}).get("country_code")
                    or shipping_addr.get("country_code")
                    or "US"
                )[:3],
            ),
            order=OrderInput(
                order_id=f"shp_ord_{order_data.get('id', 'unknown')}",
                order_placed_at=order_placed,
                delivered_at=delivered_at if delivered_at and delivered_at >= order_placed else None,
                total_amount=max(float(order_data.get("total_price", unit_price * qty_ordered)), 0.01),
                currency=str(order_data.get("currency", "USD"))[:3].upper(),
                payment_method="card",
                discount_amount=max(float(order_data.get("total_discounts", 0.0)), 0.0),
                is_first_order=(total_orders <= 1),
                shipping_country=str(shipping_addr.get("country_code") or "US")[:3],
                express_shipping=False,
            ),
            order_item=OrderItemInput(
                order_item_id=f"shp_item_{line_item.get('id', '1')}",
                quantity_ordered=qty_ordered,
                quantity_returned=qty_returned,
                unit_price=unit_price,
                discount_applied=max(float(line_item.get("total_discount", 0.0)), 0.0),
                size_ordered=line_item.get("variant_title"),
                is_final_sale=bool(raw_payload.get("is_final_sale", False)),
                was_gift=False,
            ),
            product=ProductInput(
                product_id=f"shp_prod_{line_item.get('product_id', 'unknown')}",
                sku=str(line_item.get("sku") or f"SKU-{line_item.get('product_id', '0')}"),
                category=str(line_item.get("product_type") or "general").lower(),
                brand=line_item.get("vendor"),
                is_high_value_item=(unit_price >= 150.0),
            ),
        )

    def verify_webhook_signature(self, raw_body: bytes, headers: dict[str, str]) -> bool:
        lowered = {k.lower(): v for k, v in headers.items()}
        signature = lowered.get("x-shopify-hmac-sha256")
        secret = self._settings.shopify_webhook_secret or self._settings.shopify_client_secret
        if secret:
            return verify_hmac_sha256_base64(raw_body, signature, secret)
        if self._settings.is_mock_mode and lowered.get("x-trueclaim-mock-signature") == "valid":
            return True
        return False

    def extract_webhook_event_metadata(
        self, raw_payload: dict[str, Any], headers: dict[str, str]
    ) -> tuple[str, str, str]:
        lowered = {k.lower(): v for k, v in headers.items()}
        topic = lowered.get("x-shopify-topic", "refunds/create")
        event_id = lowered.get("x-shopify-webhook-id") or str(
            raw_payload.get("id") or raw_payload.get("order_id") or "unknown"
        )
        shop_domain = lowered.get("x-shopify-shop-domain") or str(
            raw_payload.get("shop_domain") or "mock-shop.myshopify.com"
        )
        return topic, event_id, shop_domain

    @staticmethod
    def _mock_returns_page(
        store_identifier: str, cursor: str | None, limit: int
    ) -> FetchedReturnPage:
        now = datetime.now(timezone.utc)
        sample = {
            "id": 900101,
            "created_at": (now - timedelta(days=5)).isoformat(),
            "closed_at": (now - timedelta(days=2)).isoformat(),
            "total_price": "120.00",
            "currency": "USD",
            "total_discounts": "10.00",
            "customer": {
                "id": 5001,
                "created_at": (now - timedelta(days=180)).isoformat(),
                "orders_count": 6,
                "returns_count": 1,
                "total_spent": "640.00",
                "verified_email": True,
                "default_address": {"country_code": "US"},
            },
            "shipping_address": {"country_code": "US"},
            "line_items": [
                {
                    "id": 7001,
                    "product_id": 3001,
                    "sku": "SHP-JKT-01",
                    "quantity": 1,
                    "price": "120.00",
                    "product_type": "apparel",
                    "vendor": "Northline",
                    "variant_title": "M",
                }
            ],
            "refunds": [
                {
                    "id": 8001,
                    "created_at": now.isoformat(),
                    "note": "Jacket zipper broke on first wear, stitching defect.",
                    "refund_line_items": [
                        {
                            "quantity": 1,
                            "subtotal": "120.00",
                            "restock_type": "defective",
                        }
                    ],
                }
            ],
        }
        return FetchedReturnPage(
            raw_records=[sample] if cursor is None else [],
            next_cursor=None,
            has_more=False,
            is_mock=True,
        )


def _parse_dt(value: Any, fallback: datetime | None) -> datetime | None:  # type: ignore[override]
    if not value:
        return fallback
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return fallback


def _map_shopify_reason(reason_code: str, note: str) -> str:
    combined = f"{reason_code} {note}".lower()
    if any(w in combined for w in ("size", "small", "large", "fit")):
        return "wrong_size"
    if any(w in combined for w in ("wrong item", "different")):
        return "wrong_item"
    if any(w in combined for w in ("defect", "broken", "torn", "damag", "zipper")):
        return "defective"
    return reason_code or "other"

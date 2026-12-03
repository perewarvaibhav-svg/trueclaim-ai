"""Amazon Selling Partner API (SP-API) & Login with Amazon (LWA) adapter."""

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
from app.integrations.security import verify_hmac_sha256_hex
from app.schemas.integrations import PlatformCapabilitiesSchema
from app.schemas.return_data import (
    CustomerInput,
    OrderInput,
    OrderItemInput,
    ProductInput,
    ReturnAnalysisPayload,
    ReturnRequestInput,
)


_AMAZON_REGIONAL_ENDPOINTS = {
    "na": "https://sellingpartnerapi-na.amazon.com",
    "eu": "https://sellingpartnerapi-eu.amazon.com",
    "fe": "https://sellingpartnerapi-fe.amazon.com",
}


class AmazonSPAPIAdapter(BasePlatformAdapter):
    """Adapter for Amazon SP-API with strict awareness of PII & Restricted Data Token limits.

    Amazon SP-API does NOT provide unrestricted buyer PII, cross-seller customer lifetime
    spend, or full customer return counts unless approved for Restricted Roles + RDT.
    This adapter normalizes available return/order data conservatively without fabricating
    restricted customer history.
    """

    platform = PlatformType.AMAZON_SP_API

    def capabilities(self) -> PlatformCapabilitiesSchema:
        return PlatformCapabilitiesSchema(
            platform=self.platform,
            display_name="Amazon SP-API",
            supports_oauth=True,
            supports_webhooks=True,
            supports_incremental_sync=True,
            pii_restricted=True,
            requires_platform_approval=True,
            credential_env_vars=[
                "TRUECLAIM_AMAZON_LWA_CLIENT_ID",
                "TRUECLAIM_AMAZON_LWA_CLIENT_SECRET",
                "TRUECLAIM_AMAZON_APP_ID",
                "TRUECLAIM_AMAZON_WEBHOOK_SECRET",
            ],
            limitations_note=(
                "Amazon SP-API restricts buyer PII (BuyerInfo/ShippingAddress) via Restricted "
                "Data Tokens (RDT) and does not expose cross-marketplace customer lifetime spend "
                "or return history. Requires SP-API Developer approval and LWA authorization."
            ),
            mock_mode_available=True,
        )

    def is_mock_adapter_active(self, force_mock: bool | None = None) -> bool:
        if force_mock is not None:
            return force_mock
        has_live = bool(
            self._settings.amazon_lwa_client_id and self._settings.amazon_lwa_client_secret
        )
        return self._settings.is_mock_mode or not has_live

    def build_oauth_authorization_url(
        self,
        store_identifier: str,
        store_domain: str | None,
        state: str,
        redirect_uri: str,
        scopes: list[str] | None = None,
    ) -> str:
        app_id = self._settings.amazon_app_id or "amzn1.sp.solution.mock"
        params = urlencode(
            {
                "application_id": app_id,
                "state": state,
                "redirect_uri": redirect_uri,
                "version": "beta",
            }
        )
        return f"https://sellercentral.amazon.com/apps/authorize/consent?{params}"

    def exchange_oauth_code(
        self,
        code: str,
        store_identifier: str,
        store_domain: str | None,
        redirect_uri: str,
        query_params: dict[str, str] | None = None,
        use_mock: bool = False,
    ) -> OAuthTokenBundle:
        selling_partner_id = (query_params or {}).get("selling_partner_id") or store_identifier
        if self.is_mock_adapter_active(use_mock):
            return OAuthTokenBundle(
                access_token=f"Atza|mock_{selling_partner_id}_{code[:8]}",
                refresh_token=f"Atzr|mock_{selling_partner_id}_{code[:8]}",
                token_type="Bearer",
                expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
                scopes=["sellingpartnerapi::orders", "sellingpartnerapi::reports"],
                extra={"selling_partner_id": selling_partner_id, "pii_restricted": True},
            )

        if not self._settings.amazon_lwa_client_id or not self._settings.amazon_lwa_client_secret:
            raise IntegrationError("Amazon LWA client credentials are not configured.")

        def _exchange() -> dict[str, Any]:
            with httpx.Client(timeout=self._settings.integration_request_timeout_seconds) as client:
                resp = client.post(
                    "https://api.amazon.com/auth/o2/token",
                    data={
                        "grant_type": "authorization_code",
                        "code": code,
                        "redirect_uri": redirect_uri,
                        "client_id": self._settings.amazon_lwa_client_id,
                        "client_secret": self._settings.amazon_lwa_client_secret,
                    },
                )
                resp.raise_for_status()
                return dict(resp.json())

        data = self.execute_with_retries("lwa_token_exchange", _exchange)
        expires_in = int(data.get("expires_in", 3600))
        return OAuthTokenBundle(
            access_token=str(data["access_token"]),
            refresh_token=str(data.get("refresh_token", "")),
            token_type=str(data.get("token_type", "Bearer")),
            expires_at=datetime.now(timezone.utc) + timedelta(seconds=expires_in),
            scopes=["sellingpartnerapi::orders"],
            extra={"selling_partner_id": selling_partner_id, "pii_restricted": True},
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
            return self._mock_returns_page(store_identifier, cursor)

        access_token = credentials.get("access_token")
        if not access_token:
            raise IntegrationError("Missing Amazon SP-API LWA access token.")

        endpoint = _AMAZON_REGIONAL_ENDPOINTS.get(
            self._settings.amazon_sp_api_region.lower(),
            _AMAZON_REGIONAL_ENDPOINTS["na"],
        )
        params: dict[str, Any] = {"MaxResultsPerPage": min(limit, 100)}
        if cursor:
            params["NextToken"] = cursor
        else:
            params["CreatedAfter"] = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()

        def _fetch() -> tuple[list[dict[str, Any]], str | None]:
            with httpx.Client(timeout=self._settings.integration_request_timeout_seconds) as client:
                resp = client.get(
                    f"{endpoint}/orders/v0/orders",
                    headers={"x-amz-access-token": str(access_token)},
                    params=params,
                )
                resp.raise_for_status()
                payload = resp.json().get("payload", {})
                orders = list(payload.get("Orders", []))
                next_token = payload.get("NextToken")
                return orders, next_token

        records, next_cursor = self.execute_with_retries("fetch_sp_api_orders", _fetch)
        return FetchedReturnPage(
            raw_records=records,
            next_cursor=next_cursor,
            has_more=next_cursor is not None,
            is_mock=False,
        )

    def normalize_return_event(
        self,
        raw_payload: dict[str, Any],
        store_identifier: str,
    ) -> ReturnAnalysisPayload:
        """Normalize Amazon SP-API return/order event conservatively respecting PII limits."""
        order_id = str(raw_payload.get("AmazonOrderId") or raw_payload.get("order_id") or "unknown")
        item = (raw_payload.get("OrderItems") or [{}])[0]
        return_info = raw_payload.get("ReturnInfo") or {}
        buyer = raw_payload.get("BuyerInfo") or {}
        shipping = raw_payload.get("ShippingAddress") or {}

        now = datetime.now(timezone.utc)
        order_placed = _amz_dt(raw_payload.get("PurchaseDate"), now - timedelta(days=8))
        delivered = _amz_dt(raw_payload.get("LatestDeliveryDate"), None)
        requested_at = _amz_dt(return_info.get("ReturnRequestDate"), now)
        if requested_at < order_placed:
            requested_at = order_placed

        order_total_obj = raw_payload.get("OrderTotal") or {}
        item_price_obj = item.get("ItemPrice") or {}
        currency = str(order_total_obj.get("CurrencyCode") or item_price_obj.get("CurrencyCode") or "USD")[:3].upper()
        unit_price = max(float(item_price_obj.get("Amount") or order_total_obj.get("Amount") or 30.0), 0.01)
        qty_ordered = max(int(item.get("QuantityOrdered", 1)), 1)
        qty_returned = max(min(int(return_info.get("QuantityReturned", 1)), qty_ordered), 1)
        refund_amount = max(float(return_info.get("RefundAmount", unit_price * qty_returned)), 0.0)

        # Respect Amazon PII restriction: buyer email/identity may be absent without RDT approval
        buyer_anon_id = buyer.get("BuyerEmail") or buyer.get("BuyerName") or f"masked_{order_id}"
        pii_restricted = not bool(buyer.get("BuyerEmail"))

        reason_code = str(return_info.get("ReturnReasonCode") or "other").lower()
        reason_text = str(return_info.get("CustomerComments") or "").strip()

        return ReturnAnalysisPayload(
            return_request=ReturnRequestInput(
                return_id=f"amz_{store_identifier}_{return_info.get('ReturnAuthorizationId', order_id)}",
                reason_code=_map_amazon_reason(reason_code, reason_text),
                reason_text=reason_text,
                requested_at=requested_at,
                return_channel="portal",
                evidence_photos_count=0,
                claimed_condition="wrong_item" if "wrong" in reason_code else "unknown",
                refund_method="original_payment",
                requested_refund_amount=round(refund_amount, 2),
            ),
            customer=CustomerInput(
                customer_id=f"amz_buyer_{abs(hash(str(buyer_anon_id))) % 10**10}",
                account_created_at=order_placed,
                # Do NOT fabricate cross-seller Amazon customer history when PII is restricted
                total_orders_count=1,
                total_returns_count=1,
                returns_last_30d=1,
                returns_last_90d=1,
                lifetime_spend=max(float(order_total_obj.get("Amount", unit_price)), 0.0),
                lifetime_refund_amount=round(refund_amount, 2),
                verified_email=not pii_restricted,
                country_code=str(shipping.get("CountryCode") or "US")[:3],
            ),
            order=OrderInput(
                order_id=f"amz_ord_{order_id}",
                order_placed_at=order_placed,
                delivered_at=delivered if delivered and delivered >= order_placed else None,
                total_amount=max(float(order_total_obj.get("Amount", unit_price * qty_ordered)), 0.01),
                currency=currency,
                payment_method="card",
                is_first_order=False,
                shipping_country=str(shipping.get("CountryCode") or "US")[:3],
            ),
            order_item=OrderItemInput(
                order_item_id=f"amz_item_{item.get('OrderItemId', '1')}",
                quantity_ordered=qty_ordered,
                quantity_returned=qty_returned,
                unit_price=unit_price,
            ),
            product=ProductInput(
                product_id=f"amz_asin_{item.get('ASIN', 'UNKNOWN')}",
                sku=str(item.get("SellerSKU") or item.get("ASIN") or "AMZ-UNKNOWN"),
                category=str(item.get("ProductCategory") or "marketplace_goods").lower(),
            ),
        )

    def verify_webhook_signature(self, raw_body: bytes, headers: dict[str, str]) -> bool:
        lowered = {k.lower(): v for k, v in headers.items()}
        signature = lowered.get("x-amz-spapi-signature") or lowered.get("x-trueclaim-signature")
        secret = self._settings.amazon_webhook_secret or self._settings.amazon_lwa_client_secret
        if secret:
            return verify_hmac_sha256_hex(raw_body, signature, secret)
        if self._settings.is_mock_mode and lowered.get("x-trueclaim-mock-signature") == "valid":
            return True
        return False

    def extract_webhook_event_metadata(
        self, raw_payload: dict[str, Any], headers: dict[str, str]
    ) -> tuple[str, str, str]:
        topic = str(raw_payload.get("NotificationType") or "FBA_CUSTOMER_RETURNS")
        meta = raw_payload.get("NotificationMetadata") or {}
        event_id = str(
            meta.get("NotificationId")
            or raw_payload.get("AmazonOrderId")
            or "unknown"
        )
        seller = str(
            raw_payload.get("SellerId")
            or meta.get("PublishTime")
            or "mock-amazon-seller"
        )
        return topic, event_id, seller

    @staticmethod
    def _mock_returns_page(store_identifier: str, cursor: str | None) -> FetchedReturnPage:
        now = datetime.now(timezone.utc)
        sample = {
            "AmazonOrderId": "114-3941689-8772232",
            "SellerId": store_identifier,
            "PurchaseDate": (now - timedelta(days=9)).isoformat(),
            "LatestDeliveryDate": (now - timedelta(days=5)).isoformat(),
            "OrderTotal": {"CurrencyCode": "USD", "Amount": "49.99"},
            "ShippingAddress": {"CountryCode": "US"},
            "BuyerInfo": {},  # Intentionally empty to reflect Amazon PII/RDT restriction
            "OrderItems": [
                {
                    "OrderItemId": "68828574383266",
                    "ASIN": "B08N5WRWNW",
                    "SellerSKU": "AMZ-ELEC-09",
                    "QuantityOrdered": 1,
                    "ItemPrice": {"CurrencyCode": "USD", "Amount": "49.99"},
                    "ProductCategory": "electronics",
                }
            ],
            "ReturnInfo": {
                "ReturnAuthorizationId": "RMA-AMZ-7721",
                "ReturnRequestDate": now.isoformat(),
                "QuantityReturned": 1,
                "RefundAmount": "49.99",
                "ReturnReasonCode": "WRONG_ITEM_SENT",
                "CustomerComments": "Received wrong item model in box.",
            },
        }
        return FetchedReturnPage(
            raw_records=[sample] if cursor is None else [],
            next_cursor=None,
            has_more=False,
            is_mock=True,
        )


def _amz_dt(value: Any, fallback: datetime | None) -> datetime | None:  # type: ignore[override]
    if not value:
        return fallback
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return fallback


def _map_amazon_reason(code: str, text: str) -> str:
    combined = f"{code} {text}".lower()
    if "wrong" in combined:
        return "wrong_item"
    if "size" in combined or "fit" in combined:
        return "wrong_size"
    if "defect" in combined or "damag" in combined or "broken" in combined:
        return "defective"
    return code or "other"

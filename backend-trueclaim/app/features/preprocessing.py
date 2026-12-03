"""Module 1: Data validation and preprocessing for e-commerce return payloads."""

from dataclasses import dataclass
from datetime import datetime, timezone
import re
from typing import Any

from app.core.exceptions import DataValidationError
from app.core.logging import get_logger
from app.schemas.return_data import ReturnAnalysisPayload


logger = get_logger(__name__)

_WHITESPACE_RE = re.compile(r"\s+")


def ensure_utc(dt: datetime) -> datetime:
    """Normalize naive or offset datetimes to timezone-aware UTC."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def clean_text(text: str) -> str:
    """Normalize whitespace and strip control characters from free-text input."""
    cleaned = "".join(ch if ch.isprintable() or ch in ("\n", "\t") else " " for ch in text)
    return _WHITESPACE_RE.sub(" ", cleaned).strip()


@dataclass(frozen=True)
class PreprocessedReturnRecord:
    """Validated and normalized representation of a five-entity return payload."""

    return_id: str
    customer_id: str
    order_id: str
    order_item_id: str
    product_id: str
    sku: str

    reason_code: str
    reason_text_clean: str
    language_hint: str | None
    return_channel: str
    claimed_condition: str
    refund_method: str
    evidence_photos_count: int
    requested_refund_amount: float

    requested_at: datetime
    account_created_at: datetime
    order_placed_at: datetime
    delivered_at: datetime | None

    total_orders_count: int
    total_returns_count: int
    returns_last_30d: int
    returns_last_90d: int
    lifetime_spend: float
    lifetime_refund_amount: float
    verified_email: bool
    prior_abusive_flags: int
    chargeback_count: int
    customer_country: str

    order_total_amount: float
    currency: str
    payment_method: str
    order_discount_amount: float
    is_first_order: bool
    shipping_country: str
    express_shipping: bool

    quantity_ordered: int
    quantity_returned: int
    unit_price: float
    item_discount_applied: float
    is_final_sale: bool
    was_gift: bool

    product_category: str
    product_subcategory: str | None
    product_brand: str | None
    unit_cost: float | None
    historical_return_rate: float | None
    historical_defect_rate: float | None
    historical_fit_issue_rate: float | None
    is_high_value_item: bool
    fragile: bool

    validation_warnings: tuple[str, ...]
    raw_summary: dict[str, Any]


class ReturnPreprocessor:
    """Validates cross-entity business constraints and normalizes return records."""

    def preprocess(self, payload: ReturnAnalysisPayload) -> PreprocessedReturnRecord:
        """Validate and normalize a ReturnAnalysisPayload into PreprocessedReturnRecord."""
        rr = payload.return_request
        cust = payload.customer
        order = payload.order
        item = payload.order_item
        prod = payload.product

        requested_at = ensure_utc(rr.requested_at)
        account_created_at = ensure_utc(cust.account_created_at)
        order_placed_at = ensure_utc(order.order_placed_at)
        delivered_at = ensure_utc(order.delivered_at) if order.delivered_at else None

        if order_placed_at < account_created_at:
            # Allow slight clock skew (up to 5 minutes) for guest-to-account checkout flows,
            # otherwise raise explicit validation error.
            skew_seconds = (account_created_at - order_placed_at).total_seconds()
            if skew_seconds > 300:
                raise DataValidationError(
                    "order.order_placed_at cannot precede customer.account_created_at by more than 5 minutes.",
                    details={"skew_seconds": round(skew_seconds, 2)},
                )

        if requested_at < order_placed_at:
            raise DataValidationError(
                "return_request.requested_at cannot precede order.order_placed_at."
            )

        warnings: list[str] = []

        item_gross_returned = item.unit_price * item.quantity_returned
        if rr.requested_refund_amount > item_gross_returned * 1.25 and rr.requested_refund_amount > order.total_amount:
            warnings.append("requested_refund_exceeds_order_and_item_value")

        if cust.lifetime_refund_amount > cust.lifetime_spend and cust.lifetime_spend > 0:
            warnings.append("lifetime_refund_exceeds_lifetime_spend")

        if delivered_at is not None and requested_at < delivered_at:
            warnings.append("return_requested_before_recorded_delivery")

        cleaned_text = clean_text(rr.reason_text)
        normalized_reason_code = rr.reason_code.strip().lower().replace(" ", "_")

        logger.debug(
            "Preprocessed return record",
            extra={
                "return_id": rr.return_id,
                "warnings_count": len(warnings),
            },
        )

        return PreprocessedReturnRecord(
            return_id=rr.return_id,
            customer_id=cust.customer_id,
            order_id=order.order_id,
            order_item_id=item.order_item_id,
            product_id=prod.product_id,
            sku=prod.sku,
            reason_code=normalized_reason_code,
            reason_text_clean=cleaned_text,
            language_hint=rr.language.lower() if rr.language else None,
            return_channel=rr.return_channel,
            claimed_condition=rr.claimed_condition,
            refund_method=rr.refund_method,
            evidence_photos_count=rr.evidence_photos_count,
            requested_refund_amount=float(rr.requested_refund_amount),
            requested_at=requested_at,
            account_created_at=account_created_at,
            order_placed_at=order_placed_at,
            delivered_at=delivered_at,
            total_orders_count=cust.total_orders_count,
            total_returns_count=cust.total_returns_count,
            returns_last_30d=cust.returns_last_30d,
            returns_last_90d=cust.returns_last_90d,
            lifetime_spend=float(cust.lifetime_spend),
            lifetime_refund_amount=float(cust.lifetime_refund_amount),
            verified_email=cust.verified_email,
            prior_abusive_flags=cust.prior_abusive_flags,
            chargeback_count=cust.chargeback_count,
            customer_country=cust.country_code,
            order_total_amount=float(order.total_amount),
            currency=order.currency,
            payment_method=order.payment_method,
            order_discount_amount=float(order.discount_amount),
            is_first_order=order.is_first_order,
            shipping_country=order.shipping_country,
            express_shipping=order.express_shipping,
            quantity_ordered=item.quantity_ordered,
            quantity_returned=item.quantity_returned,
            unit_price=float(item.unit_price),
            item_discount_applied=float(item.discount_applied),
            is_final_sale=item.is_final_sale,
            was_gift=item.was_gift,
            product_category=prod.category.strip().lower(),
            product_subcategory=prod.subcategory.strip().lower() if prod.subcategory else None,
            product_brand=prod.brand.strip() if prod.brand else None,
            unit_cost=float(prod.unit_cost) if prod.unit_cost is not None else None,
            historical_return_rate=prod.historical_return_rate,
            historical_defect_rate=prod.historical_defect_rate,
            historical_fit_issue_rate=prod.historical_fit_issue_rate,
            is_high_value_item=prod.is_high_value_item,
            fragile=prod.fragile,
            validation_warnings=tuple(warnings),
            raw_summary={
                "return_id": rr.return_id,
                "customer_id": cust.customer_id,
                "order_id": order.order_id,
                "product_id": prod.product_id,
            },
        )

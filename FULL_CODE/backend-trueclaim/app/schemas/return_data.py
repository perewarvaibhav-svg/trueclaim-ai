"""Pydantic v2 schemas for e-commerce return, customer, order, item, and product inputs."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class ReturnRequestInput(BaseModel):
    """Details of the customer's return request."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    return_id: str = Field(..., min_length=1, max_length=128)
    reason_code: str = Field(default="general_return", min_length=1, max_length=64)
    reason_text: str = Field(default="", max_length=4000)
    language: str | None = Field(default=None, min_length=2, max_length=10)
    requested_at: datetime
    return_channel: Literal["portal", "support_ticket", "mobile_app", "api", "in_store"] = "portal"
    evidence_photos_count: int = Field(default=0, ge=0, le=50)
    claimed_condition: Literal[
        "unopened", "opened_unused", "defective", "damaged", "used", "wrong_item", "unknown"
    ] = "unknown"
    refund_method: Literal["original_payment", "store_credit", "exchange"] = "original_payment"
    requested_refund_amount: float = Field(..., ge=0.0)
    fulfilment_centre: str | None = Field(default=None, max_length=64)
    days_since_delivery: int | None = Field(default=None, ge=0)
    cust_same_text_before: int = Field(default=0, ge=0)
    cust_max_text_sim_before: float = Field(default=0.0, ge=0.0, le=1.0)
    cust_prior_late_returns: int = Field(default=0, ge=0)
    cust_prior_avg_price: float | None = Field(default=None)


class CustomerInput(BaseModel):
    """Customer profile and historical return metrics."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    customer_id: str = Field(..., min_length=1, max_length=128)
    account_created_at: datetime
    total_orders_count: int = Field(..., ge=0)
    total_returns_count: int = Field(..., ge=0)
    returns_last_30d: int = Field(default=0, ge=0)
    returns_last_90d: int = Field(default=0, ge=0)
    lifetime_spend: float = Field(..., ge=0.0)
    lifetime_refund_amount: float = Field(default=0.0, ge=0.0)
    verified_email: bool = True
    prior_abusive_flags: int = Field(default=0, ge=0)
    chargeback_count: int = Field(default=0, ge=0)
    country_code: str = Field(default="IN", min_length=2, max_length=3)
    city_tier: int | str | None = Field(default=None)
    prior_return_rate: float | None = Field(default=None, ge=0.0, le=1.0)

    @field_validator("country_code")
    @classmethod
    def uppercase_country(cls, v: str) -> str:
        return v.upper()

    @model_validator(mode="after")
    def check_return_windows(self) -> "CustomerInput":
        if self.returns_last_30d > self.returns_last_90d:
            raise ValueError("returns_last_30d cannot exceed returns_last_90d.")
        if self.returns_last_90d > self.total_returns_count:
            raise ValueError("returns_last_90d cannot exceed total_returns_count.")
        return self


class OrderInput(BaseModel):
    """Order-level context for the return."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    order_id: str = Field(..., min_length=1, max_length=128)
    order_placed_at: datetime
    delivered_at: datetime | None = None
    total_amount: float = Field(..., gt=0.0)
    currency: str = Field(default="INR", min_length=3, max_length=3)
    payment_method: str = Field(default="card", min_length=2, max_length=32)
    discount_amount: float = Field(default=0.0, ge=0.0)
    is_first_order: bool = False
    shipping_country: str = Field(default="IN", min_length=2, max_length=3)
    express_shipping: bool = False
    items_in_order: int | None = Field(default=None, ge=1)
    delivery_days: int | None = Field(default=None, ge=0)
    discount_pct: float | None = Field(default=None, ge=0.0, le=100.0)
    returned_items_same_order: int | None = Field(default=None, ge=1)
    distinct_sizes_returned_order: int | None = Field(default=None, ge=1)

    @field_validator("payment_method")
    @classmethod
    def validate_payment_method(cls, v: str) -> str:
        allowed = {
            "card": "card",
            "cod": "cod",
            "upi": "upi",
            "wallet": "wallet",
            "netbanking": "netbanking",
            "bnpl": "bnpl",
            "bank_transfer": "bank_transfer",
            "gift_card": "gift_card",
        }
        key = v.strip().lower().replace(" ", "_")
        if key not in allowed:
            raise ValueError(f"Unsupported payment_method '{v}'.")
        return allowed[key]

    @field_validator("currency", "shipping_country")
    @classmethod
    def uppercase_codes(cls, v: str) -> str:
        return v.upper()

    @model_validator(mode="after")
    def check_order_dates(self) -> "OrderInput":
        if self.delivered_at is not None and self.delivered_at < self.order_placed_at:
            raise ValueError("delivered_at cannot be earlier than order_placed_at.")
        return self


class OrderItemInput(BaseModel):
    """Line-item details for the returned product."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    order_item_id: str = Field(..., min_length=1, max_length=128)
    quantity_ordered: int = Field(..., ge=1)
    quantity_returned: int = Field(..., ge=1)
    unit_price: float = Field(..., gt=0.0)
    discount_applied: float = Field(default=0.0, ge=0.0)
    size_ordered: str | None = Field(default=None, max_length=32)
    color_ordered: str | None = Field(default=None, max_length=64)
    is_final_sale: bool = False
    was_gift: bool = False

    @model_validator(mode="after")
    def check_quantities(self) -> "OrderItemInput":
        if self.quantity_returned > self.quantity_ordered:
            raise ValueError("quantity_returned cannot exceed quantity_ordered.")
        return self


class ProductInput(BaseModel):
    """Product catalog metadata and historical quality/return benchmarks."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    product_id: str = Field(..., min_length=1, max_length=128)
    sku: str = Field(..., min_length=1, max_length=128)
    category: str = Field(..., min_length=1, max_length=128)
    subcategory: str | None = Field(default=None, max_length=128)
    brand: str | None = Field(default=None, max_length=128)
    unit_cost: float | None = Field(default=None, ge=0.0)
    historical_return_rate: float | None = Field(default=None, ge=0.0, le=1.0)
    historical_defect_rate: float | None = Field(default=None, ge=0.0, le=1.0)
    historical_fit_issue_rate: float | None = Field(default=None, ge=0.0, le=1.0)
    historical_wrong_item_rate: float | None = Field(default=None, ge=0.0, le=1.0)
    historical_returns_count: int | None = Field(default=None, ge=0)
    fabric: str | None = Field(default=None, max_length=64)
    fit_type: str | None = Field(default=None, max_length=64)
    size_chart_mean_dev_cm: float | None = Field(default=None)
    is_high_value_item: bool = False
    fragile: bool = False


class RequestMetadata(BaseModel):
    """Optional integration metadata (e.g., from n8n WF-03 or Next.js)."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    source_system: str | None = Field(default=None, max_length=64)
    correlation_id: str | None = Field(default=None, max_length=128)
    workflow_id: str | None = Field(default=None, max_length=64)
    persist_result: bool = True


class ReturnAnalysisPayload(BaseModel):
    """Composite 5-entity payload required for return intelligence analysis."""

    model_config = ConfigDict(extra="forbid")

    return_request: ReturnRequestInput
    customer: CustomerInput
    order: OrderInput
    order_item: OrderItemInput
    product: ProductInput
    metadata: RequestMetadata | None = None

    @model_validator(mode="after")
    def check_cross_entity_consistency(self) -> "ReturnAnalysisPayload":
        if self.return_request.requested_at < self.order.order_placed_at:
            raise ValueError("return_request.requested_at cannot precede order.order_placed_at.")
        return self

"""Module 2: Structured feature engineering for CatBoost and SHAP."""

from dataclasses import dataclass
from typing import Any

import pandas as pd

from app.features.behavioural import BehaviouralAnalysisResult
from app.features.preprocessing import PreprocessedReturnRecord
from app.schemas.prediction import NLPFindings


# Canonical ordered feature schema expected by CatBoost and SHAP
NUMERIC_FEATURES: tuple[str, ...] = (
    "requested_refund_amount",
    "order_total_amount",
    "unit_price",
    "quantity_ordered",
    "quantity_returned",
    "quantity_return_ratio",
    "refund_to_order_ratio",
    "refund_to_item_value_ratio",
    "order_discount_share",
    "evidence_photos_count",
    "days_since_order",
    "hours_since_delivery",
    "account_age_days",
    "total_orders_count",
    "total_returns_count",
    "returns_last_30d",
    "returns_last_90d",
    "customer_return_rate",
    "refund_to_spend_ratio",
    "recent_30d_velocity_ratio",
    "prior_abusive_flags",
    "chargeback_count",
    "behavioural_risk_score",
    "product_historical_return_rate",
    "product_historical_defect_rate",
    "product_historical_fit_issue_rate",
    "nlp_text_length",
    "nlp_word_count",
    "nlp_risk_score",
    "is_first_order",
    "is_final_sale",
    "was_gift",
    "is_high_value_item",
    "fragile",
    "verified_email",
    "express_shipping",
    "cross_border_order",
)

CATEGORICAL_FEATURES: tuple[str, ...] = (
    "reason_code",
    "return_channel",
    "claimed_condition",
    "refund_method",
    "payment_method",
    "product_category",
    "currency",
)

FEATURE_COLUMNS: tuple[str, ...] = NUMERIC_FEATURES + CATEGORICAL_FEATURES


@dataclass(frozen=True)
class EngineeredFeatures:
    """Single-row DataFrame plus raw dictionary representation."""

    dataframe: pd.DataFrame
    feature_dict: dict[str, Any]


class StructuredFeatureEngineer:
    """Builds model-ready structured features from validated domain entities."""

    def build_features(
        self,
        record: PreprocessedReturnRecord,
        behavioural: BehaviouralAnalysisResult,
        nlp_findings: NLPFindings | None = None,
    ) -> EngineeredFeatures:
        item_gross_returned = max(record.unit_price * record.quantity_returned, 1e-6)
        order_total = max(record.order_total_amount, 1e-6)

        days_since_order = max(
            (record.requested_at - record.order_placed_at).total_seconds() / 86400.0,
            0.0,
        )
        if record.delivered_at is not None:
            hours_since_delivery = (
                record.requested_at - record.delivered_at
            ).total_seconds() / 3600.0
        else:
            hours_since_delivery = -1.0

        feature_dict: dict[str, Any] = {
            "requested_refund_amount": float(record.requested_refund_amount),
            "order_total_amount": float(record.order_total_amount),
            "unit_price": float(record.unit_price),
            "quantity_ordered": int(record.quantity_ordered),
            "quantity_returned": int(record.quantity_returned),
            "quantity_return_ratio": float(record.quantity_returned / max(record.quantity_ordered, 1)),
            "refund_to_order_ratio": float(record.requested_refund_amount / order_total),
            "refund_to_item_value_ratio": float(record.requested_refund_amount / item_gross_returned),
            "order_discount_share": float(record.order_discount_amount / order_total),
            "evidence_photos_count": int(record.evidence_photos_count),
            "days_since_order": float(round(days_since_order, 4)),
            "hours_since_delivery": float(round(hours_since_delivery, 4)),
            "account_age_days": float(behavioural.account_age_days),
            "total_orders_count": int(record.total_orders_count),
            "total_returns_count": int(record.total_returns_count),
            "returns_last_30d": int(record.returns_last_30d),
            "returns_last_90d": int(record.returns_last_90d),
            "customer_return_rate": float(behavioural.customer_return_rate),
            "refund_to_spend_ratio": float(behavioural.refund_to_spend_ratio),
            "recent_30d_velocity_ratio": float(behavioural.recent_30d_velocity_ratio),
            "prior_abusive_flags": int(record.prior_abusive_flags),
            "chargeback_count": int(record.chargeback_count),
            "behavioural_risk_score": float(behavioural.behavioural_risk_score),
            "product_historical_return_rate": (
                float(record.historical_return_rate)
                if record.historical_return_rate is not None
                else -1.0
            ),
            "product_historical_defect_rate": (
                float(record.historical_defect_rate)
                if record.historical_defect_rate is not None
                else -1.0
            ),
            "product_historical_fit_issue_rate": (
                float(record.historical_fit_issue_rate)
                if record.historical_fit_issue_rate is not None
                else -1.0
            ),
            "nlp_text_length": int(nlp_findings.text_length if nlp_findings else len(record.reason_text_clean)),
            "nlp_word_count": int(
                nlp_findings.word_count
                if nlp_findings
                else (len(record.reason_text_clean.split()) if record.reason_text_clean else 0)
            ),
            "nlp_risk_score": (
                float(nlp_findings.nlp_risk_score)
                if nlp_findings and nlp_findings.nlp_risk_score is not None
                else -1.0
            ),
            "is_first_order": int(record.is_first_order),
            "is_final_sale": int(record.is_final_sale),
            "was_gift": int(record.was_gift),
            "is_high_value_item": int(record.is_high_value_item),
            "fragile": int(record.fragile),
            "verified_email": int(record.verified_email),
            "express_shipping": int(record.express_shipping),
            "cross_border_order": int(record.customer_country != record.shipping_country),
            # Categorical string features
            "reason_code": record.reason_code,
            "return_channel": record.return_channel,
            "claimed_condition": record.claimed_condition,
            "refund_method": record.refund_method,
            "payment_method": record.payment_method,
            "product_category": record.product_category,
            "currency": record.currency,
        }

        df = pd.DataFrame([feature_dict], columns=list(FEATURE_COLUMNS))
        return EngineeredFeatures(dataframe=df, feature_dict=feature_dict)

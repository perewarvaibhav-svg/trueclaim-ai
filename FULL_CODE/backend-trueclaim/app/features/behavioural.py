"""Module 5: Customer behavioural analysis and non-punitive risk indicators."""

from dataclasses import dataclass

from app.core.constants import RETURN_CLASSES
from app.features.preprocessing import PreprocessedReturnRecord
from app.schemas.prediction import RiskIndicator


@dataclass(frozen=True)
class BehaviouralAnalysisResult:
    """Derived customer behavioural metrics, indicators, and soft class priors."""

    customer_return_rate: float
    refund_to_spend_ratio: float
    recent_30d_velocity_ratio: float
    account_age_days: float
    behavioural_risk_score: float
    behavioural_class_priors: dict[str, float]
    indicators: list[RiskIndicator]


class CustomerBehaviouralAnalyzer:
    """Computes interpretable customer return behaviour signals.

    All outputs are risk indicators for downstream fusion and human review,
    never automated rejection determinations.
    """

    def analyze(self, record: PreprocessedReturnRecord) -> BehaviouralAnalysisResult:
        orders_denom = max(record.total_orders_count, 1)
        customer_return_rate = min(record.total_returns_count / orders_denom, 1.0)

        spend_denom = max(record.lifetime_spend, 1.0)
        refund_to_spend_ratio = min(record.lifetime_refund_amount / spend_denom, 2.0)

        velocity_denom = max(record.returns_last_90d, 1)
        recent_30d_velocity_ratio = (
            min(record.returns_last_30d / velocity_denom, 1.0)
            if record.returns_last_90d > 0
            else 0.0
        )

        account_age_days = max(
            (record.requested_at - record.account_created_at).total_seconds() / 86400.0,
            0.0,
        )

        indicators: list[RiskIndicator] = []
        risk_points = 0.0

        if record.prior_abusive_flags > 0:
            risk_points += min(0.25 + 0.10 * (record.prior_abusive_flags - 1), 0.45)
            indicators.append(
                RiskIndicator(
                    code="PRIOR_ABUSE_FLAGS",
                    category="behavioural",
                    severity="high" if record.prior_abusive_flags >= 2 else "medium",
                    description="Customer account has prior flagged return-abuse reviews.",
                    value=record.prior_abusive_flags,
                )
            )

        if record.chargeback_count > 0:
            risk_points += min(0.15 * record.chargeback_count, 0.30)
            indicators.append(
                RiskIndicator(
                    code="PRIOR_CHARGEBACKS",
                    category="behavioural",
                    severity="high",
                    description="Account has historical payment chargeback events.",
                    value=record.chargeback_count,
                )
            )

        if record.total_orders_count >= 3 and customer_return_rate >= 0.50:
            risk_points += 0.20
            indicators.append(
                RiskIndicator(
                    code="ELEVATED_RETURN_RATE",
                    category="behavioural",
                    severity="medium",
                    description="Historical return frequency exceeds 50% of orders.",
                    value=round(customer_return_rate, 4),
                )
            )

        if record.returns_last_30d >= 3:
            risk_points += 0.15
            indicators.append(
                RiskIndicator(
                    code="HIGH_30D_RETURN_VELOCITY",
                    category="behavioural",
                    severity="medium",
                    description="Multiple returns initiated within the last 30 days.",
                    value=record.returns_last_30d,
                )
            )

        if account_age_days < 14.0 and record.is_high_value_item:
            risk_points += 0.15
            indicators.append(
                RiskIndicator(
                    code="NEW_ACCOUNT_HIGH_VALUE_RETURN",
                    category="behavioural",
                    severity="medium",
                    description="Recently created account returning a high-value item.",
                    value=round(account_age_days, 1),
                )
            )

        if not record.verified_email:
            risk_points += 0.08
            indicators.append(
                RiskIndicator(
                    code="UNVERIFIED_EMAIL",
                    category="behavioural",
                    severity="low",
                    description="Customer email address is unverified.",
                    value=False,
                )
            )

        if record.is_final_sale:
            risk_points += 0.10
            indicators.append(
                RiskIndicator(
                    code="FINAL_SALE_ITEM_RETURN",
                    category="order",
                    severity="medium",
                    description="Return requested on an item marked final sale.",
                    value=True,
                )
            )

        if "return_requested_before_recorded_delivery" in record.validation_warnings:
            risk_points += 0.10
            indicators.append(
                RiskIndicator(
                    code="PRE_DELIVERY_RETURN_REQUEST",
                    category="data_consistency",
                    severity="low",
                    description="Return timestamp precedes recorded delivery timestamp.",
                    value=True,
                )
            )

        behavioural_risk_score = round(min(max(risk_points, 0.0), 1.0), 6)

        # Construct normalized soft behavioural priors over the 4 return classes
        abuse_prior = 0.10 + 0.65 * behavioural_risk_score
        remaining = max(1.0 - abuse_prior, 0.0)
        genuine_each = remaining / 3.0
        priors = {
            RETURN_CLASSES[0]: round(abuse_prior, 6),
            RETURN_CLASSES[1]: round(genuine_each, 6),
            RETURN_CLASSES[2]: round(genuine_each, 6),
            RETURN_CLASSES[3]: round(genuine_each, 6),
        }
        # Re-normalize exactly to 1.0
        total = sum(priors.values())
        priors = {k: v / total for k, v in priors.items()}

        return BehaviouralAnalysisResult(
            customer_return_rate=round(customer_return_rate, 6),
            refund_to_spend_ratio=round(refund_to_spend_ratio, 6),
            recent_30d_velocity_ratio=round(recent_30d_velocity_ratio, 6),
            account_age_days=round(account_age_days, 2),
            behavioural_risk_score=behavioural_risk_score,
            behavioural_class_priors=priors,
            indicators=indicators,
        )

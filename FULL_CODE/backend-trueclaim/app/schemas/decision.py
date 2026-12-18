"""Pydantic v2 schemas for explainability and decision evaluation."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.core.constants import DecisionAction, ExplanationStatus, ReturnClass


class ShapFeatureContribution(BaseModel):
    """Single feature's SHAP contribution toward a target class."""

    model_config = ConfigDict(extra="forbid")

    feature: str
    value: float | str | bool | None = None
    shap_value: float
    impact_direction: Literal["increases_risk", "decreases_risk", "neutral"]
    description: str | None = None


class ShapExplanationsOutput(BaseModel):
    """Structured SHAP explanation payload."""

    model_config = ConfigDict(extra="forbid")

    explanation_status: ExplanationStatus
    is_mock: bool = False
    target_class: ReturnClass | None = None
    base_value: float | None = None
    top_features: list[ShapFeatureContribution] = Field(default_factory=list)
    summary: str


class ActionCostBreakdown(BaseModel):
    """Expected cost for a single candidate decision action."""

    model_config = ConfigDict(extra="forbid")

    action: DecisionAction
    expected_cost: float = Field(..., ge=0.0)


class DecisionEvaluationResult(BaseModel):
    """Output from the cost-sensitive expected-cost minimisation engine."""

    model_config = ConfigDict(extra="forbid")

    recommended_action: DecisionAction | None = None
    expected_cost: float | None = None
    action_expected_costs: list[ActionCostBreakdown] = Field(default_factory=list)
    decision_engine_version: str
    cost_matrix_version: str
    currency: str
    human_review_required: bool = True
    policy_note: str
    rationale: str

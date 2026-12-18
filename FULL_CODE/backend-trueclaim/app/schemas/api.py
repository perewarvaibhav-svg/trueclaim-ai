"""Pydantic v2 schemas for standalone decision evaluation, explanations, insights, health, and model info."""

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.core.constants import DecisionAction, ModelStatus, NLPStatus, PredictionStatus, ReturnClass, RuntimeMode
from app.schemas.common import ClassProbabilities
from app.schemas.decision import ActionCostBreakdown, ShapExplanationsOutput
from app.schemas.return_data import ReturnAnalysisPayload


class DecisionEvaluateRequest(BaseModel):
    """Request schema for POST /api/v1/decisions/evaluate."""

    model_config = ConfigDict(extra="forbid")

    class_probabilities: ClassProbabilities
    prediction_status: PredictionStatus = PredictionStatus.TRAINED
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    cost_matrix_override: dict[DecisionAction, dict[ReturnClass, float]] | None = None

    @model_validator(mode="after")
    def validate_override_costs(self) -> "DecisionEvaluateRequest":
        if self.cost_matrix_override is not None:
            for action in DecisionAction:
                if action not in self.cost_matrix_override:
                    raise ValueError(f"cost_matrix_override missing action '{action.value}'.")
                for cls in ReturnClass:
                    if cls not in self.cost_matrix_override[action]:
                        raise ValueError(
                            f"cost_matrix_override[{action.value}] missing class '{cls.value}'."
                        )
                    if self.cost_matrix_override[action][cls] < 0:
                        raise ValueError("Cost matrix values must be non-negative.")
        return self


class DecisionEvaluateResponse(BaseModel):
    """Response schema for POST /api/v1/decisions/evaluate."""

    model_config = ConfigDict(extra="forbid")

    recommended_action: DecisionAction
    expected_cost: float = Field(..., ge=0.0)
    action_expected_costs: list[ActionCostBreakdown]
    decision_engine_version: str
    cost_matrix_version: str
    currency: str
    human_review_required: bool
    policy_note: str
    rationale: str
    request_id: str | None = None


class ExplanationGenerateRequest(BaseModel):
    """Request schema for POST /api/v1/explanations/generate."""

    model_config = ConfigDict(extra="forbid")

    prediction_id: str | None = Field(default=None, min_length=1, max_length=128)
    payload: ReturnAnalysisPayload | None = None
    target_class: ReturnClass | None = None
    top_k: int = Field(default=8, ge=1, le=30)

    @model_validator(mode="after")
    def require_source(self) -> "ExplanationGenerateRequest":
        if self.prediction_id is None and self.payload is None:
            raise ValueError("Either 'prediction_id' or 'payload' must be provided.")
        return self


class ExplanationGenerateResponse(BaseModel):
    """Response schema for POST /api/v1/explanations/generate."""

    model_config = ConfigDict(extra="forbid")

    prediction_id: str | None = None
    model_version: str
    explanations: ShapExplanationsOutput
    request_id: str | None = None
    generated_at: datetime


class ProductInsightsResponse(BaseModel):
    """Response schema for GET /api/v1/products/{product_id}/insights."""

    model_config = ConfigDict(extra="forbid")

    product_id: str
    insight_status: str
    data_sufficiency: str
    total_analyzed_returns: int = Field(ge=0)
    class_distribution: dict[str, int] = Field(default_factory=dict)
    average_abuse_probability: float | None = None
    dominant_genuine_issue: str | None = None
    quality_defect_share: float | None = None
    fit_issue_share: float | None = None
    wrong_item_share: float | None = None
    abusive_signal_share: float | None = None
    top_nlp_themes: list[str] = Field(default_factory=list)
    recommended_product_actions: list[str] = Field(default_factory=list)
    notes: str
    generated_at: datetime
    request_id: str | None = None


class HealthResponse(BaseModel):
    """Response schema for GET /health."""

    model_config = ConfigDict(extra="forbid")

    status: str
    service: str
    version: str
    environment: str
    runtime_mode: RuntimeMode
    model_status: ModelStatus
    nlp_status: NLPStatus
    cost_matrix_loaded: bool
    persistence_backend: str
    supabase_configured: bool
    timestamp: datetime
    request_id: str | None = None


class ModelInfoResponse(BaseModel):
    """Response schema for GET /api/v1/model/info."""

    model_config = ConfigDict(extra="forbid")

    model_version: str
    model_status: ModelStatus
    runtime_mode: RuntimeMode
    is_trained: bool
    artifact_path: str
    artifact_exists: bool
    classes: list[str]
    feature_names: list[str]
    calibration_method: str | None = None
    calibrator_exists: bool
    nlp_model_name: str
    nlp_status: NLPStatus
    decision_engine_version: str
    cost_matrix_version: str | None = None
    evaluation_metrics: dict[str, Any] | None = None
    trained_at: datetime | None = None
    llm_provider: str | None = None
    llm_model: str | None = None
    llm_fallback_models: list[str] = Field(default_factory=list)
    llm_available_models: list[str] = Field(default_factory=list)
    llm_configured: bool = False
    notes: str
    request_id: str | None = None

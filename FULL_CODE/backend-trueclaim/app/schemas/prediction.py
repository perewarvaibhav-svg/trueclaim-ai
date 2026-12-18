"""Pydantic v2 schemas for NLP findings, predictions, and batch endpoints."""

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.core.constants import NLPStatus, PredictionStatus, ReturnClass
from app.schemas.common import ClassProbabilities
from app.schemas.decision import ActionCostBreakdown, DecisionAction, ShapExplanationsOutput
from app.schemas.return_data import ReturnAnalysisPayload


class NLPFindings(BaseModel):
    """Structured findings from the multilingual NLP return-reason analyzer."""

    model_config = ConfigDict(extra="forbid")

    nlp_status: NLPStatus
    is_mock: bool = False
    model_name: str
    detected_language: str | None = None
    script_type: str | None = None
    text_length: int = Field(default=0, ge=0)
    word_count: int = Field(default=0, ge=0)
    has_meaningful_text: bool = False
    inferred_reason_theme: str | None = None
    reason_code_consistency: str | None = None
    sentiment_signal: str | None = None
    nlp_risk_score: float | None = Field(default=None, ge=0.0, le=1.0)
    class_signal_scores: ClassProbabilities | None = None
    key_phrases: list[str] = Field(default_factory=list)
    notes: str | None = None


class RiskIndicator(BaseModel):
    """Interpretable non-punitive risk indicator derived from features/behaviour/NLP."""

    model_config = ConfigDict(extra="forbid")

    code: str
    category: str
    severity: str
    description: str
    value: Any = None


class PredictionAnalyzeRequest(ReturnAnalysisPayload):
    """Request schema for POST /api/v1/predictions/analyze."""


class PredictionAnalyzeResponse(BaseModel):
    """Response schema for POST /api/v1/predictions/analyze."""

    model_config = ConfigDict(extra="forbid")

    prediction_id: str
    model_version: str
    prediction_status: PredictionStatus
    is_mock: bool = False
    predicted_class: ReturnClass | None = None
    class_probabilities: ClassProbabilities | None = None
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    risk_indicators: list[RiskIndicator] = Field(default_factory=list)
    nlp_findings: NLPFindings
    shap_explanations: ShapExplanationsOutput
    recommended_action: DecisionAction | None = None
    expected_cost: float | None = Field(default=None, ge=0.0)
    action_expected_costs: list[ActionCostBreakdown] = Field(default_factory=list)
    decision_engine_version: str
    human_review_required: bool
    policy_note: str
    status_message: str | None = None
    request_id: str | None = None
    analyzed_at: datetime
    metadata: dict[str, Any] | None = None


class BatchPredictionRequest(BaseModel):
    """Request schema for POST /api/v1/predictions/batch."""

    model_config = ConfigDict(extra="forbid")

    items: list[PredictionAnalyzeRequest] = Field(..., min_length=1, max_length=100)


class BatchPredictionItemResult(BaseModel):
    """Per-item result inside batch prediction response."""

    model_config = ConfigDict(extra="forbid")

    index: int
    return_id: str
    status: str
    prediction: PredictionAnalyzeResponse | None = None
    error: str | None = None


class BatchPredictionResponse(BaseModel):
    """Response schema for POST /api/v1/predictions/batch."""

    model_config = ConfigDict(extra="forbid")

    batch_id: str
    total_items: int
    succeeded: int
    failed: int
    prediction_status: PredictionStatus
    results: list[BatchPredictionItemResult]
    processed_at: datetime

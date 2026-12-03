"""Pydantic v2 schemas for Investigations, Evidence Chain, Dossiers, Fairness, Adaptive Evidence, and Counterfactuals."""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.core.constants import DecisionAction, PredictionStatus, ReturnClass
from app.db.models import (
    AgentExecutionMode,
    EvidenceRequestStatus,
    EvidenceSource,
    EvidenceType,
    InspectionOutcome,
    InvestigationStatus,
)
from app.schemas.common import ClassProbabilities
from app.schemas.return_data import ReturnAnalysisPayload


# ----------------------------------------------------------------------
# A. Automated Return Investigation Agent Schemas
# ----------------------------------------------------------------------
class InvestigationCreateRequest(BaseModel):
    """Request to launch an Automated Return Investigation for a return or prediction."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    return_id: str = Field(..., min_length=1, max_length=128)
    prediction_id: str | None = Field(default=None, max_length=128)
    payload: ReturnAnalysisPayload | None = None
    trigger_reason: str = Field(
        default="suspicious_or_ambiguous_claim", min_length=1, max_length=512
    )
    include_counterfactual_probe: bool = True
    assigned_reviewer_id: str | None = Field(default=None, max_length=128)


class InvestigationToolTraceItem(BaseModel):
    """Single tool invocation executed by the investigation agent."""

    model_config = ConfigDict(extra="forbid")

    step: int
    tool_name: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    summary: str


class InvestigationReportPublic(BaseModel):
    """Structured investigation report returned by API."""

    model_config = ConfigDict(extra="forbid")

    id: str
    investigation_id: str
    return_id: str
    agent_execution_mode: AgentExecutionMode
    executive_summary: str
    risk_assessment: str
    supporting_signals: list[str]
    mitigating_signals: list[str]
    evidence_gaps: list[str]
    recommended_next_steps: list[str]
    escalation_recommended: bool
    human_review_required: bool
    created_at: datetime


class InvestigationPublic(BaseModel):
    """Full investigation state with reports and tool trace."""

    model_config = ConfigDict(extra="forbid")

    id: str
    organization_id: str
    return_id: str
    prediction_id: str | None = None
    order_id: str | None = None
    customer_id: str | None = None
    product_id: str | None = None
    status: InvestigationStatus
    trigger_reason: str
    agent_execution_mode: AgentExecutionMode
    llm_provider: str | None = None
    llm_model: str | None = None
    human_review_required: bool
    assigned_reviewer_id: str | None = None
    tool_trace: list[InvestigationToolTraceItem] = Field(default_factory=list)
    latest_report: InvestigationReportPublic | None = None
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None = None
    request_id: str | None = None


class InvestigationReviewUpdateRequest(BaseModel):
    """Human reviewer update on an investigation."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    status: InvestigationStatus
    reviewer_id: str = Field(..., min_length=1, max_length=128)
    decision_action: DecisionAction | None = None
    notes: str = Field(..., min_length=1, max_length=2000)


class InvestigationListResponse(BaseModel):
    """List of investigations scoped to the organization."""

    model_config = ConfigDict(extra="forbid")

    organization_id: str
    investigations: list[InvestigationPublic]
    total: int
    request_id: str | None = None


# ----------------------------------------------------------------------
# B & D. Evidence Chain & Adaptive Evidence Collection Schemas
# ----------------------------------------------------------------------
class EvidenceRecordCreateRequest(BaseModel):
    """Add a timestamped evidence item to a return's chain of custody."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    return_id: str = Field(..., min_length=1, max_length=128)
    prediction_id: str | None = Field(default=None, max_length=128)
    investigation_id: str | None = Field(default=None, max_length=128)
    evidence_type: EvidenceType
    source: EvidenceSource
    title: str = Field(..., min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=2000)
    storage_uri: str | None = Field(default=None, max_length=1024)
    sha256_checksum: str | None = Field(default=None, max_length=128)
    captured_at: datetime | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    fulfill_request_id: str | None = Field(default=None, max_length=128)


class EvidenceInspectRequest(BaseModel):
    """Record warehouse/agent inspection outcome for an evidence item."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    inspection_outcome: InspectionOutcome
    inspector_id: str = Field(..., min_length=1, max_length=128)
    inspector_notes: str | None = Field(default=None, max_length=2000)


class EvidenceRecordPublic(BaseModel):
    """Sanitized evidence item in the chain of custody."""

    model_config = ConfigDict(extra="forbid")

    id: str
    organization_id: str
    return_id: str
    prediction_id: str | None = None
    investigation_id: str | None = None
    evidence_type: EvidenceType
    source: EvidenceSource
    title: str
    description: str | None = None
    storage_uri: str | None = None
    sha256_checksum: str | None = None
    inspection_outcome: InspectionOutcome
    inspector_id: str | None = None
    inspector_notes: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    captured_at: datetime
    inspected_at: datetime | None = None
    created_at: datetime


class EvidenceChainResponse(BaseModel):
    """Chronological evidence chain and pending adaptive requests for a return."""

    model_config = ConfigDict(extra="forbid")

    return_id: str
    organization_id: str
    evidence_records: list[EvidenceRecordPublic]
    evidence_requests: list["EvidenceRequestPublic"]
    total_records: int
    request_id: str | None = None


class EvidenceRecommendationItem(BaseModel):
    """Recommended additional evidence based on reason & investigation findings."""

    model_config = ConfigDict(extra="forbid")

    evidence_type: EvidenceType
    priority: Literal["low", "medium", "high"]
    rationale: str
    instructions: str
    already_collected: bool = False


class AdaptiveEvidenceRequest(BaseModel):
    """Request adaptive evidence recommendations (and optionally create workflow requests)."""

    model_config = ConfigDict(extra="forbid")

    return_id: str = Field(..., min_length=1, max_length=128)
    prediction_id: str | None = Field(default=None, max_length=128)
    investigation_id: str | None = Field(default=None, max_length=128)
    payload: ReturnAnalysisPayload | None = None
    create_workflow_requests: bool = True


class EvidenceRequestPublic(BaseModel):
    """Persisted adaptive evidence collection task."""

    model_config = ConfigDict(extra="forbid")

    id: str
    organization_id: str
    return_id: str
    prediction_id: str | None = None
    investigation_id: str | None = None
    evidence_type: EvidenceType
    priority: str
    rationale: str
    instructions: str
    status: EvidenceRequestStatus
    fulfilled_by_evidence_id: str | None = None
    due_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class AdaptiveEvidenceResponse(BaseModel):
    """Response schema for adaptive evidence collection recommendations."""

    model_config = ConfigDict(extra="forbid")

    return_id: str
    prediction_id: str | None = None
    collection_required: bool
    recommendations: list[EvidenceRecommendationItem]
    created_requests: list[EvidenceRequestPublic] = Field(default_factory=list)
    rationale_summary: str
    request_id: str | None = None


# ----------------------------------------------------------------------
# B. Dispute Dossier & Decision History Schemas
# ----------------------------------------------------------------------
class DossierGenerateRequest(BaseModel):
    """Request to compile a structured dispute dossier."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    return_id: str = Field(..., min_length=1, max_length=128)
    prediction_id: str | None = Field(default=None, max_length=128)
    investigation_id: str | None = Field(default=None, max_length=128)


class DecisionAuditHistoryPublic(BaseModel):
    """Decision and audit history timeline entry."""

    model_config = ConfigDict(extra="forbid")

    id: str
    return_id: str
    prediction_id: str | None = None
    investigation_id: str | None = None
    event_type: str
    actor_id: str
    previous_action: str | None = None
    new_action: str | None = None
    rationale: str
    details: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class DisputeDossierPublic(BaseModel):
    """Complete structured dispute dossier for merchant/payment dispute review."""

    model_config = ConfigDict(extra="forbid")

    id: str
    organization_id: str
    return_id: str
    prediction_id: str | None = None
    investigation_id: str | None = None
    dossier_version: str
    dossier_checksum: str
    summary: str
    return_context: dict[str, Any]
    ai_assessment: dict[str, Any]
    evidence_chain: list[dict[str, Any]]
    investigation_reports: list[dict[str, Any]]
    decision_history: list[dict[str, Any]]
    policy_statement: str
    generated_by: str
    created_at: datetime
    request_id: str | None = None


# ----------------------------------------------------------------------
# C. Fairness & False-Positive Intelligence Schemas
# ----------------------------------------------------------------------
class FairnessOutcomeCreateRequest(BaseModel):
    """Record a verified human-review outcome for fairness & false-positive monitoring."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    prediction_id: str = Field(..., min_length=1, max_length=128)
    actual_outcome: Literal[
        "abusive", "genuine_quality", "genuine_fit", "genuine_wrong_item", "genuine_other"
    ]
    reviewer_id: str = Field(..., min_length=1, max_length=128)
    customer_segment: str = Field(default="standard", min_length=1, max_length=64)
    return_category: str = Field(default="general", min_length=1, max_length=64)
    return_channel: str = Field(default="portal", min_length=1, max_length=64)
    language: str = Field(default="unknown", min_length=2, max_length=16)
    notes: str | None = Field(default=None, max_length=2000)
    is_synthetic: bool = False


class FairnessOutcomePublic(BaseModel):
    """Persisted fairness outcome record."""

    model_config = ConfigDict(extra="forbid")

    id: str
    organization_id: str
    prediction_id: str
    return_id: str
    predicted_class: str | None = None
    recommended_action: str | None = None
    predicted_abuse_probability: float | None = None
    actual_outcome: str
    customer_segment: str
    return_category: str
    return_channel: str
    language: str
    reviewer_id: str
    notes: str | None = None
    is_false_positive: bool
    is_synthetic: bool
    reviewed_at: datetime
    request_id: str | None = None


class SegmentFairnessMetric(BaseModel):
    """Fairness and error metrics for a single customer or return category slice."""

    model_config = ConfigDict(extra="forbid")

    dimension: str
    segment_value: str
    total_cases: int
    actual_genuine_cases: int
    actual_abusive_cases: int
    false_positives: int
    false_negatives: int
    false_positive_rate: float | None = None
    precision_abusive: float | None = None
    recall_abusive: float | None = None


class FairnessReportResponse(BaseModel):
    """Organization fairness and false-positive intelligence summary."""

    model_config = ConfigDict(extra="forbid")

    organization_id: str
    status: str  # computed | insufficient_outcome_data
    total_reviewed_cases: int
    synthetic_cases_count: int
    overall_accuracy: float | None = None
    overall_false_positive_rate: float | None = None
    overall_precision_abusive: float | None = None
    overall_recall_abusive: float | None = None
    false_positive_prediction_ids: list[str] = Field(default_factory=list)
    max_fpr_disparity_by_customer_segment: float | None = None
    segment_metrics: list[SegmentFairnessMetric] = Field(default_factory=list)
    alerts: list[str] = Field(default_factory=list)
    notes: str
    generated_at: datetime
    request_id: str | None = None


# ----------------------------------------------------------------------
# E. Counterfactual Return Investigation Schemas
# ----------------------------------------------------------------------
class CounterfactualFactorModifications(BaseModel):
    """Hypothetical modifications applied to a baseline return payload."""

    model_config = ConfigDict(extra="forbid")

    evidence_photos_count: int | None = Field(default=None, ge=0, le=50)
    reason_code: str | None = Field(default=None, min_length=1, max_length=64)
    reason_text: str | None = Field(default=None, max_length=4000)
    claimed_condition: Literal[
        "unopened", "opened_unused", "defective", "damaged", "used", "wrong_item", "unknown"
    ] | None = None
    refund_method: Literal["original_payment", "store_credit", "exchange"] | None = None
    requested_refund_amount: float | None = Field(default=None, ge=0.0)
    verified_email: bool | None = None
    prior_abusive_flags: int | None = Field(default=None, ge=0)
    returns_last_30d: int | None = Field(default=None, ge=0)
    is_final_sale: bool | None = None


class CounterfactualScenarioInput(BaseModel):
    """Named hypothetical scenario for counterfactual evaluation."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    scenario_name: str = Field(..., min_length=1, max_length=128)
    modifications: CounterfactualFactorModifications


class CounterfactualAnalyzeRequest(BaseModel):
    """Request to run counterfactual return investigation."""

    model_config = ConfigDict(extra="forbid")

    prediction_id: str | None = Field(default=None, max_length=128)
    payload: ReturnAnalysisPayload | None = None
    scenarios: list[CounterfactualScenarioInput] | None = Field(default=None, max_length=10)
    persist_result: bool = True

    @model_validator(mode="after")
    def require_source(self) -> "CounterfactualAnalyzeRequest":
        if self.prediction_id is None and self.payload is None:
            raise ValueError("Either 'prediction_id' or 'payload' must be provided.")
        return self


class CounterfactualScenarioOutcome(BaseModel):
    """Outcome of a single hypothetical counterfactual simulation."""

    model_config = ConfigDict(extra="forbid")

    scenario_name: str
    applied_changes: dict[str, Any]
    predicted_class: ReturnClass | None = None
    class_probabilities: ClassProbabilities | None = None
    recommended_action: DecisionAction | None = None
    expected_cost: float | None = None
    abusive_probability_delta: float | None = None
    expected_cost_delta: float | None = None
    action_changed: bool = False
    class_changed: bool = False
    explanation: str


class CounterfactualAnalyzeResponse(BaseModel):
    """Response for Counterfactual Return Investigation (always explicitly marked hypothetical)."""

    model_config = ConfigDict(extra="forbid")

    counterfactual_id: str
    return_id: str
    prediction_id: str | None = None
    is_counterfactual: bool = True
    hypothetical_disclaimer: str
    counterfactual_status: PredictionStatus
    baseline_predicted_class: ReturnClass | None = None
    baseline_recommended_action: DecisionAction | None = None
    baseline_expected_cost: float | None = None
    baseline_probabilities: ClassProbabilities | None = None
    scenarios: list[CounterfactualScenarioOutcome]
    influential_factors: list[str]
    created_at: datetime
    request_id: str | None = None

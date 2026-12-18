"""Domain persistence models for ReturnIQ AI predictions and e-commerce integrations.

These Pydantic v2 models mirror the Supabase PostgreSQL tables (see configs/supabase_schema.sql)
and keep database representation separate from ML inference logic.
"""

from datetime import datetime, timezone
from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class PlatformType(str, Enum):
    """Supported e-commerce platforms."""

    SHOPIFY = "shopify"
    WOOCOMMERCE = "woocommerce"
    AMAZON_SP_API = "amazon_sp_api"


class ConnectionStatus(str, Enum):
    """Lifecycle status of an e-commerce platform connection."""

    PENDING_OAUTH = "pending_oauth"
    CONNECTED = "connected"
    DISCONNECTED = "disconnected"
    ERROR = "error"
    TOKEN_EXPIRED = "token_expired"


class SyncJobStatus(str, Enum):
    """Lifecycle status of an asynchronous synchronization job."""

    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    PARTIAL_SUCCESS = "partial_success"
    FAILED = "failed"
    RETRYING = "retrying"


class SyncJobType(str, Enum):
    """Supported sync triggers."""

    INITIAL_SYNC = "initial_sync"
    SCHEDULED_SYNC = "scheduled_sync"
    MANUAL_SYNC = "manual_sync"
    WEBHOOK_BACKFILL = "webhook_backfill"


class WebhookProcessingStatus(str, Enum):
    """Processing status for idempotent webhook ingestion."""

    RECEIVED = "received"
    PROCESSED = "processed"
    DUPLICATE_IGNORED = "duplicate_ignored"
    FAILED = "failed"


class ReturnPredictionRecord(BaseModel):
    """Persisted record corresponding to table `return_predictions`."""

    model_config = ConfigDict(extra="allow")

    prediction_id: str
    return_id: str
    customer_id: str
    order_id: str
    order_item_id: str
    product_id: str
    organization_id: str | None = None
    model_version: str
    prediction_status: str
    predicted_class: str | None = None
    class_probabilities: dict[str, float] | None = None
    confidence: float | None = None
    recommended_action: str | None = None
    expected_cost: float | None = None
    human_review_required: bool = True
    nlp_findings: dict[str, Any] = Field(default_factory=dict)
    request_payload: dict[str, Any] | None = None
    response_payload: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class PlatformConnectionModel(BaseModel):
    """Database model corresponding to table `platform_connections`.

    Credentials (`encrypted_credentials`) are stored encrypted at rest using Fernet
    and must NEVER be serialized back to frontend API responses.
    """

    model_config = ConfigDict(extra="forbid")

    id: str
    organization_id: str
    platform: PlatformType
    store_identifier: str
    store_domain: str | None = None
    display_name: str | None = None
    status: ConnectionStatus = ConnectionStatus.PENDING_OAUTH
    scopes: list[str] = Field(default_factory=list)
    encrypted_credentials: str | None = None
    token_expires_at: datetime | None = None
    oauth_state: str | None = None
    is_mock_connection: bool = False
    platform_metadata: dict[str, Any] = Field(default_factory=dict)
    last_synced_at: datetime | None = None
    last_error: str | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class SyncJobModel(BaseModel):
    """Database model corresponding to table `sync_jobs`."""

    model_config = ConfigDict(extra="forbid")

    id: str
    connection_id: str
    organization_id: str
    platform: PlatformType
    job_type: SyncJobType = SyncJobType.MANUAL_SYNC
    status: SyncJobStatus = SyncJobStatus.QUEUED
    records_fetched: int = 0
    records_normalized: int = 0
    records_analyzed: int = 0
    records_failed: int = 0
    cursor: str | None = None
    retry_count: int = 0
    max_retries: int = 3
    error_message: str | None = None
    n8n_execution_id: str | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class WebhookEventModel(BaseModel):
    """Database model corresponding to table `webhook_events` for idempotency & replay protection."""

    model_config = ConfigDict(extra="forbid")

    id: str
    connection_id: str | None = None
    organization_id: str | None = None
    platform: PlatformType
    topic: str
    external_event_id: str
    idempotency_key: str
    payload_hash: str
    signature_verified: bool
    status: WebhookProcessingStatus = WebhookProcessingStatus.RECEIVED
    normalized_return_id: str | None = None
    prediction_id: str | None = None
    error_message: str | None = None
    received_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    processed_at: datetime | None = None


class AuditLogModel(BaseModel):
    """Security & operational audit log record corresponding to table `integration_audit_logs`."""

    model_config = ConfigDict(extra="forbid")

    id: str
    organization_id: str
    actor_id: str | None = None
    action: str
    resource_type: str
    resource_id: str
    platform: str | None = None
    request_id: str | None = None
    details: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


# ----------------------------------------------------------------------
# New Expansion Models: Investigations, Evidence, Dossiers, Counterfactuals
# ----------------------------------------------------------------------


class InvestigationStatus(str, Enum):
    """Lifecycle status of an automated/human return investigation."""

    OPEN = "open"
    RUNNING = "running"
    AWAITING_EVIDENCE = "awaiting_evidence"
    AWAITING_HUMAN_REVIEW = "awaiting_human_review"
    COMPLETED = "completed"
    ESCALATED = "escalated"
    CLOSED = "closed"


TERMINAL_INVESTIGATION_STATUSES: frozenset[InvestigationStatus] = frozenset(
    {
        InvestigationStatus.COMPLETED,
        InvestigationStatus.CLOSED,
    }
)

NON_TERMINAL_INVESTIGATION_STATUSES: frozenset[InvestigationStatus] = frozenset(
    {
        InvestigationStatus.OPEN,
        InvestigationStatus.RUNNING,
        InvestigationStatus.AWAITING_EVIDENCE,
        InvestigationStatus.AWAITING_HUMAN_REVIEW,
        InvestigationStatus.ESCALATED,
    }
)


class AgentExecutionMode(str, Enum):
    """Provenance of how an investigation agent executed."""

    LLM_LIVE = "llm_live"
    LLM_NOT_CONFIGURED = "llm_not_configured"
    MOCK_DEVELOPMENT = "mock_development"


class EvidenceType(str, Enum):
    """Supported types of return evidence items."""

    PRODUCT_PHOTO = "product_photo"
    PACKAGING_PHOTO = "packaging_photo"
    DELIVERY_RECORD = "delivery_record"
    CARRIER_POD = "carrier_pod"
    WAREHOUSE_INSPECTION = "warehouse_inspection"
    CUSTOMER_MESSAGE = "customer_message"
    SERIAL_VERIFICATION = "serial_verification"
    PAYMENT_DISPUTE_DOC = "payment_dispute_doc"
    OTHER = "other"


class EvidenceSource(str, Enum):
    """Originating actor/system of an evidence record."""

    CUSTOMER = "customer"
    WAREHOUSE_INSPECTOR = "warehouse_inspector"
    CARRIER = "carrier"
    RETAILER_AGENT = "retailer_agent"
    PLATFORM_SYNC = "platform_sync"


class InspectionOutcome(str, Enum):
    """Outcome of inspecting an evidence item."""

    PENDING = "pending"
    VERIFIED = "verified"
    INCONCLUSIVE = "inconclusive"
    SUPPORTS_CLAIM = "supports_claim"
    CONTRADICTS_CLAIM = "contradicts_claim"


class EvidenceRequestStatus(str, Enum):
    """Workflow status of an adaptive evidence request."""

    PENDING = "pending"
    SUBMITTED = "submitted"
    VERIFIED = "verified"
    WAIVED = "waived"
    EXPIRED = "expired"


class InvestigationModel(BaseModel):
    """Persisted record corresponding to table `investigations`."""

    model_config = ConfigDict(extra="forbid")

    id: str
    organization_id: str
    return_id: str
    prediction_id: str | None = None
    order_id: str | None = None
    customer_id: str | None = None
    product_id: str | None = None
    status: InvestigationStatus = InvestigationStatus.OPEN
    trigger_reason: str
    agent_execution_mode: AgentExecutionMode = AgentExecutionMode.LLM_NOT_CONFIGURED
    llm_provider: str | None = None
    llm_model: str | None = None
    human_review_required: bool = True
    assigned_reviewer_id: str | None = None
    tool_trace: list[dict[str, Any]] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    completed_at: datetime | None = None


class InvestigationReportModel(BaseModel):
    """Structured report generated for an investigation (`investigation_reports`)."""

    model_config = ConfigDict(extra="forbid")

    id: str
    investigation_id: str
    organization_id: str
    return_id: str
    agent_execution_mode: AgentExecutionMode
    executive_summary: str
    risk_assessment: str
    supporting_signals: list[str] = Field(default_factory=list)
    mitigating_signals: list[str] = Field(default_factory=list)
    evidence_gaps: list[str] = Field(default_factory=list)
    recommended_next_steps: list[str] = Field(default_factory=list)
    escalation_recommended: bool = False
    human_review_required: bool = True
    raw_findings: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class EvidenceRecordModel(BaseModel):
    """Chain-of-custody evidence record (`evidence_records`)."""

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
    inspection_outcome: InspectionOutcome = InspectionOutcome.PENDING
    inspector_id: str | None = None
    inspector_notes: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    captured_at: datetime
    inspected_at: datetime | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class EvidenceRequestModel(BaseModel):
    """Adaptive evidence collection request (`evidence_requests`)."""

    model_config = ConfigDict(extra="forbid")

    id: str
    organization_id: str
    return_id: str
    prediction_id: str | None = None
    investigation_id: str | None = None
    evidence_type: EvidenceType
    priority: str = "medium"  # low | medium | high
    rationale: str
    instructions: str
    status: EvidenceRequestStatus = EvidenceRequestStatus.PENDING
    fulfilled_by_evidence_id: str | None = None
    due_at: datetime | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class DisputeDossierModel(BaseModel):
    """Structured, tamper-evident dispute dossier (`dispute_dossiers`)."""

    model_config = ConfigDict(extra="forbid")

    id: str
    organization_id: str
    return_id: str
    prediction_id: str | None = None
    investigation_id: str | None = None
    dossier_version: str = "1.0.0"
    dossier_checksum: str
    summary: str
    return_context: dict[str, Any] = Field(default_factory=dict)
    ai_assessment: dict[str, Any] = Field(default_factory=dict)
    evidence_chain: list[dict[str, Any]] = Field(default_factory=list)
    investigation_reports: list[dict[str, Any]] = Field(default_factory=list)
    decision_history: list[dict[str, Any]] = Field(default_factory=list)
    policy_statement: str
    generated_by: str
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class CounterfactualResultModel(BaseModel):
    """Persisted hypothetical counterfactual simulation (`counterfactual_results`)."""

    model_config = ConfigDict(extra="forbid")

    id: str
    organization_id: str
    prediction_id: str | None = None
    return_id: str
    is_counterfactual: bool = True
    hypothetical_disclaimer: str
    counterfactual_status: str
    baseline_predicted_class: str | None = None
    baseline_recommended_action: str | None = None
    baseline_expected_cost: float | None = None
    baseline_probabilities: dict[str, float] | None = None
    scenarios: list[dict[str, Any]] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class DecisionAuditHistoryModel(BaseModel):
    """Immutable decision & review audit history (`decision_audit_history`)."""

    model_config = ConfigDict(extra="forbid")

    id: str
    organization_id: str
    return_id: str
    prediction_id: str | None = None
    investigation_id: str | None = None
    event_type: str  # ai_prediction | human_review | investigation_report | evidence_inspected | escalation | stage2_escalation_automation
    actor_id: str
    previous_action: str | None = None
    new_action: str | None = None
    rationale: str
    details: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class Stage2EscalationVerdict(str, Enum):
    """Final automated verdict produced by Stage-2 n8n Escalate Automation AI Agent."""

    ACCEPT = "accept"
    REJECT = "reject"


class N8nWorkflowDefinitionModel(BaseModel):
    """Stored n8n-exported JSON workflow definition (`n8n_workflows`)."""

    model_config = ConfigDict(extra="forbid")

    id: str
    organization_id: str
    external_workflow_id: str | None = None
    name: str
    active: bool = False
    node_count: int = 0
    trigger_nodes: list[str] = Field(default_factory=list)
    ai_agent_nodes: list[str] = Field(default_factory=list)
    llm_nodes: list[str] = Field(default_factory=list)
    decision_nodes: list[str] = Field(default_factory=list)
    http_endpoints: list[str] = Field(default_factory=list)
    pinned_return_ids: list[str] = Field(default_factory=list)
    workflow_sha256: str
    summary: str
    warnings: list[str] = Field(default_factory=list)
    workflow_json: dict[str, Any] = Field(default_factory=dict)
    uploaded_by: str
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class Stage2EscalationRecordModel(BaseModel):
    """Stage-2 automated escalation re-verification result (`escalation_automations`)."""

    model_config = ConfigDict(extra="forbid")

    id: str
    organization_id: str
    return_id: str
    prediction_id: str | None = None
    investigation_id: str | None = None
    workflow_id: str | None = None
    n8n_execution_id: str | None = None
    stage1_decision: str | None = None
    stage1_abuse_probability: float | None = None
    verdict: Stage2EscalationVerdict
    verdict_confidence: float
    is_maybe_true: bool = False
    is_confirmed_abusive: bool = False
    why_escalated: list[str] = Field(default_factory=list)
    thorough_checks: list[dict[str, Any]] = Field(default_factory=list)
    supporting_abuse_points: list[str] = Field(default_factory=list)
    accept_plausibility_points: list[str] = Field(default_factory=list)
    reasoning_summary: str
    counterfactual_flipped: bool = False
    agent_execution_mode: AgentExecutionMode
    llm_provider: str | None = None
    llm_model: str | None = None
    raw_findings: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

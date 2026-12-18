"""Pydantic v2 schemas for n8n Workflow Import & Stage-2 Escalate Automation AI Agent."""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.db.models import AgentExecutionMode, Stage2EscalationVerdict
from app.schemas.return_data import ReturnAnalysisPayload


class N8nWorkflowNodeSummary(BaseModel):
    """Parsed metadata for an individual node inside an n8n-exported JSON workflow."""

    model_config = ConfigDict(extra="forbid")

    name: str
    node_type: str
    category: Literal["trigger", "ai_agent", "llm_model", "decision", "http", "code", "other"]
    webhook_path: str | None = None
    http_url: str | None = None
    model_hint: str | None = None


class N8nWorkflowPublic(BaseModel):
    """Parsed summary and storage record for an n8n-exported JSON workflow."""

    model_config = ConfigDict(extra="forbid")

    id: str
    organization_id: str
    external_workflow_id: str | None = None
    name: str
    active: bool
    node_count: int
    trigger_nodes: list[str] = Field(default_factory=list)
    ai_agent_nodes: list[str] = Field(default_factory=list)
    llm_nodes: list[str] = Field(default_factory=list)
    decision_nodes: list[str] = Field(default_factory=list)
    http_endpoints: list[str] = Field(default_factory=list)
    pinned_return_ids: list[str] = Field(default_factory=list)
    parsed_nodes: list[N8nWorkflowNodeSummary] = Field(default_factory=list)
    workflow_sha256: str
    summary: str
    warnings: list[str] = Field(default_factory=list)
    uploaded_by: str
    created_at: datetime
    updated_at: datetime
    request_id: str | None = None


class N8nWorkflowDetailPublic(N8nWorkflowPublic):
    """Full workflow response including stored raw n8n JSON."""

    workflow_json: dict[str, Any] = Field(default_factory=dict)


class N8nWorkflowListResponse(BaseModel):
    """Organization-scoped list of imported n8n Escalate Automation workflows."""

    model_config = ConfigDict(extra="forbid")

    organization_id: str
    workflows: list[N8nWorkflowPublic]
    total: int
    request_id: str | None = None


class EscalationCheckItem(BaseModel):
    """Single verification step performed by the Stage-2 Escalate Automation AI Agent."""

    model_config = ConfigDict(extra="forbid")

    check_name: str
    status: Literal["completed", "skipped", "warning"] = "completed"
    favors: Literal["accept", "reject", "neutral"]
    finding: str


class EscalationAutomateRequest(BaseModel):
    """Trigger Stage-2 Escalate Automation AI re-verification (supports direct IDs, payloads, or n8n JSON)."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    return_id: str | None = Field(default=None, min_length=1, max_length=128)
    prediction_id: str | None = Field(default=None, min_length=1, max_length=128)
    investigation_id: str | None = Field(default=None, min_length=1, max_length=128)
    payload: ReturnAnalysisPayload | None = None
    workflow_id: str | None = Field(default=None, min_length=1, max_length=128)
    n8n_workflow: dict[str, Any] | list[dict[str, Any]] | None = None
    n8n_item_data: dict[str, Any] | list[dict[str, Any]] | None = None
    n8n_execution_id: str | None = Field(default=None, max_length=128)
    trigger_reason: str = Field(
        default="stage2_escalate_automation",
        min_length=1,
        max_length=512,
    )

    @model_validator(mode="after")
    def validate_source(self) -> "EscalationAutomateRequest":
        if (
            self.return_id is None
            and self.prediction_id is None
            and self.investigation_id is None
            and self.payload is None
            and self.n8n_workflow is None
            and self.n8n_item_data is None
        ):
            raise ValueError(
                "Provide at least one of 'return_id', 'prediction_id', 'investigation_id', "
                "'payload', 'n8n_workflow', or 'n8n_item_data'."
            )
        return self


class EscalationAutomationPublic(BaseModel):
    """Detailed Stage-2 Escalate Automation verdict ('reject' if abusive, 'accept' if maybe true)."""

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
    verdict_confidence: float = Field(..., ge=0.0, le=1.0)
    is_maybe_true: bool
    is_confirmed_abusive: bool
    why_escalated: list[str]
    thorough_checks: list[EscalationCheckItem]
    supporting_abuse_points: list[str]
    accept_plausibility_points: list[str]
    reasoning_summary: str
    counterfactual_flipped: bool
    agent_execution_mode: AgentExecutionMode
    llm_provider: str | None = None
    llm_model: str | None = None
    created_at: datetime
    request_id: str | None = None


class EscalationAutomationListResponse(BaseModel):
    """List of Stage-2 escalation automation outcomes for an organization."""

    model_config = ConfigDict(extra="forbid")

    organization_id: str
    results: list[EscalationAutomationPublic]
    total: int
    request_id: str | None = None


class N8nWorkflowExecutionResponse(BaseModel):
    """Combined response when importing an n8n-exported .json workflow file and running Stage-2 checks."""

    model_config = ConfigDict(extra="forbid")

    workflow: N8nWorkflowPublic
    executed_count: int
    results: list[EscalationAutomationPublic] = Field(default_factory=list)
    notes: str
    request_id: str | None = None

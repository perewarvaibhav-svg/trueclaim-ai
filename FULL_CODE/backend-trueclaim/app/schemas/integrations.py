"""Pydantic v2 schemas for the modular E-commerce Integration Layer."""

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.db.models import (
    ConnectionStatus,
    PlatformType,
    SyncJobStatus,
    SyncJobType,
    WebhookProcessingStatus,
)


class PlatformCapabilitiesSchema(BaseModel):
    """Describes platform capabilities and known API access constraints."""

    model_config = ConfigDict(extra="forbid")

    platform: PlatformType
    display_name: str
    supports_oauth: bool
    supports_webhooks: bool
    supports_incremental_sync: bool
    pii_restricted: bool = False
    requires_platform_approval: bool = False
    credential_env_vars: list[str]
    limitations_note: str | None = None
    mock_mode_available: bool = True


class IntegrationCatalogResponse(BaseModel):
    """Response schema for GET /api/v1/integrations."""

    model_config = ConfigDict(extra="forbid")

    platforms: list[PlatformCapabilitiesSchema]
    runtime_mode: str
    request_id: str | None = None


class ConnectPlatformRequest(BaseModel):
    """Request body for POST /api/v1/integrations/{platform}/connect."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    store_identifier: str = Field(..., min_length=1, max_length=255)
    store_domain: str | None = Field(default=None, max_length=255)
    display_name: str | None = Field(default=None, max_length=255)
    scopes: list[str] | None = None
    redirect_uri: str | None = Field(default=None, max_length=512)
    use_mock: bool | None = None


class ConnectPlatformResponse(BaseModel):
    """Response schema for initiating OAuth connection."""

    model_config = ConfigDict(extra="forbid")

    connection_id: str
    organization_id: str
    platform: PlatformType
    status: ConnectionStatus
    authorization_url: str
    oauth_state: str
    is_mock: bool
    expires_in_seconds: int = 600
    notes: str | None = None
    request_id: str | None = None


class PlatformConnectionPublic(BaseModel):
    """Frontend-safe representation of a platform connection.

    Access tokens, refresh tokens, and encrypted_credentials are NEVER exposed.
    """

    model_config = ConfigDict(extra="forbid")

    id: str
    organization_id: str
    platform: PlatformType
    store_identifier: str
    store_domain: str | None = None
    display_name: str | None = None
    status: ConnectionStatus
    scopes: list[str]
    token_expires_at: datetime | None = None
    is_mock_connection: bool
    has_credentials: bool
    platform_metadata: dict[str, Any] = Field(default_factory=dict)
    last_synced_at: datetime | None = None
    last_error: str | None = None
    created_at: datetime
    updated_at: datetime


class OAuthCallbackResponse(BaseModel):
    """Response schema for GET /api/v1/integrations/{platform}/callback."""

    model_config = ConfigDict(extra="forbid")

    connection: PlatformConnectionPublic
    message: str
    request_id: str | None = None


class ConnectionListResponse(BaseModel):
    """Response schema for GET /api/v1/integrations/connections."""

    model_config = ConfigDict(extra="forbid")

    organization_id: str
    connections: list[PlatformConnectionPublic]
    total: int
    request_id: str | None = None


class DisconnectConnectionResponse(BaseModel):
    """Response schema for DELETE /api/v1/integrations/connections/{id}."""

    model_config = ConfigDict(extra="forbid")

    connection_id: str
    organization_id: str
    deleted: bool
    message: str
    request_id: str | None = None


class SyncTriggerRequest(BaseModel):
    """Request body for POST /api/v1/integrations/{id}/sync."""

    model_config = ConfigDict(extra="forbid")

    job_type: SyncJobType = SyncJobType.MANUAL_SYNC
    cursor: str | None = None
    limit: int = Field(default=25, ge=1, le=200)
    run_ai_analysis: bool = True
    n8n_execution_id: str | None = Field(default=None, max_length=128)


class SyncJobPublic(BaseModel):
    """Sanitized representation of a synchronization job."""

    model_config = ConfigDict(extra="forbid")

    id: str
    connection_id: str
    organization_id: str
    platform: PlatformType
    job_type: SyncJobType
    status: SyncJobStatus
    records_fetched: int
    records_normalized: int
    records_analyzed: int
    records_failed: int
    cursor: str | None = None
    retry_count: int
    error_message: str | None = None
    n8n_execution_id: str | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    created_at: datetime


class SyncTriggerResponse(BaseModel):
    """Response schema for POST /api/v1/integrations/{id}/sync."""

    model_config = ConfigDict(extra="forbid")

    job: SyncJobPublic
    prediction_ids: list[str] = Field(default_factory=list)
    normalized_return_ids: list[str] = Field(default_factory=list)
    request_id: str | None = None


class ConnectionStatusResponse(BaseModel):
    """Response schema for GET /api/v1/integrations/{id}/status."""

    model_config = ConfigDict(extra="forbid")

    connection: PlatformConnectionPublic
    capabilities: PlatformCapabilitiesSchema
    latest_sync_job: SyncJobPublic | None = None
    recent_sync_jobs: list[SyncJobPublic] = Field(default_factory=list)
    request_id: str | None = None


class WebhookIngestResponse(BaseModel):
    """Response schema for POST /api/v1/integrations/{platform}/webhooks."""

    model_config = ConfigDict(extra="forbid")

    event_id: str
    platform: PlatformType
    topic: str
    idempotency_key: str
    status: WebhookProcessingStatus
    duplicate: bool = False
    signature_verified: bool
    normalized_return_id: str | None = None
    prediction_id: str | None = None
    message: str
    request_id: str | None = None


class N8nWorkflowContract(BaseModel):
    """Contract definition for n8n workflow orchestration."""

    model_config = ConfigDict(extra="forbid")

    workflow_key: str
    description: str
    http_method: str
    endpoint_template: str
    required_headers: list[str]
    request_schema_example: dict[str, Any]
    retry_policy: dict[str, Any]


class N8nContractsResponse(BaseModel):
    """Response schema for GET /api/v1/integrations/n8n/contracts."""

    model_config = ConfigDict(extra="forbid")

    contracts: list[N8nWorkflowContract]
    request_id: str | None = None

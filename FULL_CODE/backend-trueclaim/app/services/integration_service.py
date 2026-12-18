"""Service layer for E-commerce Platform Integrations, OAuth, Sync, Webhooks, and n8n Contracts."""

from datetime import datetime, timezone
import json
import secrets
from typing import Any
import uuid

from app.core.config import Settings
from app.core.exceptions import (
    IntegrationError,
    IntegrationNotFoundError,
    WebhookVerificationError,
)
from app.core.logging import get_logger, request_id_ctx
from app.db.models import (
    AuditLogModel,
    ConnectionStatus,
    PlatformConnectionModel,
    PlatformType,
    SyncJobModel,
    SyncJobStatus,
    WebhookEventModel,
    WebhookProcessingStatus,
)
from app.integrations.registry import PlatformAdapterRegistry
from app.integrations.security import CredentialEncryptor, compute_payload_sha256
from app.schemas.integrations import (
    ConnectionListResponse,
    ConnectionStatusResponse,
    ConnectPlatformRequest,
    ConnectPlatformResponse,
    DisconnectConnectionResponse,
    IntegrationCatalogResponse,
    N8nContractsResponse,
    N8nWorkflowContract,
    OAuthCallbackResponse,
    PlatformConnectionPublic,
    SyncJobPublic,
    SyncTriggerRequest,
    SyncTriggerResponse,
    WebhookIngestResponse,
)
from app.schemas.prediction import PredictionAnalyzeRequest
from app.schemas.return_data import RequestMetadata
from app.services.persistence import PredictionAndIntegrationRepository
from app.services.prediction_service import PredictionService


logger = get_logger(__name__)


def _to_public_connection(conn: PlatformConnectionModel) -> PlatformConnectionPublic:
    """Strip encrypted_credentials and oauth_state before returning to any API caller."""
    return PlatformConnectionPublic(
        id=conn.id,
        organization_id=conn.organization_id,
        platform=conn.platform,
        store_identifier=conn.store_identifier,
        store_domain=conn.store_domain,
        display_name=conn.display_name,
        status=conn.status,
        scopes=conn.scopes,
        token_expires_at=conn.token_expires_at,
        is_mock_connection=conn.is_mock_connection,
        has_credentials=bool(conn.encrypted_credentials),
        platform_metadata=conn.platform_metadata,
        last_synced_at=conn.last_synced_at,
        last_error=conn.last_error,
        created_at=conn.created_at,
        updated_at=conn.updated_at,
    )


def _to_public_sync_job(job: SyncJobModel) -> SyncJobPublic:
    return SyncJobPublic(
        id=job.id,
        connection_id=job.connection_id,
        organization_id=job.organization_id,
        platform=job.platform,
        job_type=job.job_type,
        status=job.status,
        records_fetched=job.records_fetched,
        records_normalized=job.records_normalized,
        records_analyzed=job.records_analyzed,
        records_failed=job.records_failed,
        cursor=job.cursor,
        retry_count=job.retry_count,
        error_message=job.error_message,
        n8n_execution_id=job.n8n_execution_id,
        started_at=job.started_at,
        completed_at=job.completed_at,
        created_at=job.created_at,
    )


class IntegrationService:
    """Coordinates OAuth flows, encrypted credential storage, sync jobs, and webhooks."""

    def __init__(
        self,
        settings: Settings,
        registry: PlatformAdapterRegistry,
        encryptor: CredentialEncryptor,
        repository: PredictionAndIntegrationRepository,
        prediction_service: PredictionService,
    ) -> None:
        self._settings = settings
        self._registry = registry
        self._encryptor = encryptor
        self._repository = repository
        self._prediction_service = prediction_service

    def list_platforms(self) -> IntegrationCatalogResponse:
        return IntegrationCatalogResponse(
            platforms=[adapter.capabilities() for adapter in self._registry.list_adapters()],
            runtime_mode=self._settings.runtime_mode.value,
            request_id=request_id_ctx.get(),
        )

    def connect_platform(
        self,
        platform: PlatformType,
        organization_id: str,
        request: ConnectPlatformRequest,
    ) -> ConnectPlatformResponse:
        adapter = self._registry.get(platform)
        is_mock = adapter.is_mock_adapter_active(request.use_mock)
        oauth_state = f"st_{secrets.token_urlsafe(24)}"
        connection_id = f"conn_{uuid.uuid4().hex[:16]}"
        redirect_uri = (
            request.redirect_uri
            or f"{self._settings.oauth_redirect_base_url.rstrip('/')}/{platform.value}/callback"
        )

        auth_url = adapter.build_oauth_authorization_url(
            store_identifier=request.store_identifier,
            store_domain=request.store_domain,
            state=oauth_state,
            redirect_uri=redirect_uri,
            scopes=request.scopes,
        )

        now = datetime.now(timezone.utc)
        connection = PlatformConnectionModel(
            id=connection_id,
            organization_id=organization_id,
            platform=platform,
            store_identifier=request.store_identifier,
            store_domain=request.store_domain,
            display_name=request.display_name or request.store_identifier,
            status=ConnectionStatus.PENDING_OAUTH,
            scopes=request.scopes or [],
            oauth_state=oauth_state,
            is_mock_connection=is_mock,
            platform_metadata={"redirect_uri": redirect_uri},
            created_at=now,
            updated_at=now,
        )
        self._repository.save_connection(connection)
        self._audit(
            organization_id=organization_id,
            action="oauth_connect_initiated",
            resource_type="platform_connection",
            resource_id=connection_id,
            platform=platform.value,
            details={"store_identifier": request.store_identifier, "is_mock": is_mock},
        )

        return ConnectPlatformResponse(
            connection_id=connection_id,
            organization_id=organization_id,
            platform=platform,
            status=ConnectionStatus.PENDING_OAUTH,
            authorization_url=auth_url,
            oauth_state=oauth_state,
            is_mock=is_mock,
            notes=(
                "Mock adapter mode active for development."
                if is_mock
                else "Redirect merchant to authorization_url to complete OAuth."
            ),
            request_id=request_id_ctx.get(),
        )

    def handle_oauth_callback(
        self,
        platform: PlatformType,
        code: str,
        state: str,
        query_params: dict[str, str],
    ) -> OAuthCallbackResponse:
        conn = self._repository.find_connection_by_oauth_state(platform, state)
        if conn is None:
            raise IntegrationError(
                "Invalid or expired OAuth state parameter.",
                details={"platform": platform.value},
            )

        adapter = self._registry.get(platform)
        redirect_uri = str(
            conn.platform_metadata.get("redirect_uri")
            or f"{self._settings.oauth_redirect_base_url.rstrip('/')}/{platform.value}/callback"
        )

        token_bundle = adapter.exchange_oauth_code(
            code=code,
            store_identifier=conn.store_identifier,
            store_domain=conn.store_domain,
            redirect_uri=redirect_uri,
            query_params=query_params,
            use_mock=conn.is_mock_connection,
        )

        secret_payload = {
            "access_token": token_bundle.access_token,
            "refresh_token": token_bundle.refresh_token,
            "token_type": token_bundle.token_type,
            **token_bundle.extra,
        }
        encrypted = self._encryptor.encrypt_dict(secret_payload)

        now = datetime.now(timezone.utc)
        updated = conn.model_copy(
            update={
                "status": ConnectionStatus.CONNECTED,
                "scopes": token_bundle.scopes or conn.scopes,
                "encrypted_credentials": encrypted,
                "token_expires_at": token_bundle.expires_at,
                "oauth_state": None,
                "platform_metadata": {
                    **conn.platform_metadata,
                    **{k: v for k, v in token_bundle.extra.items() if k != "access_token"},
                },
                "last_error": None,
                "updated_at": now,
            }
        )
        self._repository.save_connection(updated)
        self._audit(
            organization_id=updated.organization_id,
            action="oauth_callback_connected",
            resource_type="platform_connection",
            resource_id=updated.id,
            platform=platform.value,
            details={"store_identifier": updated.store_identifier, "is_mock": updated.is_mock_connection},
        )

        return OAuthCallbackResponse(
            connection=_to_public_connection(updated),
            message="Platform connected and credentials encrypted securely.",
            request_id=request_id_ctx.get(),
        )

    def list_connections(self, organization_id: str) -> ConnectionListResponse:
        conns = self._repository.list_connections(organization_id)
        return ConnectionListResponse(
            organization_id=organization_id,
            connections=[_to_public_connection(c) for c in conns],
            total=len(conns),
            request_id=request_id_ctx.get(),
        )

    def delete_connection(
        self, connection_id: str, organization_id: str
    ) -> DisconnectConnectionResponse:
        deleted = self._repository.delete_connection(connection_id, organization_id)
        if not deleted:
            raise IntegrationNotFoundError(
                f"Connection '{connection_id}' not found for organization '{organization_id}'."
            )
        self._audit(
            organization_id=organization_id,
            action="connection_deleted",
            resource_type="platform_connection",
            resource_id=connection_id,
        )
        return DisconnectConnectionResponse(
            connection_id=connection_id,
            organization_id=organization_id,
            deleted=True,
            message="Platform connection disconnected and credentials purged.",
            request_id=request_id_ctx.get(),
        )

    def trigger_sync(
        self,
        connection_id: str,
        organization_id: str,
        request: SyncTriggerRequest,
    ) -> SyncTriggerResponse:
        conn = self._repository.get_connection(connection_id, organization_id)
        if conn is None:
            raise IntegrationNotFoundError(
                f"Connection '{connection_id}' not found for organization '{organization_id}'."
            )
        if conn.status != ConnectionStatus.CONNECTED or not conn.encrypted_credentials:
            raise IntegrationError(
                "Connection must be in 'connected' state with valid credentials before syncing."
            )

        adapter = self._registry.get(conn.platform)
        credentials = self._encryptor.decrypt_dict(conn.encrypted_credentials)

        now = datetime.now(timezone.utc)
        job = SyncJobModel(
            id=f"sync_{uuid.uuid4().hex[:16]}",
            connection_id=conn.id,
            organization_id=organization_id,
            platform=conn.platform,
            job_type=request.job_type,
            status=SyncJobStatus.RUNNING,
            cursor=request.cursor,
            n8n_execution_id=request.n8n_execution_id,
            started_at=now,
            created_at=now,
            updated_at=now,
        )
        self._repository.save_sync_job(job)

        prediction_ids: list[str] = []
        normalized_return_ids: list[str] = []
        fetched = 0
        normalized = 0
        analyzed = 0
        failed = 0
        next_cursor = request.cursor
        error_msg: str | None = None

        try:
            page = adapter.fetch_returns_page(
                store_identifier=conn.store_identifier,
                store_domain=conn.store_domain,
                credentials=credentials,
                cursor=request.cursor,
                limit=request.limit,
                use_mock=conn.is_mock_connection,
            )
            fetched = len(page.raw_records)
            next_cursor = page.next_cursor

            for raw_item in page.raw_records:
                try:
                    standard_payload = adapter.normalize_return_event(
                        raw_item, conn.store_identifier
                    )
                    normalized += 1
                    normalized_return_ids.append(standard_payload.return_request.return_id)

                    if request.run_ai_analysis:
                        analyze_req = PredictionAnalyzeRequest(
                            return_request=standard_payload.return_request,
                            customer=standard_payload.customer,
                            order=standard_payload.order,
                            order_item=standard_payload.order_item,
                            product=standard_payload.product,
                            metadata=RequestMetadata(
                                source_system=conn.platform.value,
                                correlation_id=job.id,
                                workflow_id=request.n8n_execution_id,
                                persist_result=True,
                            ),
                        )
                        pred = self._prediction_service.analyze(
                            analyze_req, organization_id=organization_id
                        )
                        analyzed += 1
                        prediction_ids.append(pred.prediction_id)
                except Exception as item_exc:
                    failed += 1
                    logger.warning(
                        "Failed normalizing/analyzing synced item on %s: %s",
                        conn.id,
                        item_exc,
                    )

            final_status = (
                SyncJobStatus.PARTIAL_SUCCESS
                if failed > 0 and normalized > 0
                else (SyncJobStatus.FAILED if failed > 0 and normalized == 0 else SyncJobStatus.COMPLETED)
            )
        except Exception as exc:
            final_status = SyncJobStatus.FAILED
            error_msg = str(exc)

        done_at = datetime.now(timezone.utc)
        completed_job = job.model_copy(
            update={
                "status": final_status,
                "records_fetched": fetched,
                "records_normalized": normalized,
                "records_analyzed": analyzed,
                "records_failed": failed,
                "cursor": next_cursor,
                "error_message": error_msg,
                "completed_at": done_at,
                "updated_at": done_at,
            }
        )
        self._repository.save_sync_job(completed_job)
        self._repository.save_connection(
            conn.model_copy(
                update={
                    "last_synced_at": done_at,
                    "last_error": error_msg,
                    "updated_at": done_at,
                }
            )
        )
        self._audit(
            organization_id=organization_id,
            action="sync_executed",
            resource_type="sync_job",
            resource_id=completed_job.id,
            platform=conn.platform.value,
            details={
                "status": final_status.value,
                "fetched": fetched,
                "normalized": normalized,
                "analyzed": analyzed,
                "failed": failed,
            },
        )

        return SyncTriggerResponse(
            job=_to_public_sync_job(completed_job),
            prediction_ids=prediction_ids,
            normalized_return_ids=normalized_return_ids,
            request_id=request_id_ctx.get(),
        )

    def get_connection_status(
        self, connection_id: str, organization_id: str
    ) -> ConnectionStatusResponse:
        conn = self._repository.get_connection(connection_id, organization_id)
        if conn is None:
            raise IntegrationNotFoundError(
                f"Connection '{connection_id}' not found for organization '{organization_id}'."
            )
        adapter = self._registry.get(conn.platform)
        jobs = self._repository.list_sync_jobs_for_connection(connection_id, organization_id)
        public_jobs = [_to_public_sync_job(j) for j in jobs[:10]]
        return ConnectionStatusResponse(
            connection=_to_public_connection(conn),
            capabilities=adapter.capabilities(),
            latest_sync_job=public_jobs[0] if public_jobs else None,
            recent_sync_jobs=public_jobs,
            request_id=request_id_ctx.get(),
        )

    def ingest_webhook(
        self,
        platform: PlatformType,
        raw_body: bytes,
        headers: dict[str, str],
        run_ai_analysis: bool = True,
    ) -> WebhookIngestResponse:
        adapter = self._registry.get(platform)
        if not adapter.verify_webhook_signature(raw_body, headers):
            raise WebhookVerificationError(
                f"Webhook signature verification failed for platform '{platform.value}'."
            )

        try:
            raw_payload = dict(json.loads(raw_body.decode("utf-8")))
        except Exception as exc:
            raise IntegrationError(f"Invalid JSON webhook body: {exc}") from exc

        topic, external_event_id, store_identifier = adapter.extract_webhook_event_metadata(
            raw_payload, headers
        )
        payload_hash = compute_payload_sha256(raw_body)
        idempotency_key = f"{platform.value}:{topic}:{external_event_id}:{payload_hash[:16]}"

        existing = self._repository.get_webhook_by_idempotency_key(idempotency_key)
        if existing is not None:
            return WebhookIngestResponse(
                event_id=existing.id,
                platform=platform,
                topic=topic,
                idempotency_key=idempotency_key,
                status=WebhookProcessingStatus.DUPLICATE_IGNORED,
                duplicate=True,
                signature_verified=True,
                normalized_return_id=existing.normalized_return_id,
                prediction_id=existing.prediction_id,
                message="Duplicate webhook event ignored idempotently.",
                request_id=request_id_ctx.get(),
            )

        conn = self._repository.find_connection_by_store(platform, store_identifier)
        org_id = conn.organization_id if conn else None

        event_id = f"whevt_{uuid.uuid4().hex[:16]}"
        normalized_return_id: str | None = None
        prediction_id: str | None = None
        proc_status = WebhookProcessingStatus.PROCESSED
        err_msg: str | None = None

        try:
            standard_payload = adapter.normalize_return_event(raw_payload, store_identifier)
            normalized_return_id = standard_payload.return_request.return_id
            if run_ai_analysis:
                pred = self._prediction_service.analyze(
                    PredictionAnalyzeRequest(
                        return_request=standard_payload.return_request,
                        customer=standard_payload.customer,
                        order=standard_payload.order,
                        order_item=standard_payload.order_item,
                        product=standard_payload.product,
                        metadata=RequestMetadata(
                            source_system=f"webhook:{platform.value}",
                            correlation_id=event_id,
                            persist_result=True,
                        ),
                    ),
                    organization_id=org_id,
                )
                prediction_id = pred.prediction_id
        except Exception as exc:
            proc_status = WebhookProcessingStatus.FAILED
            err_msg = str(exc)

        now = datetime.now(timezone.utc)
        event = WebhookEventModel(
            id=event_id,
            connection_id=conn.id if conn else None,
            organization_id=org_id,
            platform=platform,
            topic=topic,
            external_event_id=external_event_id,
            idempotency_key=idempotency_key,
            payload_hash=payload_hash,
            signature_verified=True,
            status=proc_status,
            normalized_return_id=normalized_return_id,
            prediction_id=prediction_id,
            error_message=err_msg,
            received_at=now,
            processed_at=now,
        )
        self._repository.save_webhook_event(event)
        if org_id:
            self._audit(
                organization_id=org_id,
                action="webhook_ingested",
                resource_type="webhook_event",
                resource_id=event_id,
                platform=platform.value,
                details={"topic": topic, "status": proc_status.value},
            )

        return WebhookIngestResponse(
            event_id=event_id,
            platform=platform,
            topic=topic,
            idempotency_key=idempotency_key,
            status=proc_status,
            duplicate=False,
            signature_verified=True,
            normalized_return_id=normalized_return_id,
            prediction_id=prediction_id,
            message=(
                "Webhook verified, normalized, and processed."
                if proc_status == WebhookProcessingStatus.PROCESSED
                else f"Webhook recorded with processing failure: {err_msg}"
            ),
            request_id=request_id_ctx.get(),
        )

    def get_n8n_contracts(self) -> N8nContractsResponse:
        contracts = [
            N8nWorkflowContract(
                workflow_key="wf_initial_sync",
                description="Triggered immediately after OAuth callback connects a new merchant store.",
                http_method="POST",
                endpoint_template="/api/v1/integrations/{connection_id}/sync",
                required_headers=["X-Organization-ID", "Content-Type"],
                request_schema_example={
                    "job_type": "initial_sync",
                    "limit": 50,
                    "run_ai_analysis": True,
                    "n8n_execution_id": "n8n_exec_001",
                },
                retry_policy={"max_retries": 3, "backoff": "exponential", "retry_on_status": [429, 502, 503]},
            ),
            N8nWorkflowContract(
                workflow_key="wf_scheduled_sync",
                description="Periodic cron workflow fetching incremental returns using stored cursor.",
                http_method="POST",
                endpoint_template="/api/v1/integrations/{connection_id}/sync",
                required_headers=["X-Organization-ID", "Content-Type"],
                request_schema_example={
                    "job_type": "scheduled_sync",
                    "cursor": "optional_last_cursor",
                    "limit": 50,
                    "run_ai_analysis": True,
                    "n8n_execution_id": "n8n_cron_042",
                },
                retry_policy={"max_retries": 3, "backoff": "exponential", "retry_on_status": [429, 500, 502, 503]},
            ),
            N8nWorkflowContract(
                workflow_key="wf_webhook_processing",
                description="Receives verified platform webhook events with idempotent duplicate protection.",
                http_method="POST",
                endpoint_template="/api/v1/integrations/{platform}/webhooks",
                required_headers=["Content-Type", "X-Shopify-Hmac-Sha256 | X-WC-Webhook-Signature | X-Amz-Spapi-Signature"],
                request_schema_example={"id": "event_123", "note": "Raw platform webhook JSON"},
                retry_policy={"idempotent": True, "safe_to_retry_on": [429, 500, 502, 503]},
            ),
            N8nWorkflowContract(
                workflow_key="wf_retry_and_status_poll",
                description="Polls sync job status and inspects failed records for DLQ/retry orchestration.",
                http_method="GET",
                endpoint_template="/api/v1/integrations/{connection_id}/status",
                required_headers=["X-Organization-ID"],
                request_schema_example={},
                retry_policy={"poll_interval_seconds": 15, "max_polls": 20},
            ),
            N8nWorkflowContract(
                workflow_key="wf_investigation_trigger",
                description="Launches Automated Return Investigation Agent for inspect/escalate predictions.",
                http_method="POST",
                endpoint_template="/api/v1/investigations",
                required_headers=["Authorization", "X-Organization-ID", "Content-Type"],
                request_schema_example={
                    "return_id": "ret_123",
                    "prediction_id": "pred_abc",
                    "trigger_reason": "escalate_or_high_uncertainty",
                    "include_counterfactual_probe": True,
                },
                retry_policy={"idempotent_key": "prediction_id", "max_retries": 2},
            ),
            N8nWorkflowContract(
                workflow_key="wf_adaptive_evidence_request",
                description="Computes required evidence items and creates retailer/customer collection tasks.",
                http_method="POST",
                endpoint_template="/api/v1/evidence/recommendations",
                required_headers=["Authorization", "X-Organization-ID", "Content-Type"],
                request_schema_example={
                    "return_id": "ret_123",
                    "prediction_id": "pred_abc",
                    "create_workflow_requests": True,
                },
                retry_policy={"deduplicate_pending_by_evidence_type": True},
            ),
            N8nWorkflowContract(
                workflow_key="wf_escalation_and_human_review",
                description="Routes escalated investigations to human reviewer queue and logs review decision.",
                http_method="PATCH",
                endpoint_template="/api/v1/investigations/{investigation_id}/review",
                required_headers=["Authorization", "X-Organization-ID", "Content-Type"],
                request_schema_example={
                    "status": "awaiting_human_review",
                    "reviewer_id": "ops_reviewer_01",
                    "decision_action": "inspect",
                    "notes": "Escalated by n8n WF-03 for manual verification.",
                },
                retry_policy={"preserve_human_review": True, "never_auto_reject": True},
            ),
            N8nWorkflowContract(
                workflow_key="wf_dispute_dossier_generation",
                description="Generates checksummed dispute dossier once evidence and investigation complete.",
                http_method="POST",
                endpoint_template="/api/v1/dossiers/generate",
                required_headers=["Authorization", "X-Organization-ID", "Content-Type"],
                request_schema_example={
                    "return_id": "ret_123",
                    "prediction_id": "pred_abc",
                    "investigation_id": "inv_xyz",
                },
                retry_policy={"max_retries": 2},
            ),
            N8nWorkflowContract(
                workflow_key="wf_n8n_escalate_workflow_import",
                description="Imports and validates an n8n-exported .json workflow file for Stage-2 Escalate Automation.",
                http_method="POST",
                endpoint_template="/api/v1/escalations/n8n/upload",
                required_headers=["Authorization", "X-Organization-ID", "Content-Type"],
                request_schema_example={
                    "name": "ReturnIQ Stage-2 Escalate Automation",
                    "nodes": [{"name": "Webhook", "type": "n8n-nodes-base.webhook", "parameters": {"path": "escalate"}}],
                    "connections": {},
                },
                retry_policy={"max_retries": 1},
            ),
            N8nWorkflowContract(
                workflow_key="wf_stage2_escalate_automation",
                description="Stage-2 AI agent auditing Stage-1 escalated returns thoroughly and returning 'reject' if abusive or 'accept' if maybe true.",
                http_method="POST",
                endpoint_template="/api/v1/escalations/automate",
                required_headers=["Authorization | X-ReturnIQ-N8N-Secret", "X-Organization-ID", "Content-Type"],
                request_schema_example={
                    "return_id": "RET-SOP4UCW0",
                    "workflow_id": "n8nwf_abc123",
                    "n8n_execution_id": "n8n_exec_900",
                    "trigger_reason": "stage1_escalated_recheck",
                },
                retry_policy={"stage1_preserved": True, "stage2_verdicts": ["accept", "reject"]},
            ),
        ]
        return N8nContractsResponse(contracts=contracts, request_id=request_id_ctx.get())

    def _audit(
        self,
        organization_id: str,
        action: str,
        resource_type: str,
        resource_id: str,
        platform: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        self._repository.append_audit_log(
            AuditLogModel(
                id=f"aud_{uuid.uuid4().hex[:16]}",
                organization_id=organization_id,
                action=action,
                resource_type=resource_type,
                resource_id=resource_id,
                platform=platform,
                request_id=request_id_ctx.get(),
                details=details or {},
            )
        )

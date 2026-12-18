"""Configurable persistence layer (in-memory dev store or Supabase PostgreSQL REST).

Keeps database configuration and storage completely decoupled from ML model logic.
"""

from collections.abc import Callable
from threading import RLock
from typing import Any, TypeVar

import httpx
from pydantic import BaseModel

from app.core.config import Settings
from app.core.exceptions import PersistenceError
from app.core.logging import get_logger
from app.db.models import (
    AuditLogModel,
    CounterfactualResultModel,
    DecisionAuditHistoryModel,
    DisputeDossierModel,
    EvidenceRecordModel,
    EvidenceRequestModel,
    InvestigationModel,
    InvestigationReportModel,
    N8nWorkflowDefinitionModel,
    PlatformConnectionModel,
    PlatformType,
    ReturnPredictionRecord,
    Stage2EscalationRecordModel,
    SyncJobModel,
    WebhookEventModel,
)


logger = get_logger(__name__)

ModelT = TypeVar("ModelT", bound=BaseModel)


class PredictionAndIntegrationRepository:
    """Repository supporting in-memory storage and configurable Supabase PostgREST persistence."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._lock = RLock()
        self._predictions: dict[str, dict[str, Any]] = {}
        self._connections: dict[str, PlatformConnectionModel] = {}
        self._sync_jobs: dict[str, SyncJobModel] = {}
        self._webhook_events: dict[str, WebhookEventModel] = {}
        self._webhook_idempotency_index: dict[str, str] = {}
        self._audit_logs: list[AuditLogModel] = []
        self._investigations: dict[str, InvestigationModel] = {}
        self._investigation_reports: dict[str, InvestigationReportModel] = {}
        self._evidence_records: dict[str, EvidenceRecordModel] = {}
        self._evidence_requests: dict[str, EvidenceRequestModel] = {}
        self._dispute_dossiers: dict[str, DisputeDossierModel] = {}
        self._counterfactual_results: dict[str, CounterfactualResultModel] = {}
        self._decision_history: list[DecisionAuditHistoryModel] = []
        self._n8n_workflows: dict[str, N8nWorkflowDefinitionModel] = {}
        self._escalation_automations: dict[str, Stage2EscalationRecordModel] = {}

    @property
    def backend_name(self) -> str:
        if self._settings.persistence_backend == "supabase" and self._settings.supabase_configured:
            return "supabase"
        return "memory"

    def _supabase_headers(self) -> dict[str, str]:
        if not self._settings.supabase_url or not self._settings.supabase_service_role_key:
            raise PersistenceError("Supabase persistence selected but credentials are missing.")
        return {
            "apikey": self._settings.supabase_service_role_key,
            "Authorization": f"Bearer {self._settings.supabase_service_role_key}",
            "Content-Type": "application/json",
            "Accept-Profile": self._settings.supabase_schema,
            "Content-Profile": self._settings.supabase_schema,
            "Prefer": "return=representation",
        }

    def _supabase_table_url(self, table: str) -> str:
        base = (self._settings.supabase_url or "").rstrip("/")
        return f"{base}/rest/v1/{table}"

    # ------------------------------------------------------------------
    # Predictions & Product History
    # ------------------------------------------------------------------
    def save_prediction(
        self,
        prediction_record: ReturnPredictionRecord,
    ) -> None:
        payload = prediction_record.model_dump(mode="json")
        if self.backend_name == "supabase":
            try:
                with httpx.Client(timeout=self._settings.supabase_timeout_seconds) as client:
                    resp = client.post(
                        self._supabase_table_url(self._settings.supabase_predictions_table),
                        headers=self._supabase_headers(),
                        json=payload,
                    )
                    resp.raise_for_status()
            except Exception as exc:
                raise PersistenceError(f"Failed to save prediction to Supabase: {exc}") from exc

        with self._lock:
            self._predictions[prediction_record.prediction_id] = payload

    def get_prediction(self, prediction_id: str) -> dict[str, Any] | None:
        if self.backend_name == "supabase":
            try:
                with httpx.Client(timeout=self._settings.supabase_timeout_seconds) as client:
                    resp = client.get(
                        self._supabase_table_url(self._settings.supabase_predictions_table),
                        headers=self._supabase_headers(),
                        params={"prediction_id": f"eq.{prediction_id}", "limit": 1},
                    )
                    resp.raise_for_status()
                    rows = resp.json()
                    if rows:
                        return rows[0]
            except Exception as exc:
                raise PersistenceError(f"Failed to fetch prediction from Supabase: {exc}") from exc

        with self._lock:
            return self._predictions.get(prediction_id)

    def list_predictions_for_product(self, product_id: str) -> list[dict[str, Any]]:
        if self.backend_name == "supabase":
            try:
                with httpx.Client(timeout=self._settings.supabase_timeout_seconds) as client:
                    resp = client.get(
                        self._supabase_table_url(self._settings.supabase_predictions_table),
                        headers=self._supabase_headers(),
                        params={"product_id": f"eq.{product_id}", "order": "created_at.desc"},
                    )
                    resp.raise_for_status()
                    return list(resp.json())
            except Exception as exc:
                raise PersistenceError(
                    f"Failed to fetch product predictions from Supabase: {exc}"
                ) from exc

        with self._lock:
            return [
                rec for rec in self._predictions.values() if rec.get("product_id") == product_id
            ]

    # ------------------------------------------------------------------
    # Platform Connections (org-isolated)
    # ------------------------------------------------------------------
    def save_connection(self, connection: PlatformConnectionModel) -> PlatformConnectionModel:
        if self.backend_name == "supabase":
            try:
                with httpx.Client(timeout=self._settings.supabase_timeout_seconds) as client:
                    resp = client.post(
                        self._supabase_table_url("platform_connections"),
                        headers={
                            **self._supabase_headers(),
                            "Prefer": "resolution=merge-duplicates,return=representation",
                        },
                        json=connection.model_dump(mode="json"),
                    )
                    resp.raise_for_status()
            except Exception as exc:
                raise PersistenceError(f"Failed to save connection to Supabase: {exc}") from exc

        with self._lock:
            self._connections[connection.id] = connection
        return connection

    def get_connection(
        self, connection_id: str, organization_id: str
    ) -> PlatformConnectionModel | None:
        with self._lock:
            conn = self._connections.get(connection_id)
            if conn is not None and conn.organization_id == organization_id:
                return conn
        if self.backend_name == "supabase":
            try:
                with httpx.Client(timeout=self._settings.supabase_timeout_seconds) as client:
                    resp = client.get(
                        self._supabase_table_url("platform_connections"),
                        headers=self._supabase_headers(),
                        params={
                            "id": f"eq.{connection_id}",
                            "organization_id": f"eq.{organization_id}",
                            "limit": 1,
                        },
                    )
                    resp.raise_for_status()
                    rows = resp.json()
                    if rows:
                        return PlatformConnectionModel(**rows[0])
            except Exception as exc:
                raise PersistenceError(f"Failed to query connection from Supabase: {exc}") from exc
        return None

    def find_connection_by_oauth_state(
        self, platform: PlatformType, oauth_state: str
    ) -> PlatformConnectionModel | None:
        with self._lock:
            for conn in self._connections.values():
                if conn.platform == platform and conn.oauth_state == oauth_state:
                    return conn
        return None

    def find_connection_by_store(
        self, platform: PlatformType, store_identifier: str
    ) -> PlatformConnectionModel | None:
        with self._lock:
            for conn in self._connections.values():
                if conn.platform == platform and conn.store_identifier == store_identifier:
                    return conn
        return None

    def list_connections(self, organization_id: str) -> list[PlatformConnectionModel]:
        with self._lock:
            return [
                conn
                for conn in self._connections.values()
                if conn.organization_id == organization_id
            ]

    def delete_connection(self, connection_id: str, organization_id: str) -> bool:
        with self._lock:
            conn = self._connections.get(connection_id)
            if conn is None or conn.organization_id != organization_id:
                return False
            del self._connections[connection_id]
            return True

    # ------------------------------------------------------------------
    # Sync Jobs
    # ------------------------------------------------------------------
    def save_sync_job(self, job: SyncJobModel) -> SyncJobModel:
        with self._lock:
            self._sync_jobs[job.id] = job
        return job

    def list_sync_jobs_for_connection(
        self, connection_id: str, organization_id: str
    ) -> list[SyncJobModel]:
        with self._lock:
            jobs = [
                job
                for job in self._sync_jobs.values()
                if job.connection_id == connection_id and job.organization_id == organization_id
            ]
        return sorted(jobs, key=lambda j: j.created_at, reverse=True)

    # ------------------------------------------------------------------
    # Webhook Events (Idempotency)
    # ------------------------------------------------------------------
    def get_webhook_by_idempotency_key(self, idempotency_key: str) -> WebhookEventModel | None:
        with self._lock:
            event_id = self._webhook_idempotency_index.get(idempotency_key)
            if event_id:
                return self._webhook_events.get(event_id)
        return None

    def save_webhook_event(self, event: WebhookEventModel) -> WebhookEventModel:
        with self._lock:
            self._webhook_events[event.id] = event
            self._webhook_idempotency_index[event.idempotency_key] = event.id
        return event

    # ------------------------------------------------------------------
    # Audit Logs
    # ------------------------------------------------------------------
    def append_audit_log(self, log: AuditLogModel) -> None:
        with self._lock:
            self._audit_logs.append(log)
        logger.info(
            "Audit event: %s on %s/%s",
            log.action,
            log.resource_type,
            log.resource_id,
            extra={
                "organization_id": log.organization_id,
                "platform": log.platform,
                "audit_action": log.action,
            },
        )

    def list_audit_logs(self, organization_id: str) -> list[AuditLogModel]:
        with self._lock:
            return [entry for entry in self._audit_logs if entry.organization_id == organization_id]

    # ------------------------------------------------------------------
    # Generic Supabase REST Helpers for Expansion Tables
    # ------------------------------------------------------------------
    def _supabase_upsert(self, table: str, payload: dict[str, Any]) -> None:
        if self.backend_name != "supabase":
            return
        try:
            with httpx.Client(timeout=self._settings.supabase_timeout_seconds) as client:
                resp = client.post(
                    self._supabase_table_url(table),
                    headers={
                        **self._supabase_headers(),
                        "Prefer": "resolution=merge-duplicates,return=representation",
                    },
                    json=payload,
                )
                resp.raise_for_status()
        except Exception as exc:
            raise PersistenceError(f"Failed to persist to Supabase table '{table}': {exc}") from exc

    def _supabase_query(self, table: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        if self.backend_name != "supabase":
            return []
        try:
            with httpx.Client(timeout=self._settings.supabase_timeout_seconds) as client:
                resp = client.get(
                    self._supabase_table_url(table),
                    headers=self._supabase_headers(),
                    params=params,
                )
                resp.raise_for_status()
                return list(resp.json())
        except Exception as exc:
            raise PersistenceError(f"Failed to query Supabase table '{table}': {exc}") from exc

    def get_prediction_record_for_org(
        self, prediction_id: str, organization_id: str | None = None
    ) -> dict[str, Any] | None:
        rec = self.get_prediction(prediction_id)
        if rec is None:
            return None
        if organization_id and rec.get("organization_id") not in (None, organization_id):
            return None
        return rec

    def _query_and_sync_models(
        self,
        *,
        table: str,
        params: dict[str, Any],
        model_cls: type[ModelT],
        cache: dict[str, ModelT],
        predicate: Callable[[ModelT], bool],
        sort_key: Callable[[ModelT], Any],
        reverse: bool = False,
    ) -> list[ModelT]:
        """Return deduplicated, deterministically ordered models with Supabase as source of truth."""
        if self.backend_name == "supabase":
            rows = self._supabase_query(table, params)
            by_id: dict[str, ModelT] = {}
            for row in rows:
                item = model_cls(**row)
                if predicate(item):
                    by_id[getattr(item, "id")] = item
            with self._lock:
                for item_id, item in by_id.items():
                    cache[item_id] = item
            return sorted(by_id.values(), key=sort_key, reverse=reverse)

        with self._lock:
            by_id = {
                item_id: item
                for item_id, item in cache.items()
                if predicate(item)
            }
        return sorted(by_id.values(), key=sort_key, reverse=reverse)

    def _get_model_by_id(
        self,
        *,
        table: str,
        record_id: str,
        organization_id: str,
        model_cls: type[ModelT],
        cache: dict[str, ModelT],
    ) -> ModelT | None:
        """Fetch an org-scoped record by ID, treating Supabase as authoritative when enabled."""
        if self.backend_name == "supabase":
            rows = self._supabase_query(
                table,
                {
                    "id": f"eq.{record_id}",
                    "organization_id": f"eq.{organization_id}",
                    "limit": 1,
                },
            )
            if not rows:
                return None
            item = model_cls(**rows[0])
            if getattr(item, "organization_id", None) != organization_id:
                return None
            with self._lock:
                cache[record_id] = item
            return item

        with self._lock:
            item = cache.get(record_id)
            if item is not None and getattr(item, "organization_id", None) == organization_id:
                return item
        return None

    def find_latest_prediction_by_return(
        self, return_id: str, organization_id: str | None = None
    ) -> dict[str, Any] | None:
        if self.backend_name == "supabase":
            params: dict[str, Any] = {
                "return_id": f"eq.{return_id}",
                "order": "created_at.desc",
                "limit": 1,
            }
            if organization_id:
                params["organization_id"] = f"eq.{organization_id}"
            rows = self._supabase_query(self._settings.supabase_predictions_table, params)
            for row in rows:
                if organization_id and row.get("organization_id") not in (None, organization_id):
                    continue
                pred_id = row.get("prediction_id")
                if pred_id:
                    with self._lock:
                        self._predictions[str(pred_id)] = row
                return row
            return None

        with self._lock:
            matches = [
                rec
                for rec in self._predictions.values()
                if rec.get("return_id") == return_id
                and (organization_id is None or rec.get("organization_id") in (None, organization_id))
            ]
        if matches:
            return sorted(matches, key=lambda r: str(r.get("created_at", "")), reverse=True)[0]
        return None

    # ------------------------------------------------------------------
    # Investigations & Reports
    # ------------------------------------------------------------------
    def save_investigation(self, inv: InvestigationModel) -> InvestigationModel:
        self._supabase_upsert("investigations", inv.model_dump(mode="json"))
        with self._lock:
            self._investigations[inv.id] = inv
        return inv

    def get_investigation(
        self, investigation_id: str, organization_id: str
    ) -> InvestigationModel | None:
        return self._get_model_by_id(
            table="investigations",
            record_id=investigation_id,
            organization_id=organization_id,
            model_cls=InvestigationModel,
            cache=self._investigations,
        )

    def list_investigations(
        self, organization_id: str, return_id: str | None = None
    ) -> list[InvestigationModel]:
        params: dict[str, Any] = {
            "organization_id": f"eq.{organization_id}",
            "order": "created_at.desc",
        }
        if return_id is not None:
            params["return_id"] = f"eq.{return_id}"
        return self._query_and_sync_models(
            table="investigations",
            params=params,
            model_cls=InvestigationModel,
            cache=self._investigations,
            predicate=lambda inv: (
                inv.organization_id == organization_id
                and (return_id is None or inv.return_id == return_id)
            ),
            sort_key=lambda x: (x.created_at, x.id),
            reverse=True,
        )

    def save_investigation_report(
        self, report: InvestigationReportModel
    ) -> InvestigationReportModel:
        self._supabase_upsert("investigation_reports", report.model_dump(mode="json"))
        with self._lock:
            self._investigation_reports[report.id] = report
        return report

    def list_reports_for_investigation(
        self, investigation_id: str, organization_id: str
    ) -> list[InvestigationReportModel]:
        return self._query_and_sync_models(
            table="investigation_reports",
            params={
                "investigation_id": f"eq.{investigation_id}",
                "organization_id": f"eq.{organization_id}",
                "order": "created_at.desc",
            },
            model_cls=InvestigationReportModel,
            cache=self._investigation_reports,
            predicate=lambda rep: (
                rep.investigation_id == investigation_id
                and rep.organization_id == organization_id
            ),
            sort_key=lambda x: (x.created_at, x.id),
            reverse=True,
        )

    def list_reports_for_return(
        self, return_id: str, organization_id: str
    ) -> list[InvestigationReportModel]:
        return self._query_and_sync_models(
            table="investigation_reports",
            params={
                "return_id": f"eq.{return_id}",
                "organization_id": f"eq.{organization_id}",
                "order": "created_at.desc",
            },
            model_cls=InvestigationReportModel,
            cache=self._investigation_reports,
            predicate=lambda rep: (
                rep.return_id == return_id
                and rep.organization_id == organization_id
            ),
            sort_key=lambda x: (x.created_at, x.id),
            reverse=True,
        )

    # ------------------------------------------------------------------
    # Evidence Chain & Adaptive Evidence Requests
    # ------------------------------------------------------------------
    def save_evidence_record(self, rec: EvidenceRecordModel) -> EvidenceRecordModel:
        self._supabase_upsert("evidence_records", rec.model_dump(mode="json"))
        with self._lock:
            self._evidence_records[rec.id] = rec
        return rec

    def get_evidence_record(
        self, evidence_id: str, organization_id: str
    ) -> EvidenceRecordModel | None:
        return self._get_model_by_id(
            table="evidence_records",
            record_id=evidence_id,
            organization_id=organization_id,
            model_cls=EvidenceRecordModel,
            cache=self._evidence_records,
        )

    def list_evidence_for_return(
        self, return_id: str, organization_id: str
    ) -> list[EvidenceRecordModel]:
        return self._query_and_sync_models(
            table="evidence_records",
            params={
                "return_id": f"eq.{return_id}",
                "organization_id": f"eq.{organization_id}",
                "order": "captured_at.asc",
            },
            model_cls=EvidenceRecordModel,
            cache=self._evidence_records,
            predicate=lambda rec: (
                rec.return_id == return_id
                and rec.organization_id == organization_id
            ),
            sort_key=lambda x: (x.captured_at, x.id),
            reverse=False,
        )

    def save_evidence_request(self, req: EvidenceRequestModel) -> EvidenceRequestModel:
        self._supabase_upsert("evidence_requests", req.model_dump(mode="json"))
        with self._lock:
            self._evidence_requests[req.id] = req
        return req

    def list_evidence_requests_for_return(
        self, return_id: str, organization_id: str
    ) -> list[EvidenceRequestModel]:
        return self._query_and_sync_models(
            table="evidence_requests",
            params={
                "return_id": f"eq.{return_id}",
                "organization_id": f"eq.{organization_id}",
                "order": "created_at.desc",
            },
            model_cls=EvidenceRequestModel,
            cache=self._evidence_requests,
            predicate=lambda req: (
                req.return_id == return_id
                and req.organization_id == organization_id
            ),
            sort_key=lambda x: (x.created_at, x.id),
            reverse=True,
        )

    # ------------------------------------------------------------------
    # Dispute Dossiers
    # ------------------------------------------------------------------
    def save_dispute_dossier(self, dossier: DisputeDossierModel) -> DisputeDossierModel:
        self._supabase_upsert("dispute_dossiers", dossier.model_dump(mode="json"))
        with self._lock:
            self._dispute_dossiers[dossier.id] = dossier
        return dossier

    def get_dispute_dossier(
        self, dossier_id: str, organization_id: str
    ) -> DisputeDossierModel | None:
        return self._get_model_by_id(
            table="dispute_dossiers",
            record_id=dossier_id,
            organization_id=organization_id,
            model_cls=DisputeDossierModel,
            cache=self._dispute_dossiers,
        )

    def list_dossiers_for_return(
        self, return_id: str, organization_id: str
    ) -> list[DisputeDossierModel]:
        return self._query_and_sync_models(
            table="dispute_dossiers",
            params={
                "return_id": f"eq.{return_id}",
                "organization_id": f"eq.{organization_id}",
                "order": "created_at.desc",
            },
            model_cls=DisputeDossierModel,
            cache=self._dispute_dossiers,
            predicate=lambda d: (
                d.return_id == return_id
                and d.organization_id == organization_id
            ),
            sort_key=lambda x: (x.created_at, x.id),
            reverse=True,
        )

    # ------------------------------------------------------------------
    # Counterfactual Results
    # ------------------------------------------------------------------
    def save_counterfactual_result(
        self, res: CounterfactualResultModel
    ) -> CounterfactualResultModel:
        self._supabase_upsert("counterfactual_results", res.model_dump(mode="json"))
        with self._lock:
            self._counterfactual_results[res.id] = res
        return res

    def get_counterfactual_result(
        self, counterfactual_id: str, organization_id: str
    ) -> CounterfactualResultModel | None:
        return self._get_model_by_id(
            table="counterfactual_results",
            record_id=counterfactual_id,
            organization_id=organization_id,
            model_cls=CounterfactualResultModel,
            cache=self._counterfactual_results,
        )

    # ------------------------------------------------------------------
    # Decision Audit History
    # ------------------------------------------------------------------
    def _upsert_decision_history_cache_locked(self, entry: DecisionAuditHistoryModel) -> None:
        for idx, existing in enumerate(self._decision_history):
            if existing.id == entry.id:
                self._decision_history[idx] = entry
                return
        self._decision_history.append(entry)

    def append_decision_history(
        self, entry: DecisionAuditHistoryModel
    ) -> DecisionAuditHistoryModel:
        self._supabase_upsert("decision_audit_history", entry.model_dump(mode="json"))
        with self._lock:
            self._upsert_decision_history_cache_locked(entry)
        return entry

    def list_decision_history_for_return(
        self, return_id: str, organization_id: str
    ) -> list[DecisionAuditHistoryModel]:
        if self.backend_name == "supabase":
            rows = self._supabase_query(
                "decision_audit_history",
                {
                    "return_id": f"eq.{return_id}",
                    "organization_id": f"eq.{organization_id}",
                    "order": "created_at.asc",
                },
            )
            by_id: dict[str, DecisionAuditHistoryModel] = {}
            for row in rows:
                item = DecisionAuditHistoryModel(**row)
                if item.return_id == return_id and item.organization_id == organization_id:
                    by_id[item.id] = item
            with self._lock:
                for item in by_id.values():
                    self._upsert_decision_history_cache_locked(item)
            return sorted(by_id.values(), key=lambda x: x.created_at)

        with self._lock:
            by_id = {
                h.id: h
                for h in self._decision_history
                if h.return_id == return_id and h.organization_id == organization_id
            }
        return sorted(by_id.values(), key=lambda x: x.created_at)

    # ------------------------------------------------------------------
    # Stage-2 Escalate Automation & Imported n8n Workflows
    # ------------------------------------------------------------------
    def save_n8n_workflow(
        self, wf: N8nWorkflowDefinitionModel
    ) -> N8nWorkflowDefinitionModel:
        self._supabase_upsert("n8n_workflows", wf.model_dump(mode="json"))
        with self._lock:
            self._n8n_workflows[wf.id] = wf
        return wf

    def get_n8n_workflow(
        self, workflow_id: str, organization_id: str
    ) -> N8nWorkflowDefinitionModel | None:
        return self._get_model_by_id(
            table="n8n_workflows",
            record_id=workflow_id,
            organization_id=organization_id,
            model_cls=N8nWorkflowDefinitionModel,
            cache=self._n8n_workflows,
        )

    def list_n8n_workflows(self, organization_id: str) -> list[N8nWorkflowDefinitionModel]:
        return self._query_and_sync_models(
            table="n8n_workflows",
            params={"organization_id": f"eq.{organization_id}", "order": "updated_at.desc"},
            model_cls=N8nWorkflowDefinitionModel,
            cache=self._n8n_workflows,
            predicate=lambda wf: wf.organization_id == organization_id,
            sort_key=lambda x: (x.updated_at, x.id),
            reverse=True,
        )

    def save_escalation_automation(
        self, rec: Stage2EscalationRecordModel
    ) -> Stage2EscalationRecordModel:
        self._supabase_upsert("escalation_automations", rec.model_dump(mode="json"))
        with self._lock:
            self._escalation_automations[rec.id] = rec
        return rec

    def get_escalation_automation(
        self, escalation_id: str, organization_id: str
    ) -> Stage2EscalationRecordModel | None:
        return self._get_model_by_id(
            table="escalation_automations",
            record_id=escalation_id,
            organization_id=organization_id,
            model_cls=Stage2EscalationRecordModel,
            cache=self._escalation_automations,
        )

    def list_escalation_automations(
        self, organization_id: str, return_id: str | None = None
    ) -> list[Stage2EscalationRecordModel]:
        params: dict[str, Any] = {
            "organization_id": f"eq.{organization_id}",
            "order": "created_at.desc",
        }
        if return_id is not None:
            params["return_id"] = f"eq.{return_id}"
        return self._query_and_sync_models(
            table="escalation_automations",
            params=params,
            model_cls=Stage2EscalationRecordModel,
            cache=self._escalation_automations,
            predicate=lambda rec: (
                rec.organization_id == organization_id
                and (return_id is None or rec.return_id == return_id)
            ),
            sort_key=lambda x: (x.created_at, x.id),
            reverse=True,
        )

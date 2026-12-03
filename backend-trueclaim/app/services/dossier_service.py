"""Service for Dispute Dossier generation and retrieval (Module B)."""

from datetime import datetime, timezone
import hashlib
import json
import uuid

from app.core.constants import HUMAN_REVIEW_POLICY_NOTE
from app.core.exceptions import ResourceNotFoundError
from app.core.logging import request_id_ctx
from app.db.models import DecisionAuditHistoryModel, DisputeDossierModel
from app.schemas.expansion import DossierGenerateRequest, DisputeDossierPublic
from app.services.persistence import PredictionAndIntegrationRepository


class DossierService:
    """Compiles structured, tamper-evident dispute dossiers from return evidence & history."""

    def __init__(self, repository: PredictionAndIntegrationRepository) -> None:
        self._repository = repository

    def generate_dossier(
        self,
        organization_id: str,
        actor_id: str,
        request: DossierGenerateRequest,
    ) -> DisputeDossierPublic:
        pred_record = None
        if request.prediction_id:
            pred_record = self._repository.get_prediction_record_for_org(
                request.prediction_id, organization_id
            )
        if pred_record is None:
            pred_record = self._repository.find_latest_prediction_by_return(
                request.return_id, organization_id
            )

        evidence = self._repository.list_evidence_for_return(request.return_id, organization_id)
        reports = self._repository.list_reports_for_return(request.return_id, organization_id)
        history = self._repository.list_decision_history_for_return(
            request.return_id, organization_id
        )

        if pred_record is None and not evidence and not reports and not history:
            raise ResourceNotFoundError(
                f"No return prediction, evidence, or investigation data found for return '{request.return_id}'."
            )

        resolved_pred_id = (
            pred_record.get("prediction_id") if pred_record else request.prediction_id
        )
        return_context = (pred_record or {}).get("request_payload") or {
            "return_id": request.return_id,
            "customer_id": (pred_record or {}).get("customer_id"),
            "order_id": (pred_record or {}).get("order_id"),
            "product_id": (pred_record or {}).get("product_id"),
        }
        ai_assessment = (pred_record or {}).get("response_payload") or {}
        evidence_chain = [e.model_dump(mode="json") for e in evidence]
        investigation_reports = [r.model_dump(mode="json") for r in reports]
        decision_history = [h.model_dump(mode="json") for h in history]

        canonical_body = {
            "return_id": request.return_id,
            "prediction_id": resolved_pred_id,
            "return_context": return_context,
            "ai_assessment": ai_assessment,
            "evidence_chain": evidence_chain,
            "investigation_reports": investigation_reports,
            "decision_history": decision_history,
        }
        checksum = hashlib.sha256(
            json.dumps(canonical_body, sort_keys=True, default=str).encode("utf-8")
        ).hexdigest()

        now = datetime.now(timezone.utc)
        summary = (
            f"Dispute dossier for return '{request.return_id}' compiling "
            f"{len(evidence_chain)} evidence record(s), {len(investigation_reports)} investigation "
            f"report(s), and {len(decision_history)} decision/audit event(s)."
        )

        dossier = DisputeDossierModel(
            id=f"dos_{uuid.uuid4().hex[:16]}",
            organization_id=organization_id,
            return_id=request.return_id,
            prediction_id=resolved_pred_id,
            investigation_id=request.investigation_id,
            dossier_checksum=checksum,
            summary=summary,
            return_context=return_context,
            ai_assessment=ai_assessment,
            evidence_chain=evidence_chain,
            investigation_reports=investigation_reports,
            decision_history=decision_history,
            policy_statement=HUMAN_REVIEW_POLICY_NOTE,
            generated_by=actor_id,
            created_at=now,
        )
        self._repository.save_dispute_dossier(dossier)
        self._repository.append_decision_history(
            DecisionAuditHistoryModel(
                id=f"dhist_{uuid.uuid4().hex[:16]}",
                organization_id=organization_id,
                return_id=request.return_id,
                prediction_id=resolved_pred_id,
                investigation_id=request.investigation_id,
                event_type="dossier_generated",
                actor_id=actor_id,
                rationale=summary,
                details={"dossier_id": dossier.id, "checksum": checksum},
                created_at=now,
            )
        )

        return DisputeDossierPublic(**dossier.model_dump(), request_id=request_id_ctx.get())

    def get_dossier(self, dossier_id: str, organization_id: str) -> DisputeDossierPublic:
        dossier = self._repository.get_dispute_dossier(dossier_id, organization_id)
        if dossier is None:
            raise ResourceNotFoundError(
                f"Dispute dossier '{dossier_id}' not found for organization '{organization_id}'."
            )
        return DisputeDossierPublic(**dossier.model_dump(), request_id=request_id_ctx.get())

"""Services for Evidence Chain (Module B) and Adaptive Evidence Collection (Module D)."""

from datetime import datetime, timedelta, timezone
import uuid

from app.core.exceptions import ResourceNotFoundError
from app.core.logging import request_id_ctx
from app.db.models import (
    DecisionAuditHistoryModel,
    EvidenceRecordModel,
    EvidenceRequestModel,
    EvidenceRequestStatus,
)
from app.ml.adaptive_evidence import AdaptiveEvidenceEngine
from app.schemas.expansion import (
    AdaptiveEvidenceRequest,
    AdaptiveEvidenceResponse,
    EvidenceChainResponse,
    EvidenceInspectRequest,
    EvidenceRecordCreateRequest,
    EvidenceRecordPublic,
    EvidenceRequestPublic,
)
from app.schemas.prediction import PredictionAnalyzeResponse
from app.schemas.return_data import ReturnAnalysisPayload
from app.services.persistence import PredictionAndIntegrationRepository


def _to_public_evidence(rec: EvidenceRecordModel) -> EvidenceRecordPublic:
    return EvidenceRecordPublic(**rec.model_dump())


def _to_public_request(req: EvidenceRequestModel) -> EvidenceRequestPublic:
    return EvidenceRequestPublic(**req.model_dump())


class EvidenceService:
    """Manages timestamped evidence chains, inspection outcomes, and adaptive collection tasks."""

    def __init__(
        self,
        repository: PredictionAndIntegrationRepository,
        adaptive_engine: AdaptiveEvidenceEngine,
    ) -> None:
        self._repository = repository
        self._adaptive = adaptive_engine

    def add_evidence(
        self,
        organization_id: str,
        actor_id: str,
        request: EvidenceRecordCreateRequest,
    ) -> EvidenceRecordPublic:
        now = datetime.now(timezone.utc)
        captured_at = request.captured_at or now
        if captured_at.tzinfo is None:
            captured_at = captured_at.replace(tzinfo=timezone.utc)

        rec = EvidenceRecordModel(
            id=f"evd_{uuid.uuid4().hex[:16]}",
            organization_id=organization_id,
            return_id=request.return_id,
            prediction_id=request.prediction_id,
            investigation_id=request.investigation_id,
            evidence_type=request.evidence_type,
            source=request.source,
            title=request.title,
            description=request.description,
            storage_uri=request.storage_uri,
            sha256_checksum=request.sha256_checksum,
            metadata=request.metadata,
            captured_at=captured_at,
            created_at=now,
        )
        self._repository.save_evidence_record(rec)

        # Fulfill matching pending evidence requests
        reqs = self._repository.list_evidence_requests_for_return(
            request.return_id, organization_id
        )
        for req in reqs:
            should_fulfill = (
                request.fulfill_request_id == req.id
                or (
                    req.status == EvidenceRequestStatus.PENDING
                    and req.evidence_type == request.evidence_type
                )
            )
            if should_fulfill:
                self._repository.save_evidence_request(
                    req.model_copy(
                        update={
                            "status": EvidenceRequestStatus.SUBMITTED,
                            "fulfilled_by_evidence_id": rec.id,
                            "updated_at": now,
                        }
                    )
                )

        self._repository.append_decision_history(
            DecisionAuditHistoryModel(
                id=f"dhist_{uuid.uuid4().hex[:16]}",
                organization_id=organization_id,
                return_id=request.return_id,
                prediction_id=request.prediction_id,
                investigation_id=request.investigation_id,
                event_type="evidence_recorded",
                actor_id=actor_id,
                rationale=f"Recorded {request.evidence_type.value} evidence from {request.source.value}.",
                details={"evidence_id": rec.id, "title": rec.title},
                created_at=now,
            )
        )
        return _to_public_evidence(rec)

    def inspect_evidence(
        self,
        evidence_id: str,
        organization_id: str,
        request: EvidenceInspectRequest,
    ) -> EvidenceRecordPublic:
        rec = self._repository.get_evidence_record(evidence_id, organization_id)
        if rec is None:
            raise ResourceNotFoundError(
                f"Evidence record '{evidence_id}' not found for organization '{organization_id}'."
            )
        now = datetime.now(timezone.utc)
        updated = rec.model_copy(
            update={
                "inspection_outcome": request.inspection_outcome,
                "inspector_id": request.inspector_id,
                "inspector_notes": request.inspector_notes,
                "inspected_at": now,
            }
        )
        self._repository.save_evidence_record(updated)

        # Update linked evidence request if fulfilled by this record
        for req in self._repository.list_evidence_requests_for_return(
            updated.return_id, organization_id
        ):
            if req.fulfilled_by_evidence_id == updated.id:
                self._repository.save_evidence_request(
                    req.model_copy(
                        update={"status": EvidenceRequestStatus.VERIFIED, "updated_at": now}
                    )
                )

        self._repository.append_decision_history(
            DecisionAuditHistoryModel(
                id=f"dhist_{uuid.uuid4().hex[:16]}",
                organization_id=organization_id,
                return_id=updated.return_id,
                prediction_id=updated.prediction_id,
                investigation_id=updated.investigation_id,
                event_type="evidence_inspected",
                actor_id=request.inspector_id,
                rationale=(
                    f"Evidence '{updated.title}' marked '{request.inspection_outcome.value}'."
                ),
                details={"evidence_id": updated.id, "notes": request.inspector_notes},
                created_at=now,
            )
        )
        return _to_public_evidence(updated)

    def get_evidence_chain(
        self, return_id: str, organization_id: str
    ) -> EvidenceChainResponse:
        records = self._repository.list_evidence_for_return(return_id, organization_id)
        reqs = self._repository.list_evidence_requests_for_return(return_id, organization_id)
        return EvidenceChainResponse(
            return_id=return_id,
            organization_id=organization_id,
            evidence_records=[_to_public_evidence(r) for r in records],
            evidence_requests=[_to_public_request(q) for q in reqs],
            total_records=len(records),
            request_id=request_id_ctx.get(),
        )

    def recommend_adaptive_evidence(
        self,
        organization_id: str,
        request: AdaptiveEvidenceRequest,
    ) -> AdaptiveEvidenceResponse:
        pred_record = None
        if request.prediction_id:
            pred_record = self._repository.get_prediction_record_for_org(
                request.prediction_id, organization_id
            )
        if pred_record is None:
            pred_record = self._repository.find_latest_prediction_by_return(
                request.return_id, organization_id
            )

        prediction: PredictionAnalyzeResponse | None = None
        payload: ReturnAnalysisPayload | None = request.payload
        resolved_pred_id = request.prediction_id

        if pred_record is not None:
            resolved_pred_id = pred_record.get("prediction_id") or resolved_pred_id
            if pred_record.get("response_payload"):
                prediction = PredictionAnalyzeResponse(**pred_record["response_payload"])
            if payload is None and pred_record.get("request_payload"):
                payload = ReturnAnalysisPayload(**pred_record["request_payload"])

        existing = self._repository.list_evidence_for_return(request.return_id, organization_id)
        latest_report = None
        if request.investigation_id:
            reports = self._repository.list_reports_for_investigation(
                request.investigation_id, organization_id
            )
            latest_report = reports[0] if reports else None

        recs, summary = self._adaptive.recommend(
            return_id=request.return_id,
            payload=payload,
            prediction=prediction,
            existing_evidence=existing,
            latest_report=latest_report,
        )

        created_requests: list[EvidenceRequestPublic] = []
        if request.create_workflow_requests:
            existing_reqs = self._repository.list_evidence_requests_for_return(
                request.return_id, organization_id
            )
            active_types = {
                r.evidence_type
                for r in existing_reqs
                if r.status in (EvidenceRequestStatus.PENDING, EvidenceRequestStatus.SUBMITTED)
            }
            now = datetime.now(timezone.utc)
            for item in recs:
                if item.already_collected or item.evidence_type in active_types:
                    continue
                req_model = EvidenceRequestModel(
                    id=f"evreq_{uuid.uuid4().hex[:16]}",
                    organization_id=organization_id,
                    return_id=request.return_id,
                    prediction_id=resolved_pred_id,
                    investigation_id=request.investigation_id,
                    evidence_type=item.evidence_type,
                    priority=item.priority,
                    rationale=item.rationale,
                    instructions=item.instructions,
                    status=EvidenceRequestStatus.PENDING,
                    due_at=now + timedelta(days=3),
                    created_at=now,
                    updated_at=now,
                )
                self._repository.save_evidence_request(req_model)
                created_requests.append(_to_public_request(req_model))

        return AdaptiveEvidenceResponse(
            return_id=request.return_id,
            prediction_id=resolved_pred_id,
            collection_required=any(not r.already_collected for r in recs),
            recommendations=recs,
            created_requests=created_requests,
            rationale_summary=summary,
            request_id=request_id_ctx.get(),
        )

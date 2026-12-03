"""Service for Automated Return Investigation management and human-review routing."""

from datetime import datetime, timezone
import uuid

from app.agents.investigation_agent import ReturnInvestigationAgent
from app.core.exceptions import ResourceNotFoundError
from app.core.logging import request_id_ctx
from app.db.models import (
    DecisionAuditHistoryModel,
    InvestigationModel,
    InvestigationReportModel,
    InvestigationStatus,
)
from app.schemas.expansion import (
    InvestigationCreateRequest,
    InvestigationListResponse,
    InvestigationPublic,
    InvestigationReportPublic,
    InvestigationReviewUpdateRequest,
    InvestigationToolTraceItem,
)
from app.schemas.prediction import PredictionAnalyzeRequest, PredictionAnalyzeResponse
from app.schemas.return_data import RequestMetadata, ReturnAnalysisPayload
from app.services.persistence import PredictionAndIntegrationRepository
from app.services.prediction_service import PredictionService


def _to_public_report(rep: InvestigationReportModel) -> InvestigationReportPublic:
    return InvestigationReportPublic(
        id=rep.id,
        investigation_id=rep.investigation_id,
        return_id=rep.return_id,
        agent_execution_mode=rep.agent_execution_mode,
        executive_summary=rep.executive_summary,
        risk_assessment=rep.risk_assessment,
        supporting_signals=rep.supporting_signals,
        mitigating_signals=rep.mitigating_signals,
        evidence_gaps=rep.evidence_gaps,
        recommended_next_steps=rep.recommended_next_steps,
        escalation_recommended=rep.escalation_recommended,
        human_review_required=rep.human_review_required,
        created_at=rep.created_at,
    )


class InvestigationService:
    """Manages automated return investigations, reports, and human-review escalation."""

    def __init__(
        self,
        repository: PredictionAndIntegrationRepository,
        prediction_service: PredictionService,
        agent: ReturnInvestigationAgent,
    ) -> None:
        self._repository = repository
        self._prediction_service = prediction_service
        self._agent = agent

    def create_and_run(
        self,
        organization_id: str,
        actor_id: str,
        request: InvestigationCreateRequest,
    ) -> InvestigationPublic:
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

        if pred_record is not None:
            if pred_record.get("response_payload"):
                prediction = PredictionAnalyzeResponse(**pred_record["response_payload"])
            if payload is None and pred_record.get("request_payload"):
                payload = ReturnAnalysisPayload(**pred_record["request_payload"])
        elif payload is not None:
            # Run AI analysis first so investigation has full ML/NLP/SHAP/decision context
            prediction = self._prediction_service.analyze(
                PredictionAnalyzeRequest(
                    return_request=payload.return_request,
                    customer=payload.customer,
                    order=payload.order,
                    order_item=payload.order_item,
                    product=payload.product,
                    metadata=RequestMetadata(
                        source_system="investigation_agent",
                        persist_result=True,
                    ),
                ),
                organization_id=organization_id,
            )

        if prediction is None and payload is None:
            raise ResourceNotFoundError(
                f"Cannot launch investigation for return '{request.return_id}': "
                "neither a stored prediction nor a return payload was provided."
            )

        agent_output = self._agent.investigate(
            organization_id=organization_id,
            return_id=request.return_id,
            trigger_reason=request.trigger_reason,
            prediction=prediction,
            payload=payload,
            include_counterfactual_probe=request.include_counterfactual_probe,
        )

        now = datetime.now(timezone.utc)
        inv_id = f"inv_{uuid.uuid4().hex[:16]}"
        rep_id = f"irep_{uuid.uuid4().hex[:16]}"

        if agent_output.escalation_recommended:
            inv_status = InvestigationStatus.ESCALATED
        elif agent_output.evidence_gaps:
            inv_status = InvestigationStatus.AWAITING_EVIDENCE
        elif agent_output.human_review_required:
            inv_status = InvestigationStatus.AWAITING_HUMAN_REVIEW
        else:
            inv_status = InvestigationStatus.COMPLETED

        inv_model = InvestigationModel(
            id=inv_id,
            organization_id=organization_id,
            return_id=request.return_id,
            prediction_id=prediction.prediction_id if prediction else request.prediction_id,
            order_id=payload.order.order_id if payload else (pred_record or {}).get("order_id"),
            customer_id=payload.customer.customer_id if payload else (pred_record or {}).get("customer_id"),
            product_id=payload.product.product_id if payload else (pred_record or {}).get("product_id"),
            status=inv_status,
            trigger_reason=request.trigger_reason,
            agent_execution_mode=agent_output.agent_execution_mode,
            llm_provider=agent_output.llm_provider,
            llm_model=agent_output.llm_model,
            human_review_required=agent_output.human_review_required,
            assigned_reviewer_id=request.assigned_reviewer_id,
            tool_trace=agent_output.tool_trace,
            created_at=now,
            updated_at=now,
            completed_at=now if inv_status == InvestigationStatus.COMPLETED else None,
        )
        self._repository.save_investigation(inv_model)

        rep_model = InvestigationReportModel(
            id=rep_id,
            investigation_id=inv_id,
            organization_id=organization_id,
            return_id=request.return_id,
            agent_execution_mode=agent_output.agent_execution_mode,
            executive_summary=agent_output.executive_summary,
            risk_assessment=agent_output.risk_assessment,
            supporting_signals=agent_output.supporting_signals,
            mitigating_signals=agent_output.mitigating_signals,
            evidence_gaps=agent_output.evidence_gaps,
            recommended_next_steps=agent_output.recommended_next_steps,
            escalation_recommended=agent_output.escalation_recommended,
            human_review_required=agent_output.human_review_required,
            raw_findings=agent_output.raw_findings,
            created_at=now,
        )
        self._repository.save_investigation_report(rep_model)

        self._repository.append_decision_history(
            DecisionAuditHistoryModel(
                id=f"dhist_{uuid.uuid4().hex[:16]}",
                organization_id=organization_id,
                return_id=request.return_id,
                prediction_id=inv_model.prediction_id,
                investigation_id=inv_id,
                event_type="investigation_report",
                actor_id=actor_id,
                new_action="escalate" if agent_output.escalation_recommended else "inspect",
                rationale=agent_output.executive_summary,
                details={
                    "agent_execution_mode": agent_output.agent_execution_mode.value,
                    "status": inv_status.value,
                    "report_id": rep_id,
                },
                created_at=now,
            )
        )

        return self._to_public(inv_model, rep_model)

    def get_investigation(self, investigation_id: str, organization_id: str) -> InvestigationPublic:
        inv = self._repository.get_investigation(investigation_id, organization_id)
        if inv is None:
            raise ResourceNotFoundError(
                f"Investigation '{investigation_id}' not found for organization '{organization_id}'."
            )
        reports = self._repository.list_reports_for_investigation(investigation_id, organization_id)
        return self._to_public(inv, reports[0] if reports else None)

    def list_investigations(
        self, organization_id: str, return_id: str | None = None
    ) -> InvestigationListResponse:
        invs = self._repository.list_investigations(organization_id, return_id=return_id)
        items: list[InvestigationPublic] = []
        for inv in invs:
            reports = self._repository.list_reports_for_investigation(inv.id, organization_id)
            items.append(self._to_public(inv, reports[0] if reports else None))
        return InvestigationListResponse(
            organization_id=organization_id,
            investigations=items,
            total=len(items),
            request_id=request_id_ctx.get(),
        )

    def update_human_review(
        self,
        investigation_id: str,
        organization_id: str,
        request: InvestigationReviewUpdateRequest,
    ) -> InvestigationPublic:
        inv = self._repository.get_investigation(investigation_id, organization_id)
        if inv is None:
            raise ResourceNotFoundError(
                f"Investigation '{investigation_id}' not found for organization '{organization_id}'."
            )
        now = datetime.now(timezone.utc)
        updated = inv.model_copy(
            update={
                "status": request.status,
                "assigned_reviewer_id": request.reviewer_id,
                "human_review_required": request.status
                not in (InvestigationStatus.COMPLETED, InvestigationStatus.CLOSED),
                "updated_at": now,
                "completed_at": (
                    now
                    if request.status in (InvestigationStatus.COMPLETED, InvestigationStatus.CLOSED)
                    else inv.completed_at
                ),
            }
        )
        self._repository.save_investigation(updated)
        self._repository.append_decision_history(
            DecisionAuditHistoryModel(
                id=f"dhist_{uuid.uuid4().hex[:16]}",
                organization_id=organization_id,
                return_id=updated.return_id,
                prediction_id=updated.prediction_id,
                investigation_id=updated.id,
                event_type="human_review",
                actor_id=request.reviewer_id,
                new_action=request.decision_action.value if request.decision_action else None,
                rationale=request.notes,
                details={"investigation_status": request.status.value},
                created_at=now,
            )
        )
        reports = self._repository.list_reports_for_investigation(updated.id, organization_id)
        return self._to_public(updated, reports[0] if reports else None)

    @staticmethod
    def _to_public(
        inv: InvestigationModel, latest_report: InvestigationReportModel | None
    ) -> InvestigationPublic:
        return InvestigationPublic(
            id=inv.id,
            organization_id=inv.organization_id,
            return_id=inv.return_id,
            prediction_id=inv.prediction_id,
            order_id=inv.order_id,
            customer_id=inv.customer_id,
            product_id=inv.product_id,
            status=inv.status,
            trigger_reason=inv.trigger_reason,
            agent_execution_mode=inv.agent_execution_mode,
            llm_provider=inv.llm_provider,
            llm_model=inv.llm_model,
            human_review_required=inv.human_review_required,
            assigned_reviewer_id=inv.assigned_reviewer_id,
            tool_trace=[InvestigationToolTraceItem(**t) for t in inv.tool_trace],
            latest_report=_to_public_report(latest_report) if latest_report else None,
            created_at=inv.created_at,
            updated_at=inv.updated_at,
            completed_at=inv.completed_at,
            request_id=request_id_ctx.get(),
        )

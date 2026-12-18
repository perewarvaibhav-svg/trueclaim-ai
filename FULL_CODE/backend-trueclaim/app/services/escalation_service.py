"""Service coordinating n8n-exported JSON workflow parsing and Stage-2 Escalate Automation."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from typing import TYPE_CHECKING, Any
import uuid

from app.agents.escalation_agent import (
    EscalationAutomationAgent,
    ParsedN8nWorkflow,
    extract_items_from_n8n_data,
    parse_n8n_workflow_export,
)
from app.core.exceptions import DataValidationError, ResourceNotFoundError
from app.core.logging import request_id_ctx
from app.db.models import (
    AuditLogModel,
    DecisionAuditHistoryModel,
    EvidenceRequestStatus,
    InvestigationModel,
    InvestigationReportModel,
    InvestigationStatus,
    N8nWorkflowDefinitionModel,
    Stage2EscalationRecordModel,
    TERMINAL_INVESTIGATION_STATUSES,
)
from app.schemas.escalations import (
    EscalationAutomateRequest,
    EscalationAutomationListResponse,
    EscalationAutomationPublic,
    EscalationCheckItem,
    N8nWorkflowDetailPublic,
    N8nWorkflowExecutionResponse,
    N8nWorkflowListResponse,
    N8nWorkflowPublic,
)
from app.schemas.prediction import PredictionAnalyzeRequest, PredictionAnalyzeResponse
from app.schemas.return_data import RequestMetadata, ReturnAnalysisPayload
from app.services.persistence import PredictionAndIntegrationRepository
from app.services.prediction_service import PredictionService

if TYPE_CHECKING:
    from app.services.r2_workspace_service import R2WorkspaceService


def _to_public_workflow(
    model: N8nWorkflowDefinitionModel,
    parsed: ParsedN8nWorkflow | None = None,
) -> N8nWorkflowPublic:
    nodes = parsed.parsed_nodes if parsed is not None else []
    if not nodes:
        p = parse_n8n_workflow_export(model.workflow_json)
        nodes = p.parsed_nodes
    return N8nWorkflowPublic(
        id=model.id,
        organization_id=model.organization_id,
        external_workflow_id=model.external_workflow_id,
        name=model.name,
        active=model.active,
        node_count=model.node_count,
        trigger_nodes=model.trigger_nodes,
        ai_agent_nodes=model.ai_agent_nodes,
        llm_nodes=model.llm_nodes,
        decision_nodes=model.decision_nodes,
        http_endpoints=model.http_endpoints,
        pinned_return_ids=model.pinned_return_ids,
        parsed_nodes=nodes,
        workflow_sha256=model.workflow_sha256,
        summary=model.summary,
        warnings=model.warnings,
        uploaded_by=model.uploaded_by,
        created_at=model.created_at,
        updated_at=model.updated_at,
        request_id=request_id_ctx.get(),
    )


def _to_public_escalation(rec: Stage2EscalationRecordModel) -> EscalationAutomationPublic:
    return EscalationAutomationPublic(
        id=rec.id,
        organization_id=rec.organization_id,
        return_id=rec.return_id,
        prediction_id=rec.prediction_id,
        investigation_id=rec.investigation_id,
        workflow_id=rec.workflow_id,
        n8n_execution_id=rec.n8n_execution_id,
        stage1_decision=rec.stage1_decision,
        stage1_abuse_probability=rec.stage1_abuse_probability,
        verdict=rec.verdict,
        verdict_confidence=rec.verdict_confidence,
        is_maybe_true=rec.is_maybe_true,
        is_confirmed_abusive=rec.is_confirmed_abusive,
        why_escalated=rec.why_escalated,
        thorough_checks=[EscalationCheckItem(**c) for c in rec.thorough_checks],
        supporting_abuse_points=rec.supporting_abuse_points,
        accept_plausibility_points=rec.accept_plausibility_points,
        reasoning_summary=rec.reasoning_summary,
        counterfactual_flipped=rec.counterfactual_flipped,
        agent_execution_mode=rec.agent_execution_mode,
        llm_provider=rec.llm_provider,
        llm_model=rec.llm_model,
        created_at=rec.created_at,
        request_id=request_id_ctx.get(),
    )


class EscalationService:
    """Manages imported n8n Escalate workflows and Stage-2 AI reject/accept re-verification."""

    def __init__(
        self,
        repository: PredictionAndIntegrationRepository,
        prediction_service: PredictionService,
        escalation_agent: EscalationAutomationAgent,
        r2_workspace_service: "R2WorkspaceService | None" = None,
    ) -> None:
        self._repository = repository
        self._prediction_service = prediction_service
        self._agent = escalation_agent
        self._r2_workspace = r2_workspace_service

    def import_n8n_workflow(
        self,
        organization_id: str,
        actor_id: str,
        raw_json: dict[str, Any] | list[dict[str, Any]],
    ) -> N8nWorkflowPublic:
        model, parsed = self._store_parsed_workflow(organization_id, actor_id, raw_json)
        return _to_public_workflow(model, parsed)

    def _store_parsed_workflow(
        self,
        organization_id: str,
        actor_id: str,
        raw_json: dict[str, Any] | list[Any],
    ) -> tuple[N8nWorkflowDefinitionModel, ParsedN8nWorkflow]:
        parsed = parse_n8n_workflow_export(raw_json)
        now = datetime.now(timezone.utc)
        wf_id = f"n8nwf_{uuid.uuid4().hex[:16]}"
        model = N8nWorkflowDefinitionModel(
            id=wf_id,
            organization_id=organization_id,
            external_workflow_id=parsed.external_workflow_id,
            name=parsed.name,
            active=parsed.active,
            node_count=parsed.node_count,
            trigger_nodes=parsed.trigger_nodes,
            ai_agent_nodes=parsed.ai_agent_nodes,
            llm_nodes=parsed.llm_nodes,
            decision_nodes=parsed.decision_nodes,
            http_endpoints=parsed.http_endpoints,
            pinned_return_ids=parsed.pinned_return_ids,
            workflow_sha256=parsed.workflow_sha256,
            summary=parsed.summary,
            warnings=parsed.warnings,
            workflow_json=parsed.workflow_json,
            uploaded_by=actor_id,
            created_at=now,
            updated_at=now,
        )
        self._repository.save_n8n_workflow(model)
        self._repository.append_audit_log(
            AuditLogModel(
                id=f"aud_{uuid.uuid4().hex[:16]}",
                organization_id=organization_id,
                actor_id=actor_id,
                action="n8n_escalate_workflow_imported",
                resource_type="n8n_workflow",
                resource_id=wf_id,
                platform="n8n",
                request_id=request_id_ctx.get(),
                details={"name": parsed.name, "sha256": parsed.workflow_sha256, "nodes": parsed.node_count},
            )
        )
        return model, parsed

    def import_and_execute_n8n_workflow(
        self,
        organization_id: str,
        actor_id: str,
        raw_json: dict[str, Any] | list[Any],
        run_pinned: bool = True,
        target_return_id: str | None = None,
        n8n_execution_id: str | None = None,
    ) -> N8nWorkflowExecutionResponse:
        model, parsed = self._store_parsed_workflow(organization_id, actor_id, raw_json)
        public_wf = _to_public_workflow(model, parsed)
        results: list[EscalationAutomationPublic] = []

        if target_return_id:
            res = self.automate_escalation(
                organization_id=organization_id,
                actor_id=actor_id,
                request=EscalationAutomateRequest(
                    return_id=target_return_id,
                    workflow_id=model.id,
                    n8n_execution_id=n8n_execution_id,
                    trigger_reason=f"n8n_workflow:{parsed.name}",
                ),
            )
            results.append(res)
        elif run_pinned and parsed.pinned_items:
            seen_ids: set[str] = set()
            for item in parsed.pinned_items:
                rid = item.get("return_id") or item.get("returnId")
                if not rid and isinstance(item.get("return_request"), dict):
                    rid = item["return_request"].get("return_id")
                rid_str = str(rid) if rid else None
                if rid_str and rid_str in seen_ids:
                    continue
                if rid_str:
                    seen_ids.add(rid_str)
                try:
                    res = self.automate_escalation(
                        organization_id=organization_id,
                        actor_id=actor_id,
                        request=EscalationAutomateRequest(
                            return_id=rid_str,
                            workflow_id=model.id,
                            n8n_item_data=item,
                            n8n_execution_id=n8n_execution_id,
                            trigger_reason=f"n8n_pinned_workflow:{parsed.name}",
                        ),
                    )
                    results.append(res)
                except ResourceNotFoundError:
                    continue

        note = (
            f"Imported n8n workflow '{parsed.name}' ({model.id}) and evaluated {len(results)} return(s)."
            if results
            else (
                f"Imported n8n workflow '{parsed.name}' ({model.id}). Call POST /api/v1/escalations/automate "
                f"with workflow_id='{model.id}' and a return_id/payload to run Stage-2 reject/accept checks."
            )
        )
        return N8nWorkflowExecutionResponse(
            workflow=public_wf,
            executed_count=len(results),
            results=results,
            notes=note,
            request_id=request_id_ctx.get(),
        )

    def _resolve_r2_payload_by_return_id(
        self, return_id: str, organization_id: str
    ) -> ReturnAnalysisPayload | None:
        if self._r2_workspace is None:
            return None
        try:
            detail = self._r2_workspace.get_case_detail(
                return_id=return_id, organization_id=organization_id
            )
            raw_payload = detail.get("payload")
            if isinstance(raw_payload, dict):
                return ReturnAnalysisPayload(**raw_payload)
        except ResourceNotFoundError:
            return None
        return None

    def automate_escalation(
        self,
        organization_id: str,
        actor_id: str,
        request: EscalationAutomateRequest,
    ) -> EscalationAutomationPublic:
        parsed_wf: ParsedN8nWorkflow | None = None
        workflow_id = request.workflow_id

        if request.n8n_workflow is not None:
            wf_model, parsed_wf = self._store_parsed_workflow(
                organization_id, actor_id, request.n8n_workflow
            )
            workflow_id = wf_model.id
        elif workflow_id is not None:
            existing_wf = self._repository.get_n8n_workflow(workflow_id, organization_id)
            if existing_wf is None:
                raise ResourceNotFoundError(
                    f"n8n workflow '{workflow_id}' was not found for organization '{organization_id}'."
                )
            parsed_wf = parse_n8n_workflow_export(existing_wf.workflow_json)

        n8n_items = extract_items_from_n8n_data(request.n8n_item_data)
        if not n8n_items and parsed_wf is not None and parsed_wf.pinned_items:
            n8n_items = parsed_wf.pinned_items
        n8n_item = n8n_items[0] if n8n_items else {}

        resolved_return_id = request.return_id
        payload: ReturnAnalysisPayload | None = request.payload

        if payload is None and n8n_item:
            # Check if n8n item itself contains a full 5-entity ReturnAnalysisPayload
            if all(
                k in n8n_item
                for k in ("return_request", "customer", "order", "order_item", "product")
            ):
                payload = ReturnAnalysisPayload(**{
                    k: n8n_item[k]
                    for k in ("return_request", "customer", "order", "order_item", "product")
                })
                if not resolved_return_id:
                    resolved_return_id = payload.return_request.return_id
            elif not resolved_return_id:
                item_rid = n8n_item.get("return_id") or n8n_item.get("returnId")
                if item_rid:
                    resolved_return_id = str(item_rid)

        if not resolved_return_id and payload is not None:
            resolved_return_id = payload.return_request.return_id

        requested_pred_id = request.prediction_id or (
            str(n8n_item["prediction_id"]) if n8n_item.get("prediction_id") else None
        )
        resolved_pred_id = requested_pred_id
        resolved_inv_id = request.investigation_id or (
            str(n8n_item["investigation_id"]) if n8n_item.get("investigation_id") else None
        )

        # Resolve linked investigation with strict org & return ownership checks
        linked_inv, resolved_return_id, stage1_report = self._resolve_linked_investigation(
            organization_id=organization_id,
            return_id=resolved_return_id,
            requested_investigation_id=resolved_inv_id,
        )
        if linked_inv is not None:
            resolved_inv_id = linked_inv.id
            requested_pred_id = requested_pred_id or linked_inv.prediction_id
            resolved_pred_id = resolved_pred_id or linked_inv.prediction_id

        # Look up stored prediction record
        pred_record: dict[str, Any] | None = None
        if resolved_pred_id:
            pred_record = self._repository.get_prediction_record_for_org(
                resolved_pred_id, organization_id
            )
        if pred_record is None and resolved_return_id:
            pred_record = self._repository.find_latest_prediction_by_return(
                resolved_return_id, organization_id
            )

        prediction: PredictionAnalyzeResponse | None = None
        if pred_record is not None:
            if pred_record.get("response_payload"):
                prediction = PredictionAnalyzeResponse(**pred_record["response_payload"])
                resolved_pred_id = prediction.prediction_id
            if payload is None and pred_record.get("request_payload"):
                payload = ReturnAnalysisPayload(**pred_record["request_payload"])
            if not resolved_return_id:
                resolved_return_id = str(pred_record.get("return_id") or "")

        if payload is None and resolved_return_id:
            payload = self._resolve_r2_payload_by_return_id(resolved_return_id, organization_id)

        event_fingerprint: str | None = None
        if resolved_return_id:
            event_fingerprint = self._compute_event_fingerprint(
                organization_id=organization_id,
                return_id=resolved_return_id,
                investigation_id=resolved_inv_id,
                workflow_id=workflow_id,
                trigger_reason=request.trigger_reason,
                prediction_id=requested_pred_id,
                n8n_item=n8n_item,
                payload=request.payload,
            )
            duplicate_rec = self._find_duplicate_escalation(
                organization_id=organization_id,
                return_id=resolved_return_id,
                investigation_id=resolved_inv_id,
                workflow_id=workflow_id,
                n8n_execution_id=request.n8n_execution_id,
                event_fingerprint=event_fingerprint,
            )
            if duplicate_rec is not None:
                if linked_inv is not None:
                    if stage1_report is None:
                        reps = self._repository.list_reports_for_return(
                            resolved_return_id, organization_id
                        )
                        stage1_report = reps[0] if reps else None
                    self._sync_investigation_after_stage2(
                        organization_id=organization_id,
                        linked_inv=linked_inv,
                        rec=duplicate_rec,
                        stage1_report=stage1_report,
                        now=datetime.now(timezone.utc),
                    )
                return _to_public_escalation(duplicate_rec)

        if prediction is None and payload is not None:
            prediction = self._prediction_service.analyze(
                PredictionAnalyzeRequest(
                    return_request=payload.return_request,
                    customer=payload.customer,
                    order=payload.order,
                    order_item=payload.order_item,
                    product=payload.product,
                    metadata=RequestMetadata(
                        source_system="n8n_escalate_automation",
                        persist_result=True,
                    ),
                ),
                organization_id=organization_id,
            )
            resolved_pred_id = prediction.prediction_id
            resolved_return_id = resolved_return_id or payload.return_request.return_id

        if not resolved_return_id or (prediction is None and payload is None and not n8n_item):
            raise ResourceNotFoundError(
                f"Cannot run Stage-2 escalate automation: return '{resolved_return_id or 'unknown'}' was not found "
                "and no valid ReturnAnalysisPayload or n8n item context was provided."
            )

        if stage1_report is None:
            reps = self._repository.list_reports_for_return(resolved_return_id, organization_id)
            stage1_report = reps[0] if reps else None

        if event_fingerprint is None:
            event_fingerprint = self._compute_event_fingerprint(
                organization_id=organization_id,
                return_id=resolved_return_id,
                investigation_id=resolved_inv_id,
                workflow_id=workflow_id,
                trigger_reason=request.trigger_reason,
                prediction_id=requested_pred_id,
                n8n_item=n8n_item,
                payload=request.payload,
            )

        output = self._agent.evaluate(
            organization_id=organization_id,
            return_id=resolved_return_id,
            trigger_reason=request.trigger_reason,
            prediction=prediction,
            payload=payload,
            stage1_report=stage1_report,
            n8n_workflow=parsed_wf,
            n8n_extra_context=n8n_item,
        )

        now = datetime.now(timezone.utc)
        esc_id = f"esc2_{uuid.uuid4().hex[:16]}"
        stage1_dec = (
            prediction.recommended_action.value
            if prediction and prediction.recommended_action
            else (str(n8n_item.get("stage1_decision")) if n8n_item.get("stage1_decision") else None)
        )
        stage1_prob = (
            float(prediction.class_probabilities.abusive)
            if prediction and prediction.class_probabilities
            else None
        )

        planned_sync: dict[str, Any] | None = None
        if linked_inv is not None:
            planned_sync = self._describe_investigation_sync(
                organization_id=organization_id,
                inv=linked_inv,
                stage1_report=stage1_report,
            )

        rec_raw_findings = {
            **(output.raw_findings or {}),
            "event_fingerprint": event_fingerprint,
        }
        if planned_sync is not None:
            rec_raw_findings["investigation_sync"] = planned_sync

        rec = Stage2EscalationRecordModel(
            id=esc_id,
            organization_id=organization_id,
            return_id=resolved_return_id,
            prediction_id=resolved_pred_id,
            investigation_id=resolved_inv_id,
            workflow_id=workflow_id,
            n8n_execution_id=request.n8n_execution_id,
            stage1_decision=stage1_dec,
            stage1_abuse_probability=stage1_prob,
            verdict=output.verdict,
            verdict_confidence=output.verdict_confidence,
            is_maybe_true=output.is_maybe_true,
            is_confirmed_abusive=output.is_confirmed_abusive,
            why_escalated=output.why_escalated,
            thorough_checks=[c.model_dump(mode="json") for c in output.thorough_checks],
            supporting_abuse_points=output.supporting_abuse_points,
            accept_plausibility_points=output.accept_plausibility_points,
            reasoning_summary=output.reasoning_summary,
            counterfactual_flipped=output.counterfactual_flipped,
            agent_execution_mode=output.agent_execution_mode,
            llm_provider=output.llm_provider,
            llm_model=output.llm_model,
            raw_findings=rec_raw_findings,
            created_at=now,
        )
        self._repository.save_escalation_automation(rec)

        sync_outcome: dict[str, Any] | None = None
        if linked_inv is not None:
            sync_outcome = self._sync_investigation_after_stage2(
                organization_id=organization_id,
                linked_inv=linked_inv,
                rec=rec,
                stage1_report=stage1_report,
                now=now,
            )

        self._repository.append_decision_history(
            DecisionAuditHistoryModel(
                id=f"dhist_{uuid.uuid4().hex[:16]}",
                organization_id=organization_id,
                return_id=resolved_return_id,
                prediction_id=resolved_pred_id,
                investigation_id=resolved_inv_id,
                event_type="stage2_escalation_automation",
                actor_id=actor_id,
                previous_action=stage1_dec or "escalate",
                new_action=output.verdict.value,
                rationale=output.reasoning_summary,
                details={
                    "escalation_id": esc_id,
                    "workflow_id": workflow_id,
                    "n8n_execution_id": request.n8n_execution_id,
                    "is_maybe_true": output.is_maybe_true,
                    "is_confirmed_abusive": output.is_confirmed_abusive,
                    "investigation_sync": sync_outcome,
                },
                created_at=now,
            )
        )
        return _to_public_escalation(rec)

    def _resolve_linked_investigation(
        self,
        *,
        organization_id: str,
        return_id: str | None,
        requested_investigation_id: str | None,
    ) -> tuple[InvestigationModel | None, str | None, InvestigationReportModel | None]:
        """Resolve associated investigation while enforcing org and return ownership."""
        if requested_investigation_id:
            inv = self._repository.get_investigation(requested_investigation_id, organization_id)
            if inv is None or inv.organization_id != organization_id:
                raise ResourceNotFoundError(
                    f"Investigation '{requested_investigation_id}' not found for organization '{organization_id}'."
                )
            if return_id and inv.return_id != return_id:
                raise DataValidationError(
                    f"Investigation '{requested_investigation_id}' belongs to return '{inv.return_id}', "
                    f"not '{return_id}'."
                )
            reps = self._repository.list_reports_for_investigation(inv.id, organization_id)
            return inv, inv.return_id, (reps[0] if reps else None)

        if return_id:
            matching = [
                inv
                for inv in self._repository.list_investigations(organization_id, return_id=return_id)
                if inv.organization_id == organization_id and inv.return_id == return_id
            ]
            if matching:
                non_terminal = [
                    inv for inv in matching if inv.status not in TERMINAL_INVESTIGATION_STATUSES
                ]
                escalated = [
                    inv for inv in non_terminal if inv.status == InvestigationStatus.ESCALATED
                ]
                linked = (
                    escalated[0]
                    if escalated
                    else (non_terminal[0] if non_terminal else matching[0])
                )
                reps = self._repository.list_reports_for_investigation(linked.id, organization_id)
                return linked, return_id, (reps[0] if reps else None)

        return None, return_id, None

    def _compute_event_fingerprint(
        self,
        *,
        organization_id: str,
        return_id: str,
        investigation_id: str | None,
        workflow_id: str | None,
        trigger_reason: str,
        prediction_id: str | None,
        n8n_item: dict[str, Any],
        payload: ReturnAnalysisPayload | None,
    ) -> str:
        evidence = self._repository.list_evidence_for_return(return_id, organization_id)
        evidence_reqs = self._repository.list_evidence_requests_for_return(
            return_id, organization_id
        )
        canonical = {
            "organization_id": organization_id,
            "return_id": return_id,
            "investigation_id": investigation_id,
            "workflow_id": workflow_id,
            "trigger_reason": trigger_reason,
            "prediction_id": prediction_id,
            "n8n_item": n8n_item or None,
            "payload": payload.model_dump(mode="json") if payload is not None else None,
            "evidence": [
                (
                    e.id,
                    e.inspection_outcome.value,
                    e.inspected_at.isoformat() if e.inspected_at else None,
                )
                for e in evidence
            ],
            "evidence_requests": [
                (q.id, q.status.value, q.updated_at.isoformat())
                for q in evidence_reqs
            ],
        }
        return hashlib.sha256(
            json.dumps(canonical, sort_keys=True, default=str).encode("utf-8")
        ).hexdigest()

    def _find_duplicate_escalation(
        self,
        *,
        organization_id: str,
        return_id: str,
        investigation_id: str | None,
        workflow_id: str | None,
        n8n_execution_id: str | None,
        event_fingerprint: str,
    ) -> Stage2EscalationRecordModel | None:
        existing = self._repository.list_escalation_automations(
            organization_id, return_id=return_id
        )
        if n8n_execution_id:
            for rec in existing:
                if (
                    rec.organization_id == organization_id
                    and rec.return_id == return_id
                    and rec.n8n_execution_id == n8n_execution_id
                    and (investigation_id is None or rec.investigation_id in (investigation_id, None))
                    and (workflow_id is None or rec.workflow_id in (workflow_id, None))
                ):
                    return rec
            return None

        if investigation_id is not None:
            for rec in existing:
                if (
                    rec.organization_id == organization_id
                    and rec.return_id == return_id
                    and rec.n8n_execution_id is None
                    and rec.investigation_id == investigation_id
                    and rec.raw_findings.get("event_fingerprint") == event_fingerprint
                ):
                    return rec
        return None

    def _describe_investigation_sync(
        self,
        *,
        organization_id: str,
        inv: InvestigationModel,
        stage1_report: InvestigationReportModel | None,
    ) -> dict[str, Any]:
        """Determine non-destructive Stage-2 lifecycle synchronization metadata."""
        if inv.status in TERMINAL_INVESTIGATION_STATUSES:
            return {
                "synchronized": False,
                "reason": "preserved_terminal_state",
                "status_before": inv.status.value,
                "status_after": inv.status.value,
                "missing_condition": None,
            }

        evidence_reqs = self._repository.list_evidence_requests_for_return(
            inv.return_id, organization_id
        )
        missing_evidence_count = sum(
            1
            for q in evidence_reqs
            if q.status in (EvidenceRequestStatus.PENDING, EvidenceRequestStatus.SUBMITTED)
        )
        has_report_gaps = bool(stage1_report and stage1_report.evidence_gaps)

        if inv.status == InvestigationStatus.AWAITING_EVIDENCE:
            missing_condition = (
                f"{missing_evidence_count} pending/submitted evidence request(s) or report evidence gaps remain; "
                "explicit completion/review resolution required."
                if (missing_evidence_count > 0 or has_report_gaps)
                else "Awaiting explicit completion/human-review resolution after evidence collection."
            )
            reason = "preserved_awaiting_evidence"
        elif inv.status == InvestigationStatus.AWAITING_HUMAN_REVIEW:
            missing_condition = "Explicit human-review resolution required via investigation review."
            reason = "preserved_awaiting_human_review"
        elif inv.status == InvestigationStatus.ESCALATED:
            missing_condition = (
                "Stage-2 escalation audit recorded; escalation/human-review resolution still required "
                "before transitioning to completed or closed."
            )
            reason = "preserved_escalated_state"
        else:
            missing_condition = (
                f"Preserved non-terminal status '{inv.status.value}'; explicit review/completion "
                "operation required to finalize."
            )
            reason = "preserved_non_terminal_state"

        return {
            "synchronized": True,
            "reason": reason,
            "status_before": inv.status.value,
            "status_after": inv.status.value,
            "missing_condition": missing_condition,
        }

    def _sync_investigation_after_stage2(
        self,
        *,
        organization_id: str,
        linked_inv: InvestigationModel,
        rec: Stage2EscalationRecordModel,
        stage1_report: InvestigationReportModel | None,
        now: datetime,
    ) -> dict[str, Any]:
        """Record Stage-2 result onto linked investigation without corrupting terminal/pending states."""
        current_inv = (
            self._repository.get_investigation(linked_inv.id, organization_id) or linked_inv
        )
        if current_inv.organization_id != organization_id or current_inv.return_id != rec.return_id:
            raise DataValidationError(
                f"Investigation '{current_inv.id}' ownership mismatch for return '{rec.return_id}'."
            )

        sync_meta = self._describe_investigation_sync(
            organization_id=organization_id,
            inv=current_inv,
            stage1_report=stage1_report,
        )
        if current_inv.status in TERMINAL_INVESTIGATION_STATUSES:
            return {
                **sync_meta,
                "investigation_id": current_inv.id,
                "escalation_id": rec.id,
                "completed_at": (
                    current_inv.completed_at.isoformat() if current_inv.completed_at else None
                ),
            }

        already_recorded = any(
            isinstance(entry.get("arguments"), dict)
            and entry["arguments"].get("escalation_id") == rec.id
            for entry in current_inv.tool_trace
        )
        new_trace = list(current_inv.tool_trace)
        if not already_recorded:
            next_step = max((int(entry.get("step", 0)) for entry in new_trace), default=0) + 1
            new_trace.append(
                {
                    "step": next_step,
                    "tool_name": "stage2_escalation_automation",
                    "arguments": {
                        "escalation_id": rec.id,
                        "workflow_id": rec.workflow_id,
                        "n8n_execution_id": rec.n8n_execution_id,
                        "verdict": rec.verdict.value,
                        "verdict_confidence": rec.verdict_confidence,
                        "is_maybe_true": rec.is_maybe_true,
                        "is_confirmed_abusive": rec.is_confirmed_abusive,
                        "agent_execution_mode": rec.agent_execution_mode.value,
                        "status_preserved": current_inv.status.value,
                        "sync_reason": sync_meta["reason"],
                        "missing_condition": sync_meta["missing_condition"],
                    },
                    "summary": (
                        f"Stage-2 Escalate Automation verdict='{rec.verdict.value}' "
                        f"(confidence={rec.verdict_confidence:.2f}, maybe_true={rec.is_maybe_true}); "
                        f"status preserved as '{current_inv.status.value}'. "
                        f"{sync_meta['missing_condition']}"
                    ),
                }
            )

        enforce_human_review = (
            True
            if current_inv.status
            in (InvestigationStatus.AWAITING_HUMAN_REVIEW, InvestigationStatus.ESCALATED)
            else current_inv.human_review_required
        )
        if (
            not already_recorded
            or current_inv.completed_at is not None
            or current_inv.human_review_required != enforce_human_review
        ):
            updated_inv = current_inv.model_copy(
                update={
                    "tool_trace": new_trace,
                    "human_review_required": enforce_human_review,
                    "updated_at": now,
                    "completed_at": None,
                }
            )
            self._repository.save_investigation(updated_inv)

        return {
            **sync_meta,
            "investigation_id": current_inv.id,
            "escalation_id": rec.id,
            "human_review_required": enforce_human_review,
            "completed_at": None,
        }

    def list_workflows(self, organization_id: str) -> N8nWorkflowListResponse:
        items = self._repository.list_n8n_workflows(organization_id)
        return N8nWorkflowListResponse(
            organization_id=organization_id,
            workflows=[_to_public_workflow(wf) for wf in items],
            total=len(items),
            request_id=request_id_ctx.get(),
        )

    def get_workflow(self, workflow_id: str, organization_id: str) -> N8nWorkflowDetailPublic:
        wf = self._repository.get_n8n_workflow(workflow_id, organization_id)
        if wf is None:
            raise ResourceNotFoundError(
                f"n8n workflow '{workflow_id}' not found for organization '{organization_id}'."
            )
        pub = _to_public_workflow(wf)
        return N8nWorkflowDetailPublic(**pub.model_dump(), workflow_json=wf.workflow_json)

    def list_escalations(
        self, organization_id: str, return_id: str | None = None
    ) -> EscalationAutomationListResponse:
        items = self._repository.list_escalation_automations(organization_id, return_id=return_id)
        return EscalationAutomationListResponse(
            organization_id=organization_id,
            results=[_to_public_escalation(r) for r in items],
            total=len(items),
            request_id=request_id_ctx.get(),
        )

    def get_escalation(self, escalation_id: str, organization_id: str) -> EscalationAutomationPublic:
        rec = self._repository.get_escalation_automation(escalation_id, organization_id)
        if rec is None:
            raise ResourceNotFoundError(
                f"Escalation automation '{escalation_id}' not found for organization '{organization_id}'."
            )
        return _to_public_escalation(rec)

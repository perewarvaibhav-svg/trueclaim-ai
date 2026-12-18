"""Tests for Stage-2 investigation lifecycle synchronization, Supabase history retrieval, and readiness checks."""

from datetime import datetime, timedelta, timezone
from pathlib import Path
import shutil
from typing import Any

from fastapi.testclient import TestClient
import pytest

from app.api.dependencies import ServiceContainer
from app.core.config import BASE_DIR, Settings
from app.core.constants import RuntimeMode
from app.core.exceptions import DataValidationError, PersistenceError, ResourceNotFoundError
from app.db.models import (
    AgentExecutionMode,
    DecisionAuditHistoryModel,
    EvidenceRecordModel,
    EvidenceRequestModel,
    EvidenceRequestStatus,
    EvidenceSource,
    EvidenceType,
    InvestigationModel,
    InvestigationReportModel,
    InvestigationStatus,
    Stage2EscalationRecordModel,
    Stage2EscalationVerdict,
)
from app.schemas.escalations import EscalationAutomateRequest
from app.schemas.expansion import InvestigationReviewUpdateRequest
from app.schemas.return_data import ReturnAnalysisPayload
from app.services.investigation_service import InvestigationService
from app.services.persistence import PredictionAndIntegrationRepository


def _build_supabase_repo(tmp_path: Path) -> PredictionAndIntegrationRepository:
    models_dir = tmp_path / "models"
    models_dir.mkdir(parents=True, exist_ok=True)
    cost_matrix_dest = tmp_path / "cost_matrix.json"
    shutil.copy(BASE_DIR / "configs" / "cost_matrix.json", cost_matrix_dest)
    settings = Settings(
        _env_file=None,
        runtime_mode=RuntimeMode.PRODUCTION,
        environment="test",
        models_dir=models_dir,
        cost_matrix_path=cost_matrix_dest,
        nlp_local_files_only=True,
        persistence_backend="supabase",
        supabase_url="https://example.supabase.co",
        supabase_service_role_key="service-role-secret",
    )
    return PredictionAndIntegrationRepository(settings)


def _make_investigation(
    inv_id: str,
    org_id: str,
    return_id: str,
    status: InvestigationStatus,
    *,
    created_at: datetime | None = None,
    human_review_required: bool | None = None,
    completed_at: datetime | None = None,
) -> InvestigationModel:
    ts = created_at or datetime(2026, 12, 10, 12, 0, 0, tzinfo=timezone.utc)
    is_terminal = status in (InvestigationStatus.COMPLETED, InvestigationStatus.CLOSED)
    return InvestigationModel(
        id=inv_id,
        organization_id=org_id,
        return_id=return_id,
        status=status,
        trigger_reason="test_trigger",
        agent_execution_mode=AgentExecutionMode.MOCK_DEVELOPMENT,
        human_review_required=(
            False if is_terminal else (True if human_review_required is None else human_review_required)
        ),
        created_at=ts,
        updated_at=ts,
        completed_at=(ts if (is_terminal and completed_at is None) else completed_at),
    )


def _get_container(client: TestClient) -> ServiceContainer:
    from app.api.dependencies import get_container

    return client.app.dependency_overrides[get_container]()


def test_readiness_single_completed_and_closed_investigations_eligible(
    mock_client: TestClient,
) -> None:
    container = _get_container(mock_client)
    inv_completed = _make_investigation("inv_s1", "org_ready", "ret_ready_1", InvestigationStatus.COMPLETED)
    inv_closed = _make_investigation("inv_s2", "org_ready", "ret_ready_2", InvestigationStatus.CLOSED)
    container.repository.save_investigation(inv_completed)
    container.repository.save_investigation(inv_closed)

    r1 = container.investigation_service.check_return_finalization_readiness("org_ready", "ret_ready_1")
    assert r1.ready_for_finalization is True
    assert r1.total_investigations == 1
    assert r1.status_counts == {"completed": 1}
    assert r1.unresolved_investigations == []
    assert r1.blocking_reason is None

    r2 = container.investigation_service.check_return_finalization_readiness("org_ready", "ret_ready_2")
    assert r2.ready_for_finalization is True
    assert r2.total_investigations == 1
    assert r2.status_counts == {"closed": 1}
    assert r2.blocking_reason is None


def test_readiness_multiple_completed_investigations_eligible(mock_client: TestClient) -> None:
    container = _get_container(mock_client)
    container.repository.save_investigation(
        _make_investigation("inv_m1", "org_multi", "ret_multi", InvestigationStatus.COMPLETED)
    )
    container.repository.save_investigation(
        _make_investigation("inv_m2", "org_multi", "ret_multi", InvestigationStatus.CLOSED)
    )

    readiness = container.investigation_service.check_return_finalization_readiness("org_multi", "ret_multi")
    assert readiness.ready_for_finalization is True
    assert readiness.total_investigations == 2
    assert readiness.status_counts == {"closed": 1, "completed": 1}
    assert readiness.unresolved_investigations == []
    assert readiness.unresolved_investigation_ids == []
    assert readiness.blocking_reason is None


def test_readiness_blocked_when_one_completed_and_one_awaiting_evidence(mock_client: TestClient) -> None:
    container = _get_container(mock_client)
    container.repository.save_investigation(
        _make_investigation("inv_done", "org_ev", "ret_ev", InvestigationStatus.COMPLETED)
    )
    container.repository.save_investigation(
        _make_investigation("inv_wait_ev", "org_ev", "ret_ev", InvestigationStatus.AWAITING_EVIDENCE)
    )

    readiness = container.investigation_service.check_return_finalization_readiness("org_ev", "ret_ev")
    assert readiness.ready_for_finalization is False
    assert readiness.total_investigations == 2
    assert readiness.status_counts == {"awaiting_evidence": 1, "completed": 1}
    assert readiness.unresolved_investigation_ids == ["inv_wait_ev"]
    assert readiness.unresolved_investigations[0].status == InvestigationStatus.AWAITING_EVIDENCE
    assert readiness.blocking_reason is not None
    assert "inv_wait_ev" in readiness.blocking_reason
    assert "awaiting_evidence" in readiness.blocking_reason


@pytest.mark.parametrize(
    "blocking_status",
    [
        InvestigationStatus.AWAITING_HUMAN_REVIEW,
        InvestigationStatus.ESCALATED,
        InvestigationStatus.OPEN,
        InvestigationStatus.RUNNING,
    ],
)
def test_readiness_blocked_for_non_terminal_statuses(
    mock_client: TestClient, blocking_status: InvestigationStatus
) -> None:
    container = _get_container(mock_client)
    inv = _make_investigation(f"inv_{blocking_status.value}", "org_blk", "ret_blk", blocking_status)
    container.repository.save_investigation(inv)

    readiness = container.investigation_service.check_return_finalization_readiness("org_blk", "ret_blk")
    assert readiness.ready_for_finalization is False
    assert readiness.total_investigations == 1
    assert readiness.status_counts == {blocking_status.value: 1}
    assert readiness.unresolved_investigation_ids == [inv.id]
    assert readiness.unresolved_investigations[0].status == blocking_status
    assert blocking_status.value in (readiness.blocking_reason or "")


def test_readiness_empty_investigations_is_not_ready(mock_client: TestClient) -> None:
    container = _get_container(mock_client)
    readiness = container.investigation_service.check_return_finalization_readiness(
        "org_empty", "ret_missing"
    )
    assert readiness.ready_for_finalization is False
    assert readiness.total_investigations == 0
    assert readiness.status_counts == {}
    assert readiness.unresolved_investigations == []
    assert "no investigations" in (readiness.blocking_reason or "").lower()


def test_readiness_and_stage2_enforce_organization_isolation(
    mock_client: TestClient, sample_payload: dict[str, Any]
) -> None:
    container = _get_container(mock_client)
    container.repository.save_investigation(
        _make_investigation("inv_org_a", "org_a", "ret_shared", InvestigationStatus.COMPLETED)
    )
    container.repository.save_investigation(
        _make_investigation("inv_org_b", "org_b", "ret_shared", InvestigationStatus.ESCALATED)
    )
    # Also simulate an unrelated return under org_a to ensure return_id matching
    container.repository.save_investigation(
        _make_investigation("inv_org_a_other", "org_a", "ret_other", InvestigationStatus.RUNNING)
    )

    readiness_a = container.investigation_service.check_return_finalization_readiness("org_a", "ret_shared")
    assert readiness_a.ready_for_finalization is True
    assert readiness_a.total_investigations == 1
    assert readiness_a.status_counts == {"completed": 1}

    readiness_c = container.investigation_service.check_return_finalization_readiness("org_c", "ret_shared")
    assert readiness_c.ready_for_finalization is False
    assert readiness_c.total_investigations == 0

    # Cross-org investigation_id passed to Stage-2 must fail with 404
    with pytest.raises(ResourceNotFoundError):
        container.escalation_service.automate_escalation(
            organization_id="org_a",
            actor_id="actor_a",
            request=EscalationAutomateRequest(
                return_id="ret_shared",
                investigation_id="inv_org_b",
                payload=ReturnAnalysisPayload(**sample_payload),
            ),
        )

    # Wrong return_id for owned investigation_id must fail validation
    with pytest.raises(DataValidationError):
        container.escalation_service.automate_escalation(
            organization_id="org_a",
            actor_id="actor_a",
            request=EscalationAutomateRequest(
                return_id="ret_other",
                investigation_id="inv_org_a",
                payload=ReturnAnalysisPayload(**sample_payload),
            ),
        )


def test_stage2_synchronization_preserves_statuses_and_blocks_duplicate_retries(
    mock_client: TestClient, sample_payload: dict[str, Any]
) -> None:
    container = _get_container(mock_client)
    payload_obj = ReturnAnalysisPayload(**sample_payload)
    ret_id = payload_obj.return_request.return_id
    org_id = "org_sync"

    # 1. Escalated investigation: Stage-2 records result in tool_trace and preserves 'escalated'
    inv_esc = _make_investigation("inv_esc_01", org_id, ret_id, InvestigationStatus.ESCALATED)
    container.repository.save_investigation(inv_esc)

    first = container.escalation_service.automate_escalation(
        organization_id=org_id,
        actor_id="n8n_bot",
        request=EscalationAutomateRequest(
            return_id=ret_id,
            investigation_id="inv_esc_01",
            payload=payload_obj,
            n8n_execution_id="exec_dup_1",
        ),
    )
    after_first = container.repository.get_investigation("inv_esc_01", org_id)
    assert after_first is not None
    assert after_first.status == InvestigationStatus.ESCALATED
    assert after_first.completed_at is None
    assert after_first.human_review_required is True
    assert len(after_first.tool_trace) == 1
    assert after_first.tool_trace[0]["tool_name"] == "stage2_escalation_automation"
    assert after_first.tool_trace[0]["arguments"]["escalation_id"] == first.id

    # Duplicate retry with same n8n_execution_id -> no duplicate record or status mutation
    second = container.escalation_service.automate_escalation(
        organization_id=org_id,
        actor_id="n8n_bot",
        request=EscalationAutomateRequest(
            return_id=ret_id,
            investigation_id="inv_esc_01",
            payload=payload_obj,
            n8n_execution_id="exec_dup_1",
        ),
    )
    assert second.id == first.id
    all_esc = container.repository.list_escalation_automations(org_id, return_id=ret_id)
    assert len(all_esc) == 1
    after_second = container.repository.get_investigation("inv_esc_01", org_id)
    assert after_second is not None
    assert after_second.status == InvestigationStatus.ESCALATED
    assert len(after_second.tool_trace) == 1

    # Retrying without n8n_execution_id (identical event fingerprint) also deduplicates
    third = container.escalation_service.automate_escalation(
        organization_id=org_id,
        actor_id="n8n_bot",
        request=EscalationAutomateRequest(
            return_id=ret_id,
            investigation_id="inv_esc_01",
            payload=payload_obj,
            trigger_reason="no_exec_id_retry",
        ),
    )
    fourth = container.escalation_service.automate_escalation(
        organization_id=org_id,
        actor_id="n8n_bot",
        request=EscalationAutomateRequest(
            return_id=ret_id,
            investigation_id="inv_esc_01",
            payload=payload_obj,
            trigger_reason="no_exec_id_retry",
        ),
    )
    assert fourth.id == third.id
    assert len(container.repository.list_escalation_automations(org_id, return_id=ret_id)) == 2

    # Readiness still blocked while escalated
    readiness = container.investigation_service.check_return_finalization_readiness(org_id, ret_id)
    assert readiness.ready_for_finalization is False

    # 2. Awaiting-evidence investigation with pending request -> preserved
    inv_ev = _make_investigation("inv_ev_01", org_id, "ret_ev_sync", InvestigationStatus.AWAITING_EVIDENCE)
    container.repository.save_investigation(inv_ev)
    container.repository.save_evidence_request(
        EvidenceRequestModel(
            id="evreq_01",
            organization_id=org_id,
            return_id="ret_ev_sync",
            investigation_id="inv_ev_01",
            evidence_type=EvidenceType.PRODUCT_PHOTO,
            rationale="Missing photo",
            instructions="Upload product photo",
            status=EvidenceRequestStatus.PENDING,
        )
    )
    ev_payload = payload_obj.model_copy(
        update={"return_request": payload_obj.return_request.model_copy(update={"return_id": "ret_ev_sync"})}
    )
    container.escalation_service.automate_escalation(
        organization_id=org_id,
        actor_id="n8n_bot",
        request=EscalationAutomateRequest(
            return_id="ret_ev_sync",
            investigation_id="inv_ev_01",
            payload=ev_payload,
            n8n_execution_id="exec_ev_1",
        ),
    )
    updated_ev_inv = container.repository.get_investigation("inv_ev_01", org_id)
    assert updated_ev_inv is not None
    assert updated_ev_inv.status == InvestigationStatus.AWAITING_EVIDENCE
    assert updated_ev_inv.completed_at is None

    # 3. Terminal investigation must NEVER be overwritten by older/duplicate Stage-2 run
    term_time = datetime(2026, 12, 12, 10, 0, 0, tzinfo=timezone.utc)
    inv_term = _make_investigation(
        "inv_term_01",
        org_id,
        "ret_term_sync",
        InvestigationStatus.COMPLETED,
        created_at=term_time,
        completed_at=term_time,
    )
    container.repository.save_investigation(inv_term)
    term_payload = payload_obj.model_copy(
        update={"return_request": payload_obj.return_request.model_copy(update={"return_id": "ret_term_sync"})}
    )
    container.escalation_service.automate_escalation(
        organization_id=org_id,
        actor_id="n8n_bot",
        request=EscalationAutomateRequest(
            return_id="ret_term_sync",
            investigation_id="inv_term_01",
            payload=term_payload,
            n8n_execution_id="exec_late_old",
        ),
    )
    inv_term_after = container.repository.get_investigation("inv_term_01", org_id)
    assert inv_term_after is not None
    assert inv_term_after.status == InvestigationStatus.COMPLETED
    assert inv_term_after.completed_at == term_time
    assert inv_term_after.updated_at == term_time
    assert inv_term_after.human_review_required is False
    assert inv_term_after.tool_trace == []


def test_supabase_history_retrieval_uses_full_db_and_surfaces_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _build_supabase_repo(tmp_path)
    org_id = "org_supa"
    ret_id = "ret_supa_01"
    t1 = datetime(2026, 12, 1, 10, 0, 0, tzinfo=timezone.utc)
    t2 = t1 + timedelta(hours=2)

    # Seed incomplete & stale cache (simulating single local write while another worker wrote full history)
    cached_inv = _make_investigation(
        "inv_1", org_id, ret_id, InvestigationStatus.ESCALATED, created_at=t1
    )
    repo._investigations[cached_inv.id] = cached_inv

    db_inv_1_updated = _make_investigation(
        "inv_1", org_id, ret_id, InvestigationStatus.COMPLETED, created_at=t1, completed_at=t2
    )
    db_inv_2_uncached = _make_investigation(
        "inv_2", org_id, ret_id, InvestigationStatus.AWAITING_EVIDENCE, created_at=t2
    )

    cached_esc = Stage2EscalationRecordModel(
        id="esc_1",
        organization_id=org_id,
        return_id=ret_id,
        investigation_id="inv_1",
        verdict=Stage2EscalationVerdict.ACCEPT,
        verdict_confidence=0.72,
        reasoning_summary="Cached item",
        agent_execution_mode=AgentExecutionMode.MOCK_DEVELOPMENT,
        created_at=t1,
    )
    db_esc_2 = Stage2EscalationRecordModel(
        id="esc_2",
        organization_id=org_id,
        return_id=ret_id,
        investigation_id="inv_2",
        verdict=Stage2EscalationVerdict.REJECT,
        verdict_confidence=0.91,
        reasoning_summary="DB item",
        agent_execution_mode=AgentExecutionMode.MOCK_DEVELOPMENT,
        created_at=t2,
    )
    repo._escalation_automations[cached_esc.id] = cached_esc

    cached_rep = InvestigationReportModel(
        id="rep_1",
        investigation_id="inv_1",
        organization_id=org_id,
        return_id=ret_id,
        agent_execution_mode=AgentExecutionMode.MOCK_DEVELOPMENT,
        executive_summary="Rep 1",
        risk_assessment="Low",
        created_at=t1,
    )
    db_rep_2 = InvestigationReportModel(
        id="rep_2",
        investigation_id="inv_1",
        organization_id=org_id,
        return_id=ret_id,
        agent_execution_mode=AgentExecutionMode.MOCK_DEVELOPMENT,
        executive_summary="Rep 2",
        risk_assessment="High",
        created_at=t2,
    )
    repo._investigation_reports[cached_rep.id] = cached_rep

    cached_ev = EvidenceRecordModel(
        id="ev_1",
        organization_id=org_id,
        return_id=ret_id,
        evidence_type=EvidenceType.PRODUCT_PHOTO,
        source=EvidenceSource.CUSTOMER,
        title="Photo 1",
        captured_at=t1,
        created_at=t1,
    )
    db_ev_2 = EvidenceRecordModel(
        id="ev_2",
        organization_id=org_id,
        return_id=ret_id,
        evidence_type=EvidenceType.WAREHOUSE_INSPECTION,
        source=EvidenceSource.WAREHOUSE_INSPECTOR,
        title="Inspection 2",
        captured_at=t2,
        created_at=t2,
    )
    repo._evidence_records[cached_ev.id] = cached_ev

    cached_hist = DecisionAuditHistoryModel(
        id="dh_1",
        organization_id=org_id,
        return_id=ret_id,
        event_type="ai_prediction",
        actor_id="system",
        rationale="Initial",
        created_at=t1,
    )
    db_hist_2 = DecisionAuditHistoryModel(
        id="dh_2",
        organization_id=org_id,
        return_id=ret_id,
        event_type="human_review",
        actor_id="rev_1",
        rationale="Reviewed",
        created_at=t2,
    )
    repo._decision_history.append(cached_hist)

    def _fake_supabase_query(table: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        # Include a duplicate row + cross-org row to verify deduplication & org filtering
        cross_org = _make_investigation("inv_other", "org_other", ret_id, InvestigationStatus.COMPLETED).model_dump(mode="json")
        if table == "investigations":
            return [
                db_inv_1_updated.model_dump(mode="json"),
                db_inv_1_updated.model_dump(mode="json"),
                db_inv_2_uncached.model_dump(mode="json"),
                cross_org,
            ]
        if table == "escalation_automations":
            return [
                cached_esc.model_dump(mode="json"),
                db_esc_2.model_dump(mode="json"),
            ]
        if table == "investigation_reports":
            return [
                cached_rep.model_dump(mode="json"),
                db_rep_2.model_dump(mode="json"),
            ]
        if table == "evidence_records":
            return [
                cached_ev.model_dump(mode="json"),
                db_ev_2.model_dump(mode="json"),
            ]
        if table == "decision_audit_history":
            return [
                cached_hist.model_dump(mode="json"),
                db_hist_2.model_dump(mode="json"),
            ]
        return []

    monkeypatch.setattr(repo, "_supabase_query", _fake_supabase_query)

    invs = repo.list_investigations(org_id, return_id=ret_id)
    assert [i.id for i in invs] == ["inv_2", "inv_1"]
    assert invs[1].status == InvestigationStatus.COMPLETED  # DB overwrote stale cache
    assert all(i.organization_id == org_id for i in invs)

    escs = repo.list_escalation_automations(org_id, return_id=ret_id)
    assert [e.id for e in escs] == ["esc_2", "esc_1"]

    reps_ret = repo.list_reports_for_return(ret_id, org_id)
    assert [r.id for r in reps_ret] == ["rep_2", "rep_1"]

    reps_inv = repo.list_reports_for_investigation("inv_1", org_id)
    assert [r.id for r in reps_inv] == ["rep_2", "rep_1"]

    evs = repo.list_evidence_for_return(ret_id, org_id)
    assert [e.id for e in evs] == ["ev_1", "ev_2"]

    hist = repo.list_decision_history_for_return(ret_id, org_id)
    assert [h.id for h in hist] == ["dh_1", "dh_2"]

    # Calling readiness check through InvestigationService with Supabase repository catches uncached awaiting_evidence
    from app.api.dependencies import ServiceContainer

    dummy_container = ServiceContainer(repo._settings)
    inv_svc = InvestigationService(
        repository=repo,
        prediction_service=dummy_container.prediction_service,
        agent=dummy_container.investigation_agent,
    )
    readiness = inv_svc.check_return_finalization_readiness(org_id, ret_id)
    assert readiness.ready_for_finalization is False
    assert readiness.total_investigations == 2
    assert readiness.unresolved_investigation_ids == ["inv_2"]

    # Query failures must surface PersistenceError rather than returning partial local cache
    def _failing_query(table: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        raise PersistenceError(f"Simulated Supabase outage on '{table}'")

    monkeypatch.setattr(repo, "_supabase_query", _failing_query)
    with pytest.raises(PersistenceError):
        repo.list_investigations(org_id, return_id=ret_id)


def test_human_review_lifecycle_transitions_flags_and_timestamps(mock_client: TestClient) -> None:
    container = _get_container(mock_client)
    org_id = "org_hr"
    inv = _make_investigation("inv_hr_01", org_id, "ret_hr_01", InvestigationStatus.ESCALATED)
    container.repository.save_investigation(inv)

    # Transition to awaiting_human_review keeps human_review_required=True and completed_at=None
    hr_waiting = container.investigation_service.update_human_review(
        investigation_id="inv_hr_01",
        organization_id=org_id,
        request=InvestigationReviewUpdateRequest(
            status=InvestigationStatus.AWAITING_HUMAN_REVIEW,
            reviewer_id="rev_01",
            notes="Queued for specialist verification",
        ),
    )
    assert hr_waiting.status == InvestigationStatus.AWAITING_HUMAN_REVIEW
    assert hr_waiting.human_review_required is True
    assert hr_waiting.completed_at is None
    assert hr_waiting.assigned_reviewer_id == "rev_01"

    # Invalid execution statuses (open/running) are rejected cleanly
    for bad_status in (InvestigationStatus.OPEN, InvestigationStatus.RUNNING):
        with pytest.raises(DataValidationError):
            container.investigation_service.update_human_review(
                investigation_id="inv_hr_01",
                organization_id=org_id,
                request=InvestigationReviewUpdateRequest(
                    status=bad_status,
                    reviewer_id="rev_01",
                    notes="Invalid transition test",
                ),
            )

    # Wrong organization cannot review
    with pytest.raises(ResourceNotFoundError):
        container.investigation_service.update_human_review(
            investigation_id="inv_hr_01",
            organization_id="org_other",
            request=InvestigationReviewUpdateRequest(
                status=InvestigationStatus.COMPLETED,
                reviewer_id="rev_other",
                notes="Unauthorized org",
            ),
        )

    # Transition to completed clears human_review_required and sets completed_at
    hr_done = container.investigation_service.update_human_review(
        investigation_id="inv_hr_01",
        organization_id=org_id,
        request=InvestigationReviewUpdateRequest(
            status=InvestigationStatus.COMPLETED,
            reviewer_id="rev_02",
            notes="Verified and completed",
        ),
    )
    assert hr_done.status == InvestigationStatus.COMPLETED
    assert hr_done.human_review_required is False
    assert hr_done.completed_at is not None
    assert hr_done.updated_at >= hr_waiting.updated_at

    # Terminal investigation cannot move back to non-terminal status
    with pytest.raises(DataValidationError):
        container.investigation_service.update_human_review(
            investigation_id="inv_hr_01",
            organization_id=org_id,
            request=InvestigationReviewUpdateRequest(
                status=InvestigationStatus.AWAITING_HUMAN_REVIEW,
                reviewer_id="rev_02",
                notes="Cannot reopen terminal investigation",
            ),
        )

    # Closing a completed investigation preserves original completed_at and cannot downgrade back to completed
    hr_closed = container.investigation_service.update_human_review(
        investigation_id="inv_hr_01",
        organization_id=org_id,
        request=InvestigationReviewUpdateRequest(
            status=InvestigationStatus.CLOSED,
            reviewer_id="rev_03",
            notes="Archived after completion",
        ),
    )
    assert hr_closed.status == InvestigationStatus.CLOSED
    assert hr_closed.human_review_required is False
    assert hr_closed.completed_at == hr_done.completed_at

    with pytest.raises(DataValidationError):
        container.investigation_service.update_human_review(
            investigation_id="inv_hr_01",
            organization_id=org_id,
            request=InvestigationReviewUpdateRequest(
                status=InvestigationStatus.COMPLETED,
                reviewer_id="rev_03",
                notes="Cannot downgrade closed",
            ),
        )

    hist = container.repository.list_decision_history_for_return("ret_hr_01", org_id)
    assert len(hist) == 3
    assert hist[-1].details["investigation_status"] == "closed"


def test_failed_stage2_execution_never_marks_investigation_complete(
    mock_client: TestClient, sample_payload: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    container = _get_container(mock_client)
    payload_obj = ReturnAnalysisPayload(**sample_payload)
    ret_id = payload_obj.return_request.return_id
    org_id = "org_fail_s2"

    inv = _make_investigation("inv_fail_01", org_id, ret_id, InvestigationStatus.ESCALATED)
    container.repository.save_investigation(inv)

    def _boom(**_: Any) -> Any:
        raise RuntimeError("Simulated Stage-2 agent failure")

    monkeypatch.setattr(container.escalation_agent, "evaluate", _boom)

    with pytest.raises(RuntimeError, match="Simulated Stage-2 agent failure"):
        container.escalation_service.automate_escalation(
            organization_id=org_id,
            actor_id="n8n_bot",
            request=EscalationAutomateRequest(
                return_id=ret_id,
                investigation_id="inv_fail_01",
                payload=payload_obj,
                n8n_execution_id="exec_fail_01",
            ),
        )

    persisted_inv = container.repository.get_investigation("inv_fail_01", org_id)
    assert persisted_inv is not None
    assert persisted_inv.status == InvestigationStatus.ESCALATED
    assert persisted_inv.completed_at is None
    assert container.repository.list_escalation_automations(org_id, return_id=ret_id) == []

    readiness = container.investigation_service.check_return_finalization_readiness(org_id, ret_id)
    assert readiness.ready_for_finalization is False
    assert readiness.unresolved_investigation_ids == ["inv_fail_01"]


def test_http_end_to_end_stage1_stage2_sync_preserves_awaiting_review_until_human_completion(
    mock_client: TestClient, sample_payload: dict[str, Any]
) -> None:
    headers = {"X-Organization-ID": "org_e2e_sync"}
    ret_id = sample_payload["return_request"]["return_id"]
    container = _get_container(mock_client)

    # 1. Stage-1 investigation starts in awaiting_human_review (no photos missing when 2 photos exist)
    inv_resp = mock_client.post(
        "/api/v1/investigations",
        headers=headers,
        json={
            "return_id": ret_id,
            "payload": sample_payload,
            "trigger_reason": "e2e_lifecycle_test",
        },
    )
    assert inv_resp.status_code == 201
    inv_id = inv_resp.json()["id"]
    initial_status = inv_resp.json()["status"]
    assert initial_status == "awaiting_human_review"

    # 2. Stage-2 n8n Escalate Automation runs via HTTP endpoint -> records trace without auto-completing
    esc_resp = mock_client.post(
        "/api/v1/escalations/automate",
        headers=headers,
        json={
            "return_id": ret_id,
            "investigation_id": inv_id,
            "n8n_execution_id": "exec_http_01",
        },
    )
    assert esc_resp.status_code == 201
    assert esc_resp.json()["investigation_id"] == inv_id

    # Verify GET /investigations/{inv_id} validates tool_trace schema and preserves status
    get_inv = mock_client.get(f"/api/v1/investigations/{inv_id}", headers=headers)
    assert get_inv.status_code == 200
    inv_json = get_inv.json()
    assert inv_json["status"] == "awaiting_human_review"
    assert inv_json["human_review_required"] is True
    assert inv_json["completed_at"] is None
    assert inv_json["tool_trace"][-1]["tool_name"] == "stage2_escalation_automation"

    # Readiness still blocked until human completes review
    r_before = container.investigation_service.check_return_finalization_readiness(
        "org_e2e_sync", ret_id
    )
    assert r_before.ready_for_finalization is False

    # 3. Invalid review transition to 'running' returns HTTP 422
    bad_rev = mock_client.patch(
        f"/api/v1/investigations/{inv_id}/review",
        headers=headers,
        json={"status": "running", "reviewer_id": "rev_http", "notes": "Invalid"},
    )
    assert bad_rev.status_code == 422

    # 4. Human completes review -> status='completed', readiness becomes True
    good_rev = mock_client.patch(
        f"/api/v1/investigations/{inv_id}/review",
        headers=headers,
        json={
            "status": "completed",
            "reviewer_id": "rev_http",
            "decision_action": "auto_approve",
            "notes": "Stage-2 and physical review complete",
        },
    )
    assert good_rev.status_code == 200
    assert good_rev.json()["status"] == "completed"
    assert good_rev.json()["human_review_required"] is False
    assert good_rev.json()["completed_at"] is not None

    r_after = container.investigation_service.check_return_finalization_readiness(
        "org_e2e_sync", ret_id
    )
    assert r_after.ready_for_finalization is True
    assert r_after.total_investigations == 1


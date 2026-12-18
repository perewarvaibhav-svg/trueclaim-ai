"""Tests for n8n-exported JSON workflow import and Stage-2 Escalate Automation AI Agent."""

import copy
import json
from typing import Any

from fastapi.testclient import TestClient
import httpx

from app.agents.escalation_agent import EscalationAutomationAgent
from app.agents.investigation_agent import ExternalLLMClient
from app.core.config import Settings
from app.core.constants import RuntimeMode
from app.db.models import AgentExecutionMode, Stage2EscalationVerdict


def _sample_n8n_exported_workflow(payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": "n8n_wf_ext_42",
        "name": "ReturnIQ Stage-2 Escalate Automation",
        "active": True,
        "nodes": [
            {
                "id": "node_1",
                "name": "Escalate Webhook",
                "type": "n8n-nodes-base.webhook",
                "typeVersion": 2,
                "position": [0, 0],
                "parameters": {"path": "returniq-escalate", "httpMethod": "POST"},
            },
            {
                "id": "node_2",
                "name": "Fetch ReturnIQ Case",
                "type": "n8n-nodes-base.httpRequest",
                "typeVersion": 4,
                "position": [220, 0],
                "parameters": {"url": "http://localhost:8000/api/v1/escalations/automate"},
            },
            {
                "id": "node_3",
                "name": "Stage2 Escalate AI Agent",
                "type": "@n8n/n8n-nodes-langchain.agent",
                "typeVersion": 1,
                "position": [440, 0],
                "parameters": {
                    "text": "Audit why this return escalated; reject if abusive and accept if maybe true.",
                    "options": {"systemMessage": "Protect genuine customers when uncertain."},
                },
            },
            {
                "id": "node_4",
                "name": "Groq Chat Model",
                "type": "@n8n/n8n-nodes-langchain.lmChatGroq",
                "typeVersion": 1,
                "position": [440, 200],
                "parameters": {"model": "openai/gpt-oss-120b"},
            },
            {
                "id": "node_5",
                "name": "Route Reject vs Accept",
                "type": "n8n-nodes-base.if",
                "typeVersion": 2,
                "position": [680, 0],
                "parameters": {"conditions": {}},
            },
        ],
        "connections": {
            "Escalate Webhook": {"main": [[{"node": "Fetch ReturnIQ Case", "type": "main", "index": 0}]]},
        },
        "pinData": {
            "Escalate Webhook": [{"json": payload}],
        },
        "settings": {"executionOrder": "v1"},
        "meta": {"templateCredsSetupCompleted": True},
    }


def test_import_and_upload_n8n_workflow_json_and_org_isolation(
    mock_client: TestClient, sample_payload: dict[str, Any]
) -> None:
    headers_a = {"X-Organization-ID": "org_alpha"}
    headers_b = {"X-Organization-ID": "org_beta"}
    wf_json = _sample_n8n_exported_workflow(sample_payload)

    # 1. Raw n8n-exported JSON import
    imp = mock_client.post("/api/v1/escalations/n8n/import", headers=headers_a, json=wf_json)
    assert imp.status_code == 201
    wf_data = imp.json()
    assert wf_data["name"] == "ReturnIQ Stage-2 Escalate Automation"
    assert wf_data["node_count"] == 5
    assert "Escalate Webhook" in wf_data["trigger_nodes"]
    assert "Stage2 Escalate AI Agent" in wf_data["ai_agent_nodes"]
    assert "Groq Chat Model" in wf_data["llm_nodes"]
    assert "Route Reject vs Accept" in wf_data["decision_nodes"]
    assert wf_data["pinned_return_ids"] == [sample_payload["return_request"]["return_id"]]

    # Cross-org isolation on GET
    assert mock_client.get(f"/api/v1/escalations/n8n/workflows/{wf_data['id']}", headers=headers_b).status_code == 404
    assert mock_client.get(f"/api/v1/escalations/n8n/workflows/{wf_data['id']}", headers=headers_a).status_code == 200

    # 2. Multipart .json file upload (as exported from n8n) + automatic execution on pinned return
    up = mock_client.post(
        "/api/v1/escalations/n8n/upload",
        headers=headers_a,
        files={"file": ("escalate_agent.json", json.dumps(wf_json).encode("utf-8"), "application/json")},
    )
    assert up.status_code == 201
    up_data = up.json()
    assert up_data["executed_count"] == 1
    assert up_data["results"][0]["return_id"] == sample_payload["return_request"]["return_id"]
    assert up_data["results"][0]["verdict"] in {"accept", "reject"}
    assert len(up_data["results"][0]["thorough_checks"]) >= 5


def test_stage2_accepts_maybe_true_and_rejects_confirmed_abuse(
    mock_client: TestClient, sample_payload: dict[str, Any]
) -> None:
    headers = {"X-Organization-ID": "org_stage2"}

    # Case A: Maybe true genuine fit/defect claim -> Stage-2 accepts
    maybe_payload = copy.deepcopy(sample_payload)
    maybe_payload["return_request"]["return_id"] = "ret_maybe_true_01"
    maybe_payload["return_request"]["reason_code"] = "size_too_small"
    maybe_payload["return_request"]["reason_text"] = "Size runs small around shoulders, requesting exchange."
    maybe_payload["customer"]["prior_abusive_flags"] = 0
    maybe_payload["customer"]["chargeback_count"] = 0

    res_accept = mock_client.post(
        "/api/v1/escalations/automate",
        headers=headers,
        json={
            "return_id": "ret_maybe_true_01",
            "payload": maybe_payload,
            "n8n_execution_id": "exec_accept_01",
        },
    )
    assert res_accept.status_code == 201
    accept_data = res_accept.json()
    assert accept_data["verdict"] == "accept"
    assert accept_data["is_maybe_true"] is True
    assert len(accept_data["why_escalated"]) >= 1
    assert len(accept_data["accept_plausibility_points"]) >= 1

    # Case B: Warehouse inspection contradicts claim -> Stage-2 confirms abuse & rejects
    bad_payload = copy.deepcopy(sample_payload)
    bad_payload["return_request"]["return_id"] = "ret_confirmed_abuse_02"
    bad_payload["customer"]["prior_abusive_flags"] = 3
    bad_payload["customer"]["chargeback_count"] = 2

    ev = mock_client.post(
        "/api/v1/evidence",
        headers=headers,
        json={
            "return_id": "ret_confirmed_abuse_02",
            "evidence_type": "warehouse_inspection",
            "source": "warehouse_inspector",
            "title": "Empty brick parcel received",
        },
    )
    assert ev.status_code == 201
    ev_id = ev.json()["id"]
    insp = mock_client.post(
        f"/api/v1/evidence/{ev_id}/inspect",
        headers=headers,
        json={
            "inspection_outcome": "contradicts_claim",
            "inspector_id": "wh_01",
            "inspector_notes": "Parcel contained worn unrelated garment.",
        },
    )
    assert insp.status_code == 200

    res_reject = mock_client.post(
        "/api/v1/escalations/automate",
        headers=headers,
        json={
            "return_id": "ret_confirmed_abuse_02",
            "payload": bad_payload,
            "n8n_execution_id": "exec_reject_02",
        },
    )
    assert res_reject.status_code == 201
    reject_data = res_reject.json()
    assert reject_data["verdict"] == "reject"
    assert reject_data["is_confirmed_abusive"] is True
    assert len(reject_data["supporting_abuse_points"]) >= 1

    # Fetch list & detail + verify Stage-2 contracts exposed in n8n contracts endpoint
    listed = mock_client.get("/api/v1/escalations", headers=headers)
    assert listed.status_code == 200
    assert listed.json()["total"] == 2

    fetched = mock_client.get(f"/api/v1/escalations/{reject_data['id']}", headers=headers)
    assert fetched.status_code == 200

    contracts = mock_client.get("/api/v1/integrations/n8n/contracts")
    keys = {c["workflow_key"] for c in contracts.json()["contracts"]}
    assert "wf_n8n_escalate_workflow_import" in keys
    assert "wf_stage2_escalate_automation" in keys


def test_stage2_agent_live_groq_mock_transport(
    mock_client: TestClient, sample_payload: dict[str, Any]
) -> None:
    def _mock_stage2_llm(_: httpx.Request) -> httpx.Response:
        body = {
            "verdict": "accept",
            "verdict_confidence": 0.78,
            "is_maybe_true": True,
            "is_confirmed_abusive": False,
            "why_escalated": ["Stage-1 P(abusive) elevated on late return timing"],
            "supporting_abuse_points": ["Days since delivery higher than average"],
            "accept_plausibility_points": ["Zero prior flags/chargebacks and coherent complaint"],
            "reasoning_summary": "Accepted because evidence indicates a plausible genuine fit/defect issue.",
        }
        return httpx.Response(
            200,
            json={"model": "openai/gpt-oss-120b", "choices": [{"message": {"role": "assistant", "content": json.dumps(body)}}]},
        )

    from app.api.dependencies import get_container
    from app.schemas.return_data import ReturnAnalysisPayload

    container = mock_client.app.dependency_overrides[get_container]()
    settings = Settings(
        _env_file=None,
        runtime_mode=RuntimeMode.PRODUCTION,
        llm_provider="groq",
        groq_api_key="test-groq-secret",
        llm_model="openai/gpt-oss-120b",
    )
    agent = EscalationAutomationAgent(
        settings=settings,
        repository=container.repository,
        product_analyzer=container.product_insights_analyzer,
        adaptive_evidence=container.adaptive_evidence_engine,
        counterfactual_analyzer=container.counterfactual_analyzer,
        llm_client=ExternalLLMClient(settings, http_client=httpx.Client(transport=httpx.MockTransport(_mock_stage2_llm))),
    )
    out = agent.evaluate(
        organization_id="org_groq_s2",
        return_id=sample_payload["return_request"]["return_id"],
        trigger_reason="stage2_test",
        prediction=None,
        payload=ReturnAnalysisPayload(**sample_payload),
    )
    assert out.agent_execution_mode == AgentExecutionMode.LLM_LIVE
    assert out.verdict == Stage2EscalationVerdict.ACCEPT
    assert out.is_maybe_true is True
    assert out.llm_model == "openai/gpt-oss-120b"

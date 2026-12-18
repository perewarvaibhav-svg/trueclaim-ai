"""Tests for Automated Return Investigation Agent, Evidence Chain, Adaptive Evidence, and Dispute Dossiers."""

import copy
import json
from typing import Any

from fastapi.testclient import TestClient
import httpx

from app.agents.investigation_agent import ExternalLLMClient, ReturnInvestigationAgent
from app.core.config import Settings
from app.core.constants import RuntimeMode
from app.db.models import AgentExecutionMode


def test_investigation_unconfigured_llm_honesty_in_production(
    prod_untrained_client: TestClient, sample_payload: dict[str, Any]
) -> None:
    headers = {"X-Organization-ID": "org_prod_01"}
    resp = prod_untrained_client.post(
        "/api/v1/investigations",
        headers=headers,
        json={
            "return_id": sample_payload["return_request"]["return_id"],
            "payload": sample_payload,
            "trigger_reason": "high_value_verification",
        },
    )
    assert resp.status_code == 201
    data = resp.json()
    assert data["agent_execution_mode"] == "llm_not_configured"
    assert data["human_review_required"] is True
    assert len(data["tool_trace"]) >= 4
    assert "not configured" in data["latest_report"]["executive_summary"].lower()


def test_live_llm_tool_calling_agent_loop_with_mock_transport(
    mock_client: TestClient, sample_payload: dict[str, Any]
) -> None:
    """Verify multi-step OpenAI-compatible tool-calling loop executes tools and parses structured JSON."""
    turn_counter = {"n": 0}

    def _mock_llm_handler(request: httpx.Request) -> httpx.Response:
        turn_counter["n"] += 1
        if turn_counter["n"] == 1:
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "content": None,
                                "tool_calls": [
                                    {
                                        "id": "call_1",
                                        "type": "function",
                                        "function": {
                                            "name": "get_return_and_prediction_context",
                                            "arguments": "{}",
                                        },
                                    },
                                    {
                                        "id": "call_2",
                                        "type": "function",
                                        "function": {
                                            "name": "get_adaptive_evidence_recommendations",
                                            "arguments": "{}",
                                        },
                                    },
                                ],
                            }
                        }
                    ]
                },
            )
        final_json = {
            "executive_summary": "Live LLM reviewed context and evidence recommendations.",
            "risk_assessment": "Moderate risk; human review preserved.",
            "supporting_signals": ["Refund requested on defective item"],
            "mitigating_signals": ["2 evidence photos attached"],
            "evidence_gaps": ["Warehouse inspection pending"],
            "recommended_next_steps": ["Inspect physical item on arrival"],
            "escalation_recommended": False,
            "human_review_required": True,
        }
        return httpx.Response(
            200,
            json={"choices": [{"message": {"role": "assistant", "content": json.dumps(final_json)}}]},
        )

    transport = httpx.MockTransport(_mock_llm_handler)
    http_client = httpx.Client(transport=transport)
    settings = Settings(
        runtime_mode=RuntimeMode.PRODUCTION,
        llm_provider="openai",
        llm_api_key="test-llm-key",
        llm_model="gpt-4o-mini",
    )

    from app.api.dependencies import get_container

    container = mock_client.app.dependency_overrides[get_container]()
    agent = ReturnInvestigationAgent(
        settings=settings,
        repository=container.repository,
        product_analyzer=container.product_insights_analyzer,
        adaptive_evidence=container.adaptive_evidence_engine,
        counterfactual_analyzer=container.counterfactual_analyzer,
        llm_client=ExternalLLMClient(settings, http_client=http_client),
    )

    output = agent.investigate(
        organization_id="org_live_test",
        return_id="ret_test_001",
        trigger_reason="test_live_loop",
        prediction=None,
        payload=None,
    )
    assert output.agent_execution_mode == AgentExecutionMode.LLM_LIVE
    assert len(output.tool_trace) == 2
    assert output.tool_trace[0]["tool_name"] == "get_return_and_prediction_context"
    assert output.human_review_required is True
    assert "Live LLM reviewed context" in output.executive_summary


def test_end_to_end_evidence_chain_adaptive_collection_investigation_and_dossier(
    mock_client: TestClient, sample_payload: dict[str, Any]
) -> None:
    headers = {"X-Organization-ID": "org_retail_01"}
    payload = copy.deepcopy(sample_payload)
    payload["return_request"]["evidence_photos_count"] = 0
    payload["customer"]["prior_abusive_flags"] = 1
    ret_id = payload["return_request"]["return_id"]

    # 1. Analyze prediction with org scope
    pred_resp = mock_client.post("/api/v1/predictions/analyze", headers=headers, json=payload)
    assert pred_resp.status_code == 200
    pred_id = pred_resp.json()["prediction_id"]

    # 2. Launch investigation in mock_development mode
    inv_resp = mock_client.post(
        "/api/v1/investigations",
        headers=headers,
        json={
            "return_id": ret_id,
            "prediction_id": pred_id,
            "trigger_reason": "missing_photos_with_prior_flag",
        },
    )
    assert inv_resp.status_code == 201
    inv_data = inv_resp.json()
    inv_id = inv_data["id"]
    assert inv_data["agent_execution_mode"] == "mock_development"
    assert inv_data["human_review_required"] is True

    # 3. Compute adaptive evidence recommendations & create workflow requests
    rec_resp = mock_client.post(
        "/api/v1/evidence/recommendations",
        headers=headers,
        json={
            "return_id": ret_id,
            "prediction_id": pred_id,
            "investigation_id": inv_id,
            "create_workflow_requests": True,
        },
    )
    assert rec_resp.status_code == 200
    rec_data = rec_resp.json()
    assert rec_data["collection_required"] is True
    assert len(rec_data["created_requests"]) >= 1
    ev_types = {r["evidence_type"] for r in rec_data["recommendations"]}
    assert "product_photo" in ev_types

    # 4. Submit product_photo evidence -> fulfills matching pending request
    ev_resp = mock_client.post(
        "/api/v1/evidence",
        headers=headers,
        json={
            "return_id": ret_id,
            "prediction_id": pred_id,
            "investigation_id": inv_id,
            "evidence_type": "product_photo",
            "source": "customer",
            "title": "Zipper defect close-up",
            "storage_uri": "s3://returniq-evidence/ret_test_001/zipper.jpg",
            "sha256_checksum": "abc123def456",
        },
    )
    assert ev_resp.status_code == 201
    ev_id = ev_resp.json()["id"]

    # 5. Record warehouse inspection on that evidence
    insp_resp = mock_client.post(
        f"/api/v1/evidence/{ev_id}/inspect",
        headers=headers,
        json={
            "inspection_outcome": "supports_claim",
            "inspector_id": "wh_inspector_07",
            "inspector_notes": "Verified broken zipper teeth matches photo.",
        },
    )
    assert insp_resp.status_code == 200
    assert insp_resp.json()["inspection_outcome"] == "supports_claim"

    # 6. Check evidence chain shows record + verified request
    chain_resp = mock_client.get(f"/api/v1/evidence/{ret_id}", headers=headers)
    assert chain_resp.status_code == 200
    assert chain_resp.json()["total_records"] == 1
    photo_reqs = [
        q for q in chain_resp.json()["evidence_requests"] if q["evidence_type"] == "product_photo"
    ]
    assert photo_reqs[0]["status"] == "verified"

    # 7. Human reviewer updates investigation
    rev_resp = mock_client.patch(
        f"/api/v1/investigations/{inv_id}/review",
        headers=headers,
        json={
            "status": "completed",
            "reviewer_id": "analyst_jane",
            "decision_action": "auto_approve",
            "notes": "Evidence verified; approve genuine defect return.",
        },
    )
    assert rev_resp.status_code == 200
    assert rev_resp.json()["status"] == "completed"

    # 8. Generate structured Dispute Dossier
    dos_resp = mock_client.post(
        "/api/v1/dossiers/generate",
        headers=headers,
        json={"return_id": ret_id, "prediction_id": pred_id, "investigation_id": inv_id},
    )
    assert dos_resp.status_code == 201
    dossier = dos_resp.json()
    assert len(dossier["dossier_checksum"]) == 64
    assert len(dossier["evidence_chain"]) == 1
    assert len(dossier["investigation_reports"]) == 1
    assert len(dossier["decision_history"]) >= 4
    assert "never automatically rejects" in dossier["policy_statement"].lower()

    get_dos = mock_client.get(f"/api/v1/dossiers/{dossier['id']}", headers=headers)
    assert get_dos.status_code == 200
    assert get_dos.json()["dossier_checksum"] == dossier["dossier_checksum"]


def test_groq_provider_routing_and_mock_transport(mock_client: TestClient) -> None:
    """Verify Groq provider defaults to Groq's OpenAI-compatible endpoint and sends Bearer key + model."""
    captured: dict[str, Any] = {}

    def _mock_groq_handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["auth"] = request.headers.get("Authorization")
        captured["body"] = json.loads(request.content.decode("utf-8"))
        final_json = {
            "executive_summary": "Groq Llama 3.3 investigation complete.",
            "risk_assessment": "Low abuse probability; genuine fit issue.",
            "supporting_signals": [],
            "mitigating_signals": ["Consistent fit narrative"],
            "evidence_gaps": [],
            "recommended_next_steps": ["Auto-approve return"],
            "escalation_recommended": False,
            "human_review_required": False,
        }
        return httpx.Response(
            200,
            json={"choices": [{"message": {"role": "assistant", "content": json.dumps(final_json)}}]},
        )

    http_client = httpx.Client(transport=httpx.MockTransport(_mock_groq_handler))
    settings = Settings(
        runtime_mode=RuntimeMode.PRODUCTION,
        llm_provider="groq",
        groq_api_key="test-groq-secret",
        llm_model="llama-3.3-70b-versatile",
        llm_base_url=None,
    )

    from app.api.dependencies import get_container

    container = mock_client.app.dependency_overrides[get_container]()
    agent = ReturnInvestigationAgent(
        settings=settings,
        repository=container.repository,
        product_analyzer=container.product_insights_analyzer,
        adaptive_evidence=container.adaptive_evidence_engine,
        counterfactual_analyzer=container.counterfactual_analyzer,
        llm_client=ExternalLLMClient(settings, http_client=http_client),
    )

    output = agent.investigate(
        organization_id="org_groq_test",
        return_id="ret_groq_001",
        trigger_reason="test_groq_provider",
        prediction=None,
        payload=None,
    )
    assert captured["url"] == "https://api.groq.com/openai/v1/chat/completions"
    assert captured["auth"] == "Bearer test-groq-secret"
    assert captured["body"]["model"] == "llama-3.3-70b-versatile"
    assert output.agent_execution_mode == AgentExecutionMode.LLM_LIVE
    assert output.llm_provider == "groq"
    assert output.llm_model == "llama-3.3-70b-versatile"


def test_groq_fallback_model_routing_and_model_info(mock_client: TestClient) -> None:
    """Verify ExternalLLMClient fails over from unavailable primary model to verified fallback models."""
    tried_models: list[str] = []

    def _mock_failover_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        tried_models.append(body["model"])
        if len(tried_models) == 1:
            return httpx.Response(
                404,
                json={"error": {"message": "model_not_found", "code": "model_not_found"}},
            )
        final_json = {
            "executive_summary": "Fallback model succeeded.",
            "risk_assessment": "Low risk.",
            "supporting_signals": [],
            "mitigating_signals": [],
            "evidence_gaps": [],
            "recommended_next_steps": ["Auto-approve return"],
            "escalation_recommended": False,
            "human_review_required": True,
        }
        return httpx.Response(
            200,
            json={
                "model": body["model"],
                "choices": [{"message": {"role": "assistant", "content": json.dumps(final_json)}}],
            },
        )

    http_client = httpx.Client(transport=httpx.MockTransport(_mock_failover_handler))
    settings = Settings(
        _env_file=None,
        runtime_mode=RuntimeMode.PRODUCTION,
        llm_provider="groq",
        groq_api_key="test-groq-secret",
        llm_model="openai/gpt-oss-120b",
        llm_fallback_models=["qwen/qwen3.8-27b", "openai/gpt-oss-20b"],
    )

    from app.api.dependencies import get_container

    container = mock_client.app.dependency_overrides[get_container]()
    agent = ReturnInvestigationAgent(
        settings=settings,
        repository=container.repository,
        product_analyzer=container.product_insights_analyzer,
        adaptive_evidence=container.adaptive_evidence_engine,
        counterfactual_analyzer=container.counterfactual_analyzer,
        llm_client=ExternalLLMClient(settings, http_client=http_client),
    )

    output = agent.investigate(
        organization_id="org_groq_failover",
        return_id="ret_groq_002",
        trigger_reason="test_failover",
        prediction=None,
        payload=None,
    )
    assert tried_models == ["openai/gpt-oss-120b", "qwen/qwen3.8-27b"]
    assert output.llm_model == "qwen/qwen3.8-27b"

    info = mock_client.get("/api/v1/model/info")
    assert info.status_code == 200
    assert info.json()["llm_available_models"] == [
        "openai/gpt-oss-120b",
        "qwen/qwen3.8-27b",
        "openai/gpt-oss-20b",
    ]

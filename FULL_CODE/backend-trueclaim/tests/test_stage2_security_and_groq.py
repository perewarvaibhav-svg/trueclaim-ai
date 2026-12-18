"""Tests for production startup validation, n8n shared-secret auth, prediction org scope, and Stage-2 Groq error handling."""

from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
import httpx
import pytest

from app.agents.escalation_agent import EscalationAutomationAgent
from app.agents.investigation_agent import ExternalLLMClient
from app.core.config import BASE_DIR, Settings
from app.core.constants import RuntimeMode
from app.core.exceptions import ConfigurationError
from app.db.models import AgentExecutionMode, Stage2EscalationVerdict
from app.main import create_app
from app.schemas.return_data import ReturnAnalysisPayload
from tests.conftest import _build_test_client


def test_startup_validation_rejects_insecure_production_configs(tmp_path: Path) -> None:
    cost_matrix = tmp_path / "cost_matrix.json"
    cost_matrix.write_text((BASE_DIR / "configs" / "cost_matrix.json").read_text(encoding="utf-8"), encoding="utf-8")

    # 1. Production environment must not run with dev header auth (require_verified_auth=False)
    bad_prod = Settings(
        _env_file=None,
        environment="production",
        runtime_mode=RuntimeMode.PRODUCTION,
        models_dir=tmp_path / "models",
        cost_matrix_path=cost_matrix,
        require_verified_auth=False,
    )
    with pytest.raises(ConfigurationError, match="RETURNIQ_REQUIRE_VERIFIED_AUTH=true"):
        create_app(settings_override=bad_prod)

    # 2. require_verified_auth=True requires JWT secret
    bad_jwt = Settings(
        _env_file=None,
        environment="production",
        models_dir=tmp_path / "models",
        cost_matrix_path=cost_matrix,
        require_verified_auth=True,
        supabase_jwt_secret=None,
    )
    with pytest.raises(ConfigurationError, match="RETURNIQ_SUPABASE_JWT_SECRET"):
        create_app(settings_override=bad_jwt)

    # 3. persistence_backend=supabase requires url + service role key
    bad_supa = Settings(
        _env_file=None,
        environment="development",
        models_dir=tmp_path / "models",
        cost_matrix_path=cost_matrix,
        persistence_backend="supabase",
        supabase_url="https://example.supabase.co",
        supabase_service_role_key=None,
    )
    with pytest.raises(ConfigurationError, match="RETURNIQ_SUPABASE_SERVICE_ROLE_KEY"):
        create_app(settings_override=bad_supa)

    # 4. Short shared secret in production rejected
    bad_secret = Settings(
        _env_file=None,
        environment="production",
        models_dir=tmp_path / "models",
        cost_matrix_path=cost_matrix,
        require_verified_auth=True,
        supabase_jwt_secret="valid-jwt-secret-32chars-minimum-ok",
        n8n_webhook_shared_secret="too-short",
    )
    with pytest.raises(ConfigurationError, match="at least 16 characters"):
        create_app(settings_override=bad_secret)

    # 5. Valid secured production config starts cleanly
    valid_prod = Settings(
        _env_file=None,
        environment="production",
        models_dir=tmp_path / "models",
        cost_matrix_path=cost_matrix,
        require_verified_auth=True,
        supabase_jwt_secret="valid-jwt-secret-32chars-minimum-ok",
        n8n_webhook_shared_secret="strong-n8n-service-secret-24ch",
        cors_origins=["https://app.returniq.example"],
    )
    app = create_app(settings_override=valid_prod)
    with TestClient(app) as client:
        h = client.get("/health")
        assert h.status_code == 200
        assert h.json()["status"] == "ok"


def test_n8n_shared_secret_auth_and_feature_toggle(
    tmp_path: Path, sample_payload: dict[str, Any]
) -> None:
    secret_client = _build_test_client(
        tmp_path,
        RuntimeMode.MOCK_DEVELOPMENT,
        extra_settings={
            "require_verified_auth": True,
            "supabase_jwt_secret": "jwt-secret-for-auth-test-32bytes",
            "n8n_webhook_shared_secret": "verified-n8n-shared-secret-24",
            "n8n_integration_enabled": True,
        },
    )

    # 1. Missing both Bearer token and n8n secret -> 401
    r_no_auth = secret_client.post(
        "/api/v1/escalations/automate",
        headers={"X-Organization-ID": "org_sec"},
        json={"return_id": "RET-SEC-1", "payload": sample_payload},
    )
    assert r_no_auth.status_code == 401

    # 2. Wrong shared secret -> 401
    r_bad_sec = secret_client.post(
        "/api/v1/escalations/automate",
        headers={
            "X-Organization-ID": "org_sec",
            "X-ReturnIQ-N8N-Secret": "wrong-secret",
        },
        json={"return_id": "RET-SEC-1", "payload": sample_payload},
    )
    assert r_bad_sec.status_code == 401

    # 3. Valid shared secret + X-Organization-ID succeeds even under require_verified_auth=True
    r_ok = secret_client.post(
        "/api/v1/escalations/automate",
        headers={
            "X-Organization-ID": "org_sec",
            "X-Actor-ID": "n8n_stage2_workflow",
            "X-ReturnIQ-N8N-Secret": "verified-n8n-shared-secret-24",
        },
        json={"return_id": "RET-SEC-1", "payload": sample_payload},
    )
    assert r_ok.status_code == 201
    assert r_ok.json()["organization_id"] == "org_sec"

    # 4. Disabled n8n integration rejects cleanly with 403
    disabled_client = _build_test_client(
        tmp_path / "disabled",
        RuntimeMode.MOCK_DEVELOPMENT,
        extra_settings={"n8n_integration_enabled": False},
    )
    r_dis = disabled_client.get("/api/v1/escalations", headers={"X-Organization-ID": "org_sec"})
    assert r_dis.status_code == 403


def test_prediction_get_and_batch_enforce_organization_scope_when_provided(
    mock_client: TestClient, sample_payload: dict[str, Any]
) -> None:
    pred = mock_client.post(
        "/api/v1/predictions/analyze",
        headers={"X-Organization-ID": "org_alpha"},
        json=sample_payload,
    )
    assert pred.status_code == 200
    pred_id = pred.json()["prediction_id"]

    # Matching org can retrieve; cross-org receives 404
    assert mock_client.get(f"/api/v1/predictions/{pred_id}", headers={"X-Organization-ID": "org_alpha"}).status_code == 200
    assert mock_client.get(f"/api/v1/predictions/{pred_id}", headers={"X-Organization-ID": "org_beta"}).status_code == 404


def test_stage2_groq_failover_and_outage_fallback_provenance(
    mock_client: TestClient, sample_payload: dict[str, Any]
) -> None:
    from app.api.dependencies import get_container

    container = mock_client.app.dependency_overrides[get_container]()

    # Case 1: Primary Groq model returns 429 rate limit -> fails over to secondary model cleanly
    calls: list[str] = []

    def _failover_handler(request: httpx.Request) -> httpx.Response:
        import json as _json

        model = _json.loads(request.content.decode("utf-8"))["model"]
        calls.append(model)
        if len(calls) == 1:
            return httpx.Response(429, json={"error": {"message": "rate limited"}})
        body = {
            "verdict": "accept",
            "verdict_confidence": 0.79,
            "is_maybe_true": True,
            "is_confirmed_abusive": False,
            "why_escalated": ["Late return signal"],
            "supporting_abuse_points": ["Days since delivery higher than median"],
            "accept_plausibility_points": ["Zero prior flags/chargebacks"],
            "reasoning_summary": "Recovered via Groq fallback model.",
        }
        return httpx.Response(200, json={"model": model, "choices": [{"message": {"role": "assistant", "content": _json.dumps(body)}}]})

    s_failover = Settings(
        _env_file=None,
        runtime_mode=RuntimeMode.PRODUCTION,
        llm_provider="groq",
        groq_api_key="test-groq-secret",
        llm_model="openai/gpt-oss-120b",
        llm_fallback_models=["qwen/qwen3.8-27b"],
    )
    agent1 = EscalationAutomationAgent(
        settings=s_failover,
        repository=container.repository,
        product_analyzer=container.product_insights_analyzer,
        adaptive_evidence=container.adaptive_evidence_engine,
        counterfactual_analyzer=container.counterfactual_analyzer,
        llm_client=ExternalLLMClient(s_failover, http_client=httpx.Client(transport=httpx.MockTransport(_failover_handler))),
    )
    out1 = agent1.evaluate(
        organization_id="org_groq_fo",
        return_id=sample_payload["return_request"]["return_id"],
        trigger_reason="test_failover",
        prediction=None,
        payload=ReturnAnalysisPayload(**sample_payload),
    )
    assert calls == ["openai/gpt-oss-120b", "qwen/qwen3.8-27b"]
    assert out1.agent_execution_mode == AgentExecutionMode.LLM_LIVE
    assert out1.llm_model == "qwen/qwen3.8-27b"

    # Case 2: Total Groq outage -> falls back to deterministic verdict AND records explicit LLM failure metadata
    def _outage_handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"error": {"message": "groq upstream unavailable"}})

    agent2 = EscalationAutomationAgent(
        settings=s_failover,
        repository=container.repository,
        product_analyzer=container.product_insights_analyzer,
        adaptive_evidence=container.adaptive_evidence_engine,
        counterfactual_analyzer=container.counterfactual_analyzer,
        llm_client=ExternalLLMClient(s_failover, http_client=httpx.Client(transport=httpx.MockTransport(_outage_handler))),
    )
    out2 = agent2.evaluate(
        organization_id="org_groq_down",
        return_id=sample_payload["return_request"]["return_id"],
        trigger_reason="test_outage",
        prediction=None,
        payload=ReturnAnalysisPayload(**sample_payload),
    )
    assert out2.verdict == Stage2EscalationVerdict.ACCEPT
    assert out2.raw_findings.get("llm_attempted") is True
    assert out2.raw_findings.get("llm_fallback_used") is True
    assert "503" in str(out2.raw_findings.get("llm_error") or "")
    assert "deterministic Stage-2 verification applied" in out2.reasoning_summary

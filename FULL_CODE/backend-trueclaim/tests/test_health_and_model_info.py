"""Tests for GET /health, GET /api/v1/model/info, Request IDs, and CORS."""

from fastapi.testclient import TestClient


def test_health_endpoint_untrained_production(prod_untrained_client: TestClient) -> None:
    resp = prod_untrained_client.get("/health", headers={"X-Request-ID": "req-health-123"})
    assert resp.status_code == 200
    assert resp.headers["X-Request-ID"] == "req-health-123"
    data = resp.json()
    assert data["status"] == "ok"
    assert data["runtime_mode"] == "production"
    assert data["model_status"] == "model_not_trained"
    assert data["cost_matrix_loaded"] is True
    assert data["request_id"] == "req-health-123"


def test_model_info_reports_not_trained_and_null_metrics(
    prod_untrained_client: TestClient,
) -> None:
    resp = prod_untrained_client.get("/api/v1/model/info")
    assert resp.status_code == 200
    data = resp.json()
    assert data["is_trained"] is False
    assert data["model_status"] == "model_not_trained"
    assert data["artifact_exists"] is False
    assert data["evaluation_metrics"] is None
    assert set(data["classes"]) == {
        "abusive",
        "genuine_quality",
        "genuine_fit",
        "genuine_wrong_item",
    }


def test_cors_headers_present_for_allowed_origin(mock_client: TestClient) -> None:
    resp = mock_client.options(
        "/health",
        headers={
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert resp.status_code == 200
    assert resp.headers.get("access-control-allow-origin") == "http://localhost:3000"

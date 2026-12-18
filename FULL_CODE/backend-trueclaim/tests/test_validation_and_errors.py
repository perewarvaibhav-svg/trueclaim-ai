"""Tests for request validation, malformed inputs, probability sums, and error handling."""

import copy
from typing import Any

from fastapi.testclient import TestClient


def test_missing_required_fields_returns_422(mock_client: TestClient) -> None:
    resp = mock_client.post("/api/v1/predictions/analyze", json={"return_request": {}})
    assert resp.status_code == 422
    body = resp.json()
    assert body["error"]["code"] == "REQUEST_VALIDATION_ERROR"
    assert "request_id" in body["error"]


def test_quantity_returned_exceeding_ordered_returns_422(
    mock_client: TestClient, sample_payload: dict[str, Any]
) -> None:
    bad = copy.deepcopy(sample_payload)
    bad["order_item"]["quantity_ordered"] = 1
    bad["order_item"]["quantity_returned"] = 2
    resp = mock_client.post("/api/v1/predictions/analyze", json=bad)
    assert resp.status_code == 422


def test_delivered_before_order_placed_returns_422(
    mock_client: TestClient, sample_payload: dict[str, Any]
) -> None:
    bad = copy.deepcopy(sample_payload)
    bad["order"]["delivered_at"] = "2026-10-01T00:00:00Z"
    resp = mock_client.post("/api/v1/predictions/analyze", json=bad)
    assert resp.status_code == 422


def test_probability_sum_validation_rejects_invalid_distribution(
    mock_client: TestClient,
) -> None:
    resp = mock_client.post(
        "/api/v1/decisions/evaluate",
        json={
            "class_probabilities": {
                "abusive": 0.50,
                "genuine_quality": 0.50,
                "genuine_fit": 0.25,
                "genuine_wrong_item": 0.0,
            }
        },
    )
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "REQUEST_VALIDATION_ERROR"


def test_get_nonexistent_prediction_returns_404(mock_client: TestClient) -> None:
    resp = mock_client.get("/api/v1/predictions/pred_does_not_exist")
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "PREDICTION_NOT_FOUND"

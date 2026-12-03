"""Tests for Fairness & False-Positive Intelligence and Counterfactual Return Investigation."""

import copy
from typing import Any

from fastapi.testclient import TestClient


def test_fairness_empty_and_synthetic_outcomes_reporting(
    mock_client: TestClient, sample_payload: dict[str, Any]
) -> None:
    headers = {"X-Organization-ID": "org_fair_01"}

    # Empty report must NOT fabricate metrics
    empty_resp = mock_client.get("/api/v1/fairness/report", headers=headers)
    assert empty_resp.status_code == 200
    empty_data = empty_resp.json()
    assert empty_data["status"] == "insufficient_outcome_data"
    assert empty_data["overall_false_positive_rate"] is None

    # Create 2 predictions: 1 genuine, 1 high-risk flagged as suspicious
    p1 = mock_client.post("/api/v1/predictions/analyze", headers=headers, json=sample_payload).json()

    high_risk = copy.deepcopy(sample_payload)
    high_risk["return_request"]["return_id"] = "ret_fp_002"
    high_risk["return_request"]["evidence_photos_count"] = 0
    high_risk["customer"]["prior_abusive_flags"] = 3
    high_risk["customer"]["chargeback_count"] = 2
    high_risk["customer"]["returns_last_30d"] = 4
    high_risk["customer"]["returns_last_90d"] = 4
    high_risk["customer"]["total_returns_count"] = 5
    high_risk["order_item"]["is_final_sale"] = True
    p2 = mock_client.post("/api/v1/predictions/analyze", headers=headers, json=high_risk).json()

    # Record synthetic outcomes: p2 turned out to be a genuine quality defect (False Positive!)
    o1 = mock_client.post(
        "/api/v1/fairness/outcomes",
        headers=headers,
        json={
            "prediction_id": p1["prediction_id"],
            "actual_outcome": "genuine_quality",
            "reviewer_id": "qa_lead",
            "customer_segment": "repeat_buyer",
            "return_category": "apparel",
            "language": "en",
            "is_synthetic": True,
        },
    )
    assert o1.status_code == 201
    assert o1.json()["is_false_positive"] is False

    o2 = mock_client.post(
        "/api/v1/fairness/outcomes",
        headers=headers,
        json={
            "prediction_id": p2["prediction_id"],
            "actual_outcome": "genuine_quality",
            "reviewer_id": "qa_lead",
            "customer_segment": "new_account",
            "return_category": "apparel",
            "language": "en",
            "is_synthetic": True,
        },
    )
    assert o2.status_code == 201
    assert o2.json()["is_false_positive"] is True

    report = mock_client.get("/api/v1/fairness/report", headers=headers).json()
    assert report["status"] == "computed"
    assert report["total_reviewed_cases"] == 2
    assert report["synthetic_cases_count"] == 2
    assert report["overall_false_positive_rate"] == 0.5
    assert p2["prediction_id"] in report["false_positive_prediction_ids"]
    assert report["max_fpr_disparity_by_customer_segment"] == 1.0
    assert len(report["alerts"]) >= 2


def test_counterfactual_simulation_untrained_and_mock_modes(
    prod_untrained_client: TestClient,
    mock_client: TestClient,
    sample_payload: dict[str, Any],
) -> None:
    headers = {"X-Organization-ID": "org_cf_01"}

    # 1. Production untrained mode must never fabricate counterfactual probabilities
    prod_cf = prod_untrained_client.post(
        "/api/v1/counterfactuals/analyze",
        headers=headers,
        json={"payload": sample_payload},
    )
    assert prod_cf.status_code == 200
    assert prod_cf.json()["is_counterfactual"] is True
    assert prod_cf.json()["counterfactual_status"] == "model_not_trained"
    assert prod_cf.json()["scenarios"][0]["recommended_action"] is None

    # 2. Mock mode simulates custom + stored prediction counterfactuals cleanly
    high_risk = copy.deepcopy(sample_payload)
    high_risk["return_request"]["evidence_photos_count"] = 0
    high_risk["customer"]["prior_abusive_flags"] = 2
    high_risk["customer"]["returns_last_30d"] = 3
    high_risk["customer"]["returns_last_90d"] = 3
    high_risk["customer"]["total_returns_count"] = 4

    pred_resp = mock_client.post("/api/v1/predictions/analyze", headers=headers, json=high_risk)
    pred_id = pred_resp.json()["prediction_id"]
    baseline_abuse = pred_resp.json()["class_probabilities"]["abusive"]

    cf_resp = mock_client.post(
        "/api/v1/counterfactuals/analyze",
        headers=headers,
        json={
            "prediction_id": pred_id,
            "scenarios": [
                {
                    "scenario_name": "add_photos_and_clear_flags",
                    "modifications": {
                        "evidence_photos_count": 3,
                        "prior_abusive_flags": 0,
                    },
                }
            ],
        },
    )
    assert cf_resp.status_code == 200
    cf_data = cf_resp.json()
    assert cf_data["is_counterfactual"] is True
    assert "never be treated as actual evidence" in cf_data["hypothetical_disclaimer"].lower()
    sc = cf_data["scenarios"][0]
    assert sc["abusive_probability_delta"] < 0
    assert sc["class_probabilities"]["abusive"] < baseline_abuse
    assert "prior_abusive_flags" in cf_data["influential_factors"]

"""Tests for Counterfactual Return Investigation."""

import copy
from typing import Any

from fastapi.testclient import TestClient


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

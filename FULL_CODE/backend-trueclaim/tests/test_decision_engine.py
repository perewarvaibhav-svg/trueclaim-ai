"""Tests for the cost-sensitive expected-cost minimisation decision engine."""

from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from app.core.config import BASE_DIR, Settings
from app.core.constants import DecisionAction, PredictionStatus
from app.core.exceptions import ConfigurationError
from app.decision_engine.engine import CostSensitiveDecisionEngine
from app.schemas.common import ClassProbabilities


def test_expected_cost_calculation_and_action_selection() -> None:
    settings = Settings(cost_matrix_path=BASE_DIR / "configs" / "cost_matrix.json")
    engine = CostSensitiveDecisionEngine(settings)

    # High genuine_fit probability -> auto_approve is cheapest (EC ~= 8.92)
    genuine_probs = ClassProbabilities(
        abusive=0.02,
        genuine_quality=0.08,
        genuine_fit=0.85,
        genuine_wrong_item=0.05,
    )
    res_genuine = engine.evaluate(
        genuine_probs, prediction_status=PredictionStatus.TRAINED, confidence=0.85
    )
    assert res_genuine.recommended_action == DecisionAction.AUTO_APPROVE
    assert res_genuine.human_review_required is False
    expected_auto = 0.02 * 120.0 + 0.08 * 10.0 + 0.85 * 8.0 + 0.05 * 12.0
    assert res_genuine.expected_cost == pytest.approx(expected_auto, abs=1e-3)

    # High abusive probability -> escalate is cheapest (EC ~= 22.90) and preserves human review
    abuse_probs = ClassProbabilities(
        abusive=0.90,
        genuine_quality=0.05,
        genuine_fit=0.03,
        genuine_wrong_item=0.02,
    )
    res_abuse = engine.evaluate(
        abuse_probs, prediction_status=PredictionStatus.TRAINED, confidence=0.90
    )
    assert res_abuse.recommended_action == DecisionAction.ESCALATE
    assert res_abuse.human_review_required is True
    expected_escalate = 0.90 * 18.0 + 0.05 * 65.0 + 0.03 * 70.0 + 0.02 * 60.0
    assert res_abuse.expected_cost == pytest.approx(expected_escalate, abs=1e-3)
    assert "never automatically rejects" in res_abuse.policy_note.lower()


def test_missing_cost_matrix_raises_configuration_error(tmp_path: Path) -> None:
    settings = Settings(cost_matrix_path=tmp_path / "nonexistent_cost_matrix.json")
    with pytest.raises(ConfigurationError):
        CostSensitiveDecisionEngine(settings)


def test_decision_evaluate_endpoint(mock_client: TestClient) -> None:
    resp = mock_client.post(
        "/api/v1/decisions/evaluate",
        json={
            "class_probabilities": {
                "abusive": 0.40,
                "genuine_quality": 0.30,
                "genuine_fit": 0.20,
                "genuine_wrong_item": 0.10,
            },
            "prediction_status": "trained",
            "confidence": 0.40,
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["recommended_action"] == "inspect"
    assert data["human_review_required"] is True

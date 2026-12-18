"""Tests for prediction pipeline: untrained mode, mock mode, batch, and trained CatBoost+SHAP."""

import copy
import json
from pathlib import Path
from typing import Any

from catboost import CatBoostClassifier
from fastapi.testclient import TestClient
import numpy as np
import pandas as pd

from app.api.dependencies import ServiceContainer
from app.core.config import BASE_DIR, Settings
from app.core.constants import RuntimeMode
from app.features.engineering import CATEGORICAL_FEATURES, FEATURE_COLUMNS
from app.main import create_app


def test_untrained_production_mode_never_fabricates_predictions(
    prod_untrained_client: TestClient, sample_payload: dict[str, Any]
) -> None:
    resp = prod_untrained_client.post("/api/v1/predictions/analyze", json=sample_payload)
    assert resp.status_code == 200
    data = resp.json()
    assert data["prediction_status"] == "model_not_trained"
    assert data["is_mock"] is False
    assert data["predicted_class"] is None
    assert data["class_probabilities"] is None
    assert data["confidence"] is None
    assert data["recommended_action"] is None
    assert data["expected_cost"] is None
    assert data["human_review_required"] is True
    assert data["nlp_findings"]["nlp_status"] == "model_not_loaded"
    assert data["shap_explanations"]["explanation_status"] == "model_not_trained"


def test_mock_development_mode_end_to_end_and_persistence(
    mock_client: TestClient, sample_payload: dict[str, Any]
) -> None:
    resp = mock_client.post("/api/v1/predictions/analyze", json=sample_payload)
    assert resp.status_code == 200
    data = resp.json()

    required_keys = {
        "prediction_id",
        "model_version",
        "prediction_status",
        "predicted_class",
        "class_probabilities",
        "confidence",
        "risk_indicators",
        "nlp_findings",
        "shap_explanations",
        "recommended_action",
        "expected_cost",
        "decision_engine_version",
        "human_review_required",
    }
    assert required_keys.issubset(data.keys())
    assert data["prediction_status"] == "mock_development"
    assert data["is_mock"] is True
    assert data["human_review_required"] is True

    probs = data["class_probabilities"]
    assert abs(sum(probs.values()) - 1.0) < 1e-4
    assert data["nlp_findings"]["nlp_status"] == "mock_development"
    assert data["shap_explanations"]["explanation_status"] == "mock_development"
    assert len(data["shap_explanations"]["top_features"]) > 0

    # Verify stored prediction can be retrieved via GET /api/v1/predictions/{id}
    get_resp = mock_client.get(f"/api/v1/predictions/{data['prediction_id']}")
    assert get_resp.status_code == 200
    assert get_resp.json()["prediction_id"] == data["prediction_id"]

    # Verify standalone explanation endpoint works with stored prediction_id
    exp_resp = mock_client.post(
        "/api/v1/explanations/generate",
        json={"prediction_id": data["prediction_id"]},
    )
    assert exp_resp.status_code == 200
    assert exp_resp.json()["explanations"]["explanation_status"] == "mock_development"


def test_batch_predictions_and_product_insights(
    mock_client: TestClient, sample_payload: dict[str, Any]
) -> None:
    item2 = copy.deepcopy(sample_payload)
    item2["return_request"]["return_id"] = "ret_test_002"
    item2["return_request"]["reason_code"] = "wrong_size"
    item2["return_request"]["reason_text"] = "Too small around shoulders."

    resp = mock_client.post(
        "/api/v1/predictions/batch",
        json={"items": [sample_payload, item2]},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["total_items"] == 2
    assert body["succeeded"] == 2
    assert body["failed"] == 0
    assert len(body["results"]) == 2

    # Product insights should aggregate the 2 analyzed returns for prod_test_001
    ins_resp = mock_client.get("/api/v1/products/prod_test_001/insights")
    assert ins_resp.status_code == 200
    insights = ins_resp.json()
    assert insights["insight_status"] == "computed"
    assert insights["total_analyzed_returns"] == 2

    # Unknown product returns explicit no_history without inventing metrics
    empty_resp = mock_client.get("/api/v1/products/prod_unknown_999/insights")
    assert empty_resp.status_code == 200
    assert empty_resp.json()["insight_status"] == "no_history"
    assert empty_resp.json()["total_analyzed_returns"] == 0


def test_real_catboost_and_shap_artifact_integration(
    tmp_path: Path, sample_payload: dict[str, Any]
) -> None:
    """Verify real CatBoost + SHAP TreeExplainer path using a test-scoped temporary model."""
    models_dir = tmp_path / "trained_models"
    models_dir.mkdir(parents=True, exist_ok=True)

    # Build minimal synthetic rows strictly inside tmp_path for CatBoost API verification
    rng = np.random.default_rng(42)
    classes = ["abusive", "genuine_quality", "genuine_fit", "genuine_wrong_item"]
    rows = []
    labels = []
    for i in range(24):
        row = {col: 0.0 for col in FEATURE_COLUMNS}
        for cat in CATEGORICAL_FEATURES:
            row[cat] = "test"
        row["days_since_delivery"] = float(rng.uniform(0, 30))
        row["item_price_inr"] = float(500 + 250 * (i % 4))
        rows.append(row)
        labels.append(classes[i % 4])

    df = pd.DataFrame(rows, columns=list(FEATURE_COLUMNS))
    for cat in CATEGORICAL_FEATURES:
        df[cat] = df[cat].astype(str)

    clf = CatBoostClassifier(iterations=6, depth=3, verbose=False, random_seed=42)
    clf.fit(df, labels, cat_features=list(CATEGORICAL_FEATURES))
    clf.save_model(str(models_dir / "catboost_return_classifier.cbm"))
    (models_dir / "model_metadata.json").write_text(
        json.dumps(
            {
                "model_version": "test-cbm-1.0.0",
                "feature_names": list(FEATURE_COLUMNS),
                "trained_at": "2026-12-02T00:00:00+00:00",
                "evaluation_metrics": {"macro_f1": 0.85},
            }
        ),
        encoding="utf-8",
    )

    cost_dest = tmp_path / "cost_matrix.json"
    cost_dest.write_text((BASE_DIR / "configs" / "cost_matrix.json").read_text(encoding="utf-8"), encoding="utf-8")

    settings = Settings(
        runtime_mode=RuntimeMode.PRODUCTION,
        environment="test",
        log_json=False,
        models_dir=models_dir,
        cost_matrix_path=cost_dest,
        nlp_local_files_only=True,
    )
    app = create_app(settings_override=settings)
    container = ServiceContainer(settings)
    from app.api.dependencies import get_container

    app.dependency_overrides[get_container] = lambda: container
    client = TestClient(app)

    info_resp = client.get("/api/v1/model/info")
    assert info_resp.status_code == 200
    assert info_resp.json()["is_trained"] is True
    assert info_resp.json()["model_version"] == "test-cbm-1.0.0"

    pred_resp = client.post("/api/v1/predictions/analyze", json=sample_payload)
    assert pred_resp.status_code == 200
    body = pred_resp.json()
    assert body["prediction_status"] == "trained"
    assert body["is_mock"] is False
    assert body["shap_explanations"]["explanation_status"] == "shap_computed"
    assert body["shap_explanations"]["is_mock"] is False
    assert len(body["shap_explanations"]["top_features"]) > 0

"""Integration tests for the trained R2 model artifacts, workspace endpoints, and submission files."""

from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys

from fastapi.testclient import TestClient
import pytest

from app.core.config import BASE_DIR
from app.main import create_app


MODELS_DIR = BASE_DIR / "models"
SUBMISSION_DIR = BASE_DIR.parent.parent / "submission"
FULL_CODE_DIR = BASE_DIR.parent


@pytest.mark.skipif(
    not (MODELS_DIR / "catboost_return_classifier.cbm").exists(),
    reason="Trained R2 model artifacts not present in models/.",
)
def test_trained_r2_model_prediction_and_workspace_endpoints() -> None:
    app = create_app()
    client = TestClient(app)

    info = client.get("/api/v1/model/info")
    assert info.status_code == 200
    info_json = info.json()
    assert info_json["is_trained"] is True
    assert info_json["model_status"] == "trained"
    assert info_json["evaluation_metrics"] is not None

    # Test Hinglish live prediction through full CatBoost + TF-IDF + SHAP pipeline
    now = datetime(2026, 8, 15, 12, 0, 0, tzinfo=timezone.utc)
    payload = {
        "return_request": {
            "return_id": "RET-TEST-HINGLISH",
            "reason_code": "general_return",
            "reason_text": "size bahut chhota hai, exchange kar do L mein",
            "requested_at": now.isoformat(),
            "requested_refund_amount": 1349.0,
            "fulfilment_centre": "FC-DEL-1",
            "days_since_delivery": 3,
        },
        "customer": {
            "customer_id": "CUS-TEST-01",
            "account_created_at": (now - timedelta(days=300)).isoformat(),
            "total_orders_count": 8,
            "total_returns_count": 1,
            "returns_last_30d": 0,
            "returns_last_90d": 1,
            "lifetime_spend": 8500.0,
            "lifetime_refund_amount": 1200.0,
            "country_code": "IN",
            "city_tier": "2",
        },
        "order": {
            "order_id": "ORD-TEST-01",
            "order_placed_at": (now - timedelta(days=7)).isoformat(),
            "delivered_at": (now - timedelta(days=3)).isoformat(),
            "total_amount": 1349.0,
            "currency": "INR",
            "payment_method": "upi",
            "items_in_order": 1,
            "delivery_days": 4,
            "discount_pct": 15.0,
        },
        "order_item": {
            "order_item_id": "ITEM-TEST-01",
            "quantity_ordered": 1,
            "quantity_returned": 1,
            "unit_price": 1349.0,
            "size_ordered": "M",
        },
        "product": {
            "product_id": "PRD-YIME3XJ6",
            "sku": "PRD-YIME3XJ6",
            "category": "Women Ethnic",
            "subcategory": "kurta",
        },
    }
    pred_resp = client.post(
        "/api/v1/predictions/analyze",
        headers={"X-Organization-ID": "org_saffron_retail"},
        json=payload,
    )
    assert pred_resp.status_code == 200
    pred_data = pred_resp.json()
    assert pred_data["prediction_status"] == "trained"
    assert pred_data["is_mock"] is False
    assert pred_data["predicted_class"] == "genuine_fit"
    assert pred_data["nlp_findings"]["nlp_status"] == "loaded"
    assert pred_data["shap_explanations"]["explanation_status"] == "shap_computed"
    assert len(pred_data["shap_explanations"]["top_features"]) > 0

    # Workspace overview & cases & live SHAP detail
    ov = client.get("/api/v1/workspace/overview")
    assert ov.status_code == 200
    assert ov.json()["total_test_scored"] == 16932

    cases = client.get("/api/v1/workspace/cases?limit=5")
    assert cases.status_code == 200
    assert cases.json()["total"] == 16932
    first_id = cases.json()["cases"][0]["return_id"]

    detail = client.get(f"/api/v1/workspace/cases/{first_id}")
    assert detail.status_code == 200
    assert detail.json()["shap_abusive"]["explanation_status"] == "shap_computed"

    # Products, copilot, audit
    prods = client.get("/api/v1/workspace/products")
    assert prods.status_code == 200
    assert len(prods.json()["size_chart_top5"]) == 5

    copilot = client.post(
        "/api/v1/workspace/copilot",
        headers={"X-Organization-ID": "org_saffron_retail"},
        json={"question": f"Explain {first_id}"},
    )
    assert copilot.status_code == 200
    assert first_id in copilot.json()["answer"]


@pytest.mark.skipif(
    not (SUBMISSION_DIR / "R2_predictions.csv").exists(),
    reason="R2 submission files not generated yet.",
)
def test_submission_files_match_official_r2_scorer_contract() -> None:
    if str(FULL_CODE_DIR) not in sys.path:
        sys.path.insert(0, str(FULL_CODE_DIR))
    import evaluate  # type: ignore

    preds, warnings = evaluate.load_predictions(SUBMISSION_DIR / "R2_predictions.csv")
    sc = evaluate.load_size_chart(
        SUBMISSION_DIR / "R2_size_chart_top5.csv", "size-chart submission"
    )
    assert len(preds) == 16932
    assert not warnings
    assert sc is not None and len(sc) == 5

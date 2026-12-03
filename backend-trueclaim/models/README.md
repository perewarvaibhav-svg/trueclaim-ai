# TrueClaim Model Artifacts Directory

This directory holds trained ML artifacts once an offline training & evaluation pipeline has been executed on verified retailer data.

Expected artifacts:
- `catboost_return_classifier.cbm` — Trained 4-class `CatBoostClassifier` (`abusive`, `genuine_quality`, `genuine_fit`, `genuine_wrong_item`).
- `model_metadata.json` — Artifact metadata (`model_version`, `feature_names`, `trained_at`, and verified `evaluation_metrics`).
- `probability_calibrator.joblib` — Optional fitted scikit-learn probability calibrator.

**Important:** No fabricated or placeholder `.cbm` weights are shipped here. When these files are absent:
- `GET /api/v1/model/info` reports `model_status: "model_not_trained"` and `evaluation_metrics: null`.
- In `production` mode, predictions return `prediction_status: "model_not_trained"` with `human_review_required: true`.
- In `mock_development` mode (`TRUECLAIM_RUNTIME_MODE=mock_development`), predictions return `prediction_status: "mock_development"` for API integration testing.

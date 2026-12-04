# TrueClaim — AI / ML Training Roadmap & Dataset Requirements

> **Audit Scope & Grounding:** Derived from inspecting `app/ml/*`, `app/nlp/analyzer.py`, `app/features/*`, `app/explainability/shap_explainer.py`, `app/decision_engine/engine.py`, `app/agents/investigation_agent.py`, `configs/cost_matrix.json`, and `models/README.md`. Currently `models/` contains **no trained weights** (`.cbm`, `.joblib`, or Hugging Face checkpoints).

---

## Part 1: Model-by-Model Training & Architecture Audit

| # | Module / Model | Training Need | Current Implementation Status |
| :--- | :--- | :--- | :--- |
| 1 | CatBoost 4-Class Classifier | **Training from scratch** | Implemented (`CatBoostReturnClassifier`); returns `model_not_trained` in `production`, deterministic heuristic in `mock_development` |
| 2 | NLP Return-Reason Analyzer | **Fine-tuning** (on pretrained `xlm-roberta-base`) | Implemented (`MultilingualReturnNLPAnalyzer`); returns `model_not_loaded` metadata in `production`, lexicon heuristic in `mock_development` |
| 3 | Probability Calibration | **Calibration (fit on holdout)** | Implemented (`ProbabilityCalibratorAndRiskFuser` + weighted risk fusion); identity normalization when `probability_calibrator.joblib` is absent |
| 4 | Behavioural Intelligence | **No training** (rule/ratio engine) | Implemented (`CustomerBehaviouralAnalyzer`); fully operational deterministic signals & soft priors |
| 5 | Product Review Intelligence | **No training** (aggregation analytics) | Implemented (`ProductInsightsAnalyzer`); operational on persisted prediction history (`no_history` when empty) |
| 6 | SHAP Explainability | **No separate training** (uses trained CatBoost) | Implemented (`ReturnShapExplainer` via `shap.TreeExplainer`); requires trained `.cbm` in `production` |
| 7 | Investigation LLM Agent | **No training** (external LLM API + prompt/tools) | Implemented (`ReturnInvestigationAgent` via `ExternalLLMClient`); requires `TRUECLAIM_LLM_API_KEY` for live synthesis |
| 8 | Fairness & False-Positive Intelligence | **No training** (monitoring analytics) | Implemented (`FairnessIntelligenceAnalyzer`); operational once `fairness_outcomes` are recorded |
| 9 | Counterfactual Return Investigation | **No separate training** (reuses pipeline) | Implemented (`CounterfactualAnalyzer`); quality depends directly on trained CatBoost + calibrated NLP |
| 10 | Adaptive Evidence Collection | **No training** (policy/rule engine) | Implemented (`AdaptiveEvidenceEngine`); operational deterministic recommendations & workflow tasks |

---

### 1. CatBoost Four-Class Classifier (`app/ml/classifier.py`)
- **Current status**: Inference loader & schema alignment complete; **untrained** (`models/catboost_return_classifier.cbm` missing).
- **Exact architecture**: `catboost.CatBoostClassifier` (`loss_function="MultiClass"`) predicting `["abusive", "genuine_quality", "genuine_fit", "genuine_wrong_item"]`.
- **Exact features & input schema** (`FEATURE_COLUMNS` in `app/features/engineering.py`, 44 total features):
  - **37 Numeric/Binary**: `requested_refund_amount`, `order_total_amount`, `unit_price`, `quantity_ordered`, `quantity_returned`, `quantity_return_ratio`, `refund_to_order_ratio`, `refund_to_item_value_ratio`, `order_discount_share`, `evidence_photos_count`, `days_since_order`, `hours_since_delivery`, `account_age_days`, `total_orders_count`, `total_returns_count`, `returns_last_30d`, `returns_last_90d`, `customer_return_rate`, `refund_to_spend_ratio`, `recent_30d_velocity_ratio`, `prior_abusive_flags`, `chargeback_count`, `behavioural_risk_score`, `product_historical_return_rate`, `product_historical_defect_rate`, `product_historical_fit_issue_rate`, `nlp_text_length`, `nlp_word_count`, `nlp_risk_score`, `is_first_order`, `is_final_sale`, `was_gift`, `is_high_value_item`, `fragile`, `verified_email`, `express_shipping`, `cross_border_order`.
  - **7 Categorical**: `reason_code`, `return_channel`, `claimed_condition`, `refund_method`, `payment_method`, `product_category`, `currency`.
- **Required dataset & labels**: Historical return records mapped to the 5-entity `ReturnAnalysisPayload` with verified 4-class labels (`abusive`, `genuine_quality`, `genuine_fit`, `genuine_wrong_item`).
- **Training procedure**:
  1. Generate engineered `DataFrame` via `ReturnPreprocessor` -> `CustomerBehaviouralAnalyzer` -> `MultilingualReturnNLPAnalyzer` (using out-of-fold NLP predictions to prevent leakage!) -> `StructuredFeatureEngineer`.
  2. Train `CatBoostClassifier` with `cat_features=list(CATEGORICAL_FEATURES)`, class weights (`auto_class_weights="Balanced"` or cost-aware weights), and early stopping on time-ordered validation split.
  3. Export `.cbm` and `model_metadata.json` (`model_version`, `feature_names`, `trained_at`, `evaluation_metrics`).
- **Evaluation metrics**: Macro-F1, per-class Precision/Recall/F1 (especially `abusive` recall & false-positive rate on genuine returns), multi-class LogLoss, ECE (Expected Calibration Error), and simulated Expected Cost using `configs/cost_matrix.json`.
- **Artifact format & expected path**:
  - `models/catboost_return_classifier.cbm`
  - `models/model_metadata.json`
- **Integration changes required**: None in inference code (`CatBoostReturnClassifier` loads both automatically). Create an offline `scripts/train_catboost.py` pipeline (not yet present).
- **External dependencies**: `catboost`, `pandas`, `numpy`, `scikit-learn`.
- **Real labelled data required?**: **Yes** for production accuracy; synthetic data may only validate pipeline mechanics.

---

### 2. NLP Return-Reason Analyzer (`app/nlp/analyzer.py`)
- **Current status**: `transformers` `AutoTokenizer` + `AutoModelForSequenceClassification` loader implemented; **no fine-tuned checkpoint exists**.
- **Exact architecture**: Base model `xlm-roberta-base` (configured via `TRUECLAIM_NLP_MODEL_NAME`) with a 4-class classification head (`id2label` / `label2id` mapped to `abusive`, `genuine_quality`, `genuine_fit`, `genuine_wrong_item`), `max_length=256`.
- **Input schema**: `record.reason_text_clean` (free-text return explanation).
- **Fine-tuning procedure**:
  1. Fine-tune `xlm-roberta-base` (`AutoModelForSequenceClassification.from_pretrained("xlm-roberta-base", num_labels=4, id2label=..., label2id=...)`) on multilingual return comments (`en`, `es`, `de`, `fr`, etc.).
  2. Save tokenizer + model weights locally (`save_pretrained`).
- **Evaluation metrics**: Macro-F1, per-language F1, LogLoss.
- **Artifact format & expected path**: Hugging Face checkpoint directory (e.g., `models/nlp_xlmr_returns/` with `config.json`, `model.safetensors`, tokenizer files) pointed to by `TRUECLAIM_NLP_LOCAL_MODEL_PATH`.
- **Integration changes required**:
  - Add `torch` to `requirements.txt` (needed by `transformers` at runtime).
  - Pass `device=0 if settings.nlp_device == "cuda" else -1` in `app/nlp/analyzer.py` (currently `nlp_device` in `Settings` is unused).
  - Verify `_map_hf_scores_to_classes` matches the fine-tuned `id2label` exact lowercase class strings.
- **External dependencies**: `transformers`, `torch`, `sentencepiece` / `tokenizers`.
- **Real labelled data required?**: **Yes** — `xlm-roberta-base` has an untrained random classification head out of the box.

---

### 3. Probability Calibration & Risk Fusion (`app/ml/calibration.py`)
- **Current status**: Loader and weighted fusion (`0.70 * ML + 0.15 * NLP + 0.15 * behavioural`) implemented; no fitted calibrator exists.
- **Exact architecture**: Scikit-learn compatible multi-class calibrator implementing `.predict_proba(X)` accepting shape `(n, 4)` (e.g., `CalibratedClassifierCV` / logistic temperature scaler / Dirichlet or per-class `IsotonicRegression` wrapper).
- **Training/calibration procedure**: Fit on **out-of-sample validation probabilities** (never the training set!) from the trained CatBoost model so probabilities reflect true empirical frequencies for `EC(action)` calculation.
- **Evaluation metrics**: Brier Score, Multi-class LogLoss, Expected Calibration Error (ECE), reliability diagrams.
- **Artifact format & expected path**: `models/probability_calibrator.joblib`.
- **Integration changes required**: Verify `calibrator.predict_proba` accepts raw `(1, 4)` CatBoost class probability vector matching `RETURN_CLASSES` order.
- **Real labelled data required?**: **Yes** (validation split of real labelled returns).

---

### 4–10. Remaining Modules (No Separate Training Required)
- **4. Behavioural Intelligence (`app/features/behavioural.py`)**: Deterministic ratios & thresholds (`prior_abusive_flags`, `chargeback_count`, `customer_return_rate >= 0.50`, `returns_last_30d >= 3`). *Config tuning*: validate thresholds against retailer norms post-launch.
- **5. Product Review Intelligence (`app/ml/product_insights.py`)**: Aggregates persisted `return_predictions` by `product_id`. *Enhancement*: once retailer product review text (star ratings / reviews) is integrated, an optional review-sentiment sub-module can be added; currently operates purely on analyzed return history.
- **6. SHAP (`app/explainability/shap_explainer.py`)**: Uses `shap.TreeExplainer` directly on loaded `CatBoostReturnClassifier`. No separate training; **requires trained `.cbm`**.
- **7. Investigation LLM Agent (`app/agents/investigation_agent.py`)**: Uses external LLM API (`TRUECLAIM_LLM_API_KEY`) + 5 internal tools. No model training; prompt engineering and tool-schema tuning only.
- **8. Fairness (`app/ml/fairness.py`)**: Computes FPR, precision, recall, and segment disparity from `fairness_outcomes`. Requires ongoing human-review outcome feedback (`POST /api/v1/fairness/outcomes`).
- **9. Counterfactual Analysis (`app/ml/counterfactual.py`)**: Reuses the live inference & decision pipeline on modified inputs. Requires trained CatBoost + NLP for realistic sensitivity estimates in `production`.
- **10. Adaptive Evidence (`app/ml/adaptive_evidence.py`)**: Deterministic policy rules driven by `reason_code`, `claimed_condition`, `evidence_photos_count`, `fragile`, `is_high_value_item`, `abusive` probability, and investigation gaps.

---

## Part 2: Dataset Requirements

- **Required Training Data**: Joined historical records containing all 5 entities (`return_request`, `customer`, `order`, `order_item`, `product`) at the exact point in time the return was requested, paired with a verified resolution outcome.
- **Label Definitions**:
  - `abusive`: Confirmed policy abuse (e.g., wardrobing/used return claimed unused, empty-box/weight-mismatch fraud, serial-swap, false non-receipt with carrier POD). *Must be confirmed via warehouse inspection or chargeback/dispute evidence, never from an unverified risk score.*
  - `genuine_quality`: Verified manufacturing defect, seam/material failure, or transit damage.
  - `genuine_fit`: Legitimate sizing, cut, or comfort mismatch.
  - `genuine_wrong_item`: Confirmed warehouse fulfillment error (wrong SKU/size/color shipped) or missing component.
- **Minimum Dataset & Class Distribution Considerations**:
  - Cannot fabricate a threshold that guarantees accuracy; however, gradient-boosted trees (`CatBoost`) with 44 features and 4 imbalanced classes typically require substantial labelled coverage across all 4 classes (especially the minority `abusive` and `genuine_wrong_item` classes) plus diverse multilingual text samples for `xlm-roberta-base` fine-tuning.
  - Expect severe class imbalance (`abusive` and `genuine_wrong_item` are typically much rarer than `genuine_fit` / `genuine_quality`). Use stratified / cost-weighted sampling rather than naive oversampling that distorts calibrated probabilities.
- **Data Quality Requirements**:
  - Exact UTC timestamps (`account_created_at <= order_placed_at <= delivered_at`, `order_placed_at <= requested_at`).
  - Point-in-time historical snapshots for customer counters (`total_orders_count`, `total_returns_count`, `returns_last_30d`, `lifetime_spend`) **as of `requested_at`**, NOT current-day totals.
  - Consistent `currency` normalization or currency-aware cost features.
- **Data Sources**:
  - Connected merchant stores (Shopify / WooCommerce / Amazon SP-API via `sync_jobs` + warehouse inspection outcomes via `evidence_records`).
  - Human analyst resolutions logged in `fairness_outcomes` and `decision_audit_history`.
- **Synthetic Data Limitations**:
  - Synthetic datasets are valuable for schema validation, pipeline smoke tests, CI tests, and API integration testing (`mock_development`).
  - Synthetic data **cannot** capture real merchant fraud patterns, regional carrier behavior, or true multilingual slang, and must NEVER be used to claim production model accuracy.
- **Privacy & Anonymisation**:
  - Strip PII (names, emails, street addresses, phone numbers, IP addresses) before creating ML training datasets; use hashed/surrogate IDs (`customer_id`, `order_id`).
  - Respect **Amazon SP-API RDT/PII restrictions** (`BuyerInfo` may be masked; do not impute cross-seller metrics).
  - Never send unredacted payment/PII fields to external LLM APIs if prohibited by merchant DPA.
- **Data Leakage Prevention**:
  - Exclude post-return outcomes (`refund_status`, warehouse inspection notes, chargeback outcomes created *after* `requested_at`) from input features.
  - Compute `product_historical_*_rate` and `customer_return_rate` strictly using events strictly prior to `requested_at`.
  - Generate NLP out-of-fold (OOF) predictions when feeding `nlp_risk_score` into CatBoost training so CatBoost does not overfit to in-sample NLP memorization.
- **Train / Validation / Test Splitting**:
  - **Temporal (time-based) split** (e.g., oldest 70% train, middle 15% validation/calibration, most recent 15% holdout test) to prevent future-leakage and measure real temporal drift.
  - Group by `customer_id` or `order_id` where possible across splits to avoid memorization of repeat customers across train and test.

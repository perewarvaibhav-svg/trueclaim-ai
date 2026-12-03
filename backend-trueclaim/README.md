# TrueClaim — Core AI Backend & E-commerce Integration Layer

TrueClaim is an AI-powered e-commerce returns intelligence backend built with **FastAPI**, **Pydantic v2**, **CatBoost**, **Scikit-learn**, **SHAP**, and **Hugging Face Transformers**.

> **Honesty & Safety Guarantees:**
> - **No fabricated ML metrics or predictions:** When trained `.cbm` model artifacts do not exist in `models/`, `GET /api/v1/model/info` reports `model_status: "model_not_trained"` with `evaluation_metrics: null`, and `POST /api/v1/predictions/analyze` returns `prediction_status: "model_not_trained"` unless `TRUECLAIM_RUNTIME_MODE=mock_development` is explicitly enabled for API integration testing.
> - **No automated rejections:** Predictions are probabilistic risk indicators, not proof of abuse. The decision engine only selects `auto_approve`, `inspect`, or `escalate` and preserves human review.
> - **Cost matrix loaded from config:** Expected-cost minimisation loads costs strictly from `configs/cost_matrix.json`.

---

## Architecture Overview

```text
app/
├── api/
│   ├── dependencies.py         # Service container & X-Organization-ID enforcement
│   ├── middleware.py           # Request ID propagation, structured JSON logs, CORS
│   └── routes/                 # FastAPI endpoints (health, model, predictions, decisions, explanations, products, integrations)
├── core/                       # Settings, constants, exceptions, structured logging
├── db/                         # Persistence models (return_predictions, platform_connections, sync_jobs, webhook_events, audit_logs)
├── decision_engine/            # Module 9: Expected-cost minimisation (auto_approve / inspect / escalate)
├── explainability/             # Module 8: SHAP TreeExplainer attributions
├── features/                   # Modules 1, 2, 5: Preprocessing, structured engineering, behavioural analysis
├── integrations/               # Modular E-commerce Integration Layer (Shopify, WooCommerce, Amazon SP-API, Fernet encryption)
├── ml/                         # Modules 3, 6, 7: CatBoost classifier, probability calibration/fusion, product insights
├── nlp/                        # Module 4: Multilingual Hugging Face Transformers analyzer
├── schemas/                    # Pydantic v2 request/response contracts
├── services/                   # Orchestration & configurable memory/Supabase persistence
└── utils/                      # ID generation & numpy serialization helpers
configs/
├── cost_matrix.json            # Retailer cost matrix configuration
└── supabase_schema.sql         # PostgreSQL DDL for Supabase
models/                         # Trained model artifacts (.cbm, .joblib, model_metadata.json)
examples/                       # Sample request/response JSON & curl usage
tests/                          # Comprehensive Pytest suite
```

---

## Setup & Running Locally

### 1. Create a virtual environment & install dependencies

**Windows (PowerShell):**
```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

**macOS / Linux:**
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 2. Configure environment variables

```bash
cp .env.example .env
```

Key environment variables:
- `TRUECLAIM_RUNTIME_MODE`: `production` (strict; returns `model_not_trained` if artifacts are missing) or `mock_development` (explicitly labelled mock outputs & mock platform adapters for API integration testing).
- `TRUECLAIM_CREDENTIAL_ENCRYPTION_KEY`: Fernet key for encrypting platform OAuth tokens at rest.
- `TRUECLAIM_PERSISTENCE_BACKEND`: `memory` (default) or `supabase` (requires `TRUECLAIM_SUPABASE_URL` and `TRUECLAIM_SUPABASE_SERVICE_ROLE_KEY`).
- `TRUECLAIM_CORS_ORIGINS`: Comma-separated list or JSON array of allowed origins (e.g., Next.js frontend).

### 3. Run the FastAPI server

```bash
uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
```

Interactive OpenAPI docs: `http://localhost:8000/docs`

### 4. Run the test suite

```bash
pytest -v
```

---

## API Endpoints

### Core AI Endpoints
- `GET /health` — Service health, model/NLP/cost-matrix status, persistence mode
- `GET /api/v1/model/info` — Artifact status, classes, features, verified evaluation metrics (`null` if untrained)
- `POST /api/v1/predictions/analyze` — End-to-end analysis (`return_request`, `customer`, `order`, `order_item`, `product`)
- `POST /api/v1/predictions/batch` — Batch return analysis with per-item isolation
- `GET /api/v1/predictions/{prediction_id}` — Fetch stored prediction
- `POST /api/v1/decisions/evaluate` — Standalone expected-cost minimisation
- `POST /api/v1/explanations/generate` — Standalone SHAP explanation generation
- `GET /api/v1/products/{product_id}/insights` — Product-level return insights aggregated from historical predictions

### E-commerce Integration Layer Endpoints
- `GET /api/v1/integrations` — Supported platforms (Shopify, WooCommerce, Amazon SP-API) & capabilities
- `POST /api/v1/integrations/{platform}/connect` — Initiate OAuth flow (`X-Organization-ID` required)
- `GET /api/v1/integrations/{platform}/callback` — OAuth callback, code exchange, encrypted credential storage
- `GET /api/v1/integrations/connections` — List organization connections (tokens never exposed)
- `DELETE /api/v1/integrations/connections/{id}` — Disconnect & purge credentials
- `POST /api/v1/integrations/{id}/sync` — Paginated sync, schema normalization, optional AI analysis
- `GET /api/v1/integrations/{id}/status` — Connection health & sync job history
- `POST /api/v1/integrations/{platform}/webhooks` — HMAC-verified, idempotent webhook ingestion
- `GET /api/v1/integrations/n8n/contracts` — n8n contracts (sync, webhooks, investigations, adaptive evidence, escalation, dossiers)

### Investigation, Evidence, Dossier, Fairness & Counterfactual Endpoints
- `POST /api/v1/investigations` — Launch Automated Return Investigation Agent & generate report
- `GET /api/v1/investigations` — List organization investigations
- `GET /api/v1/investigations/{investigation_id}` — Get investigation state, tool trace, and latest report
- `PATCH /api/v1/investigations/{investigation_id}/review` — Record human reviewer update/decision
- `POST /api/v1/evidence` — Append timestamped evidence item to chain of custody
- `GET /api/v1/evidence/{return_id}` — Retrieve chronological evidence chain & adaptive requests
- `POST /api/v1/evidence/{evidence_id}/inspect` — Record inspection outcome on evidence record
- `POST /api/v1/evidence/recommendations` — Compute adaptive evidence requirements & workflow tasks
- `POST /api/v1/dossiers/generate` — Compile checksummed Dispute Dossier
- `GET /api/v1/dossiers/{dossier_id}` — Retrieve Dispute Dossier by ID
- `POST /api/v1/fairness/outcomes` — Record verified human-review outcome for false-positive tracking
- `GET /api/v1/fairness/report` — Compute false-positive rate, misflagged genuine cases & segmented fairness metrics
- `POST /api/v1/counterfactuals/analyze` — Run hypothetical counterfactual scenarios (`is_counterfactual=true`)

---

## External Credentials & Platform Approval Requirements

To move from mock/development adapters to live merchant stores and live LLM investigations, the following external credentials and approvals are required:
1. **Shopify**: Shopify Partner App (`TRUECLAIM_SHOPIFY_CLIENT_ID`, `TRUECLAIM_SHOPIFY_CLIENT_SECRET`, `TRUECLAIM_SHOPIFY_WEBHOOK_SECRET`) + Shopify approval for Protected Customer Data scopes (`read_orders`, `read_customers`).
2. **WooCommerce**: Store HTTPS endpoint + WooCommerce REST API v3 application authorization (`TRUECLAIM_WOOCOMMERCE_CLIENT_KEY`, `TRUECLAIM_WOOCOMMERCE_CLIENT_SECRET`, `TRUECLAIM_WOOCOMMERCE_WEBHOOK_SECRET`).
3. **Amazon SP-API**: Amazon Seller Central Developer registration, LWA app (`TRUECLAIM_AMAZON_LWA_CLIENT_ID`, `TRUECLAIM_AMAZON_LWA_CLIENT_SECRET`, `TRUECLAIM_AMAZON_APP_ID`), and **Restricted Data Token (RDT) / PII Role approval** if buyer PII is required (Amazon restricts buyer PII and cross-seller customer history by default).
4. **Supabase, Auth & RLS**: `TRUECLAIM_CREDENTIAL_ENCRYPTION_KEY`, `TRUECLAIM_SUPABASE_URL`, `TRUECLAIM_SUPABASE_SERVICE_ROLE_KEY`, `TRUECLAIM_SUPABASE_JWT_SECRET`, `TRUECLAIM_REQUIRE_VERIFIED_AUTH=true`, and applying `configs/supabase_schema.sql` (or `configs/migrations/002_investigation_evidence_fairness_rls.sql` on existing DBs).
5. **External LLM API**: Set `TRUECLAIM_LLM_PROVIDER` (`openai` | `anthropic` | `gemini` | `openai_compatible`), `TRUECLAIM_LLM_API_KEY`, and `TRUECLAIM_LLM_MODEL` for live Automated Return Investigation Agent synthesis.

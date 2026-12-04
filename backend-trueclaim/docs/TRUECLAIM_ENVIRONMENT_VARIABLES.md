# TrueClaim — Complete Environment Variable Audit

> **Audit Scope:** Audited `app/core/config.py` (`Settings` with `env_prefix="TRUECLAIM_"`), `.env.example`, all `app/` modules, and `frontend-trueclaim/src/` + `next.config.ts`. No `.env` file with live secrets exists in the repository.

---

## 1. Backend Environment Variables (`TRUECLAIM_*`)

| VARIABLE | SERVICE | PURPOSE | REQUIRED / OPTIONAL | WHERE TO OBTAIN | USED BY |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `TRUECLAIM_APP_NAME` | FastAPI | OpenAPI & health service name | Optional (default: `TrueClaim Core AI Backend`) | User defined | `app/core/config.py`, `app/main.py`, `app/api/routes/health.py` |
| `TRUECLAIM_APP_VERSION` | FastAPI | API version string | Optional (default: `0.1.0`) | User defined | `app/core/config.py`, `app/main.py`, `app/api/routes/health.py` |
| `TRUECLAIM_API_V1_PREFIX` | FastAPI | Versioned route prefix | Optional (default: `/api/v1`) | User defined | `app/core/config.py`, `app/main.py` |
| `TRUECLAIM_ENVIRONMENT` | FastAPI | Environment tag (`development` / `production` / `test`); enforces encryption key in prod | Required in prod | User defined | `app/core/config.py`, `app/integrations/security.py`, `app/api/routes/health.py` |
| `TRUECLAIM_RUNTIME_MODE` | Core AI & Integrations | `production` (strict) vs `mock_development` (mock outputs/adapters) | **Required** | User defined | `app/core/config.py`, `classifier.py`, `analyzer.py`, `shap_explainer.py`, adapters, `investigation_agent.py` |
| `TRUECLAIM_LOG_LEVEL` | Logging | Log verbosity (`INFO`, `DEBUG`, `WARNING`) | Optional (default: `INFO`) | User defined | `app/main.py`, `app/core/logging.py` |
| `TRUECLAIM_LOG_JSON` | Logging | Emit structured JSON logs | Optional (default: `true`) | User defined | `app/main.py`, `app/core/logging.py` |
| `TRUECLAIM_HOST` | Server | Intended bind host for Uvicorn | Optional (default: `0.0.0.0`) | User defined | Defined in `Settings` / `.env.example` (passed to CLI `uvicorn`, not read inside `app/`) |
| `TRUECLAIM_PORT` | Server | Intended bind port for Uvicorn | Optional (default: `8000`) | User defined | Defined in `Settings` / `.env.example` (passed to CLI `uvicorn`, not read inside `app/`) |
| `TRUECLAIM_CORS_ORIGINS` | CORS | Allowed frontend origins (CSV or JSON array) | **Required in prod** | Deployed frontend domain(s) | `app/api/middleware.py` |
| `TRUECLAIM_CORS_ALLOW_CREDENTIALS` | CORS | Allow cookies/auth headers | Optional (default: `true`) | User defined | `app/api/middleware.py` |
| `TRUECLAIM_CORS_ALLOW_METHODS` | CORS | Allowed HTTP methods | Optional (default: `GET,POST,OPTIONS`) | User defined | `app/api/middleware.py` *(Note: `PATCH`/`DELETE` needed for review/connection delete from browser!)* |
| `TRUECLAIM_CORS_ALLOW_HEADERS` | CORS | Allowed HTTP headers | Optional (default: `*`) | User defined | `app/api/middleware.py` |
| `TRUECLAIM_MODELS_DIR` | ML Artifacts | Directory containing trained artifacts | Optional (default: `models`) | Local path / mounted volume | `app/core/config.py`, `classifier.py`, `calibration.py` |
| `TRUECLAIM_CATBOOST_MODEL_FILENAME` | CatBoost | Model filename | Optional (default: `catboost_return_classifier.cbm`) | Offline training export | `app/core/config.py`, `app/ml/classifier.py` |
| `TRUECLAIM_MODEL_METADATA_FILENAME` | CatBoost | Metadata JSON filename | Optional (default: `model_metadata.json`) | Offline training export | `app/core/config.py`, `app/ml/classifier.py` |
| `TRUECLAIM_CALIBRATOR_FILENAME` | Calibration | Joblib calibrator filename | Optional (default: `probability_calibrator.joblib`) | Offline calibration export | `app/core/config.py`, `app/ml/calibration.py` |
| `TRUECLAIM_MODEL_VERSION_FALLBACK` | Model Info | Fallback version string when untrained | Optional (default: `untrained-0.0.0`) | User defined | `app/ml/classifier.py` |
| `TRUECLAIM_NLP_MODEL_NAME` | Hugging Face | Model ID or display name | Optional (default: `xlm-roberta-base`) | Hugging Face Hub | `app/nlp/analyzer.py`, `app/api/routes/model.py` |
| `TRUECLAIM_NLP_LOCAL_MODEL_PATH` | Hugging Face | Local directory of fine-tuned HF model | Required for offline/prod NLP | Offline fine-tuning export | `app/nlp/analyzer.py` |
| `TRUECLAIM_NLP_LOCAL_FILES_ONLY` | Hugging Face | Disable Hub network downloads if `true` | Optional (default: `true`) | User defined | `app/nlp/analyzer.py` |
| `TRUECLAIM_NLP_MAX_LENGTH` | Hugging Face | Max tokenizer sequence length | Optional (default: `256`) | User defined | `app/nlp/analyzer.py` |
| `TRUECLAIM_NLP_DEVICE` | Hugging Face | Target device (`cpu` / `cuda`) | Optional (default: `cpu`) | Host hardware | Defined in `Settings` (**currently unused in `analyzer.py`**) |
| `TRUECLAIM_COST_MATRIX_PATH` | Decision Engine | Path to retailer cost matrix JSON/YAML | **Required** (default: `configs/cost_matrix.json`) | Retailer finance/ops config | `app/decision_engine/engine.py` |
| `TRUECLAIM_DECISION_ENGINE_VERSION` | Decision Engine | Version string in decision outputs | Optional (default: `1.0.0`) | User defined | `app/decision_engine/engine.py`, `model.py` |
| `TRUECLAIM_REQUIRE_HUMAN_REVIEW_ABOVE_ABUSE_PROB` | Decision Engine | Abuse probability threshold triggering human review | Optional (default: `0.25`) | Retailer risk policy | `app/decision_engine/engine.py` |
| `TRUECLAIM_REQUIRE_HUMAN_REVIEW_BELOW_CONFIDENCE` | Decision Engine | Confidence threshold triggering human review | Optional (default: `0.70`) | Retailer risk policy | `app/decision_engine/engine.py` |
| `TRUECLAIM_RISK_FUSION_ML_WEIGHT` | Risk Fusion | Weight for ML probabilities | Optional (default: `0.70`) | Calibration experiments | `app/ml/calibration.py` |
| `TRUECLAIM_RISK_FUSION_NLP_WEIGHT` | Risk Fusion | Weight for NLP signal scores | Optional (default: `0.15`) | Calibration experiments | `app/ml/calibration.py` |
| `TRUECLAIM_RISK_FUSION_BEHAVIOURAL_WEIGHT` | Risk Fusion | Weight for behavioural priors | Optional (default: `0.15`) | Calibration experiments | `app/ml/calibration.py` |
| `TRUECLAIM_MAX_BATCH_SIZE` | Predictions | Max items per `/predictions/batch` call | Optional (default: `100`) | User defined | `app/services/prediction_service.py` |
| `TRUECLAIM_PERSISTENCE_BACKEND` | Persistence | `memory` (dev) or `supabase` (prod) | **Required** | User defined | `app/services/persistence.py` |
| `TRUECLAIM_SUPABASE_URL` | Supabase | Project REST URL | **Required for `supabase` backend** | Supabase Dashboard -> Settings -> API | `app/services/persistence.py`, `app/core/config.py` |
| `TRUECLAIM_SUPABASE_SERVICE_ROLE_KEY` | Supabase | Backend privileged API key (secret!) | **Required for `supabase` backend** | Supabase Dashboard -> Settings -> API | `app/services/persistence.py`, `app/core/config.py` |
| `TRUECLAIM_SUPABASE_JWT_SECRET` | Supabase Auth | HS256 JWT signing secret | **Required for verified JWT auth** | Supabase Dashboard -> Settings -> API -> JWT Settings | `app/core/auth.py` |
| `TRUECLAIM_SUPABASE_JWT_AUDIENCE` | Supabase Auth | Expected `aud` claim | Optional (default: `authenticated`) | Supabase Auth config | `app/core/auth.py` |
| `TRUECLAIM_SUPABASE_SCHEMA` | Supabase | PostgreSQL schema | Optional (default: `public`) | Supabase DB | `app/services/persistence.py` |
| `TRUECLAIM_SUPABASE_PREDICTIONS_TABLE` | Supabase | Table name for predictions | Optional (default: `return_predictions`) | Supabase DB | `app/services/persistence.py` |
| `TRUECLAIM_SUPABASE_TIMEOUT_SECONDS` | Supabase | HTTP request timeout | Optional (default: `5.0`) | User defined | `app/services/persistence.py` |
| `TRUECLAIM_REQUIRE_VERIFIED_AUTH` | Security / Auth | Enforce Bearer JWT on protected routes | **Required `true` in prod** | User defined | `app/core/auth.py`, `app/api/dependencies.py` |
| `TRUECLAIM_LLM_PROVIDER` | LLM Agent | `openai` \| `anthropic` \| `gemini` \| `openai_compatible` | Optional (default: `openai`) | Chosen LLM vendor | `app/agents/investigation_agent.py` |
| `TRUECLAIM_LLM_API_KEY` | LLM Agent | External LLM API key (secret!) | Optional (required for live agent) | OpenAI / Anthropic / Google AI Studio | `app/agents/investigation_agent.py` |
| `TRUECLAIM_LLM_MODEL` | LLM Agent | Model ID (e.g. `gpt-4o-mini`) | Optional (default: `gpt-4o-mini`) | LLM provider docs | `app/agents/investigation_agent.py` |
| `TRUECLAIM_LLM_BASE_URL` | LLM Agent | Custom API base URL override | Optional | OpenAI-compatible gateway | `app/agents/investigation_agent.py` |
| `TRUECLAIM_LLM_TIMEOUT_SECONDS` | LLM Agent | HTTP timeout per LLM call | Optional (default: `30.0`) | User defined | `app/agents/investigation_agent.py` |
| `TRUECLAIM_LLM_MAX_ITERATIONS` | LLM Agent | Max tool-calling turns | Optional (default: `5`) | User defined | `app/agents/investigation_agent.py` |
| `TRUECLAIM_LLM_TEMPERATURE` | LLM Agent | Sampling temperature | Optional (default: `0.1`) | User defined | `app/agents/investigation_agent.py` |
| `TRUECLAIM_N8N_INTEGRATION_ENABLED` | n8n | Feature flag metadata | Optional (default: `true`) | User defined | Defined in `Settings` / `.env.example` (not actively gated in routes) |
| `TRUECLAIM_N8N_WEBHOOK_SHARED_SECRET` | n8n | Shared secret for n8n triggers | Optional | Generated secret | **Defined in `Settings` / `.env.example` — NOT enforced yet in code** |
| `TRUECLAIM_CREDENTIAL_ENCRYPTION_KEY` | Integrations Security | Fernet key for OAuth tokens at rest | **Required in prod** | Generated via `cryptography.fernet.Fernet.generate_key()` | `app/integrations/security.py` |
| `TRUECLAIM_OAUTH_REDIRECT_BASE_URL` | Integrations OAuth | Public base URL for OAuth callbacks | **Required in prod** | Deployed backend domain | `app/services/integration_service.py` |
| `TRUECLAIM_INTEGRATION_MAX_RETRIES` | Integrations HTTP | Max retries on `429`/`5xx` | Optional (default: `3`) | User defined | `app/integrations/base.py` |
| `TRUECLAIM_INTEGRATION_BACKOFF_BASE_SECONDS` | Integrations HTTP | Exponential backoff base delay | Optional (default: `0.5`) | User defined | `app/integrations/base.py` |
| `TRUECLAIM_INTEGRATION_REQUEST_TIMEOUT_SECONDS` | Integrations HTTP | HTTP timeout for platform APIs | Optional (default: `10.0`) | User defined | `shopify.py`, `woocommerce.py`, `amazon_sp_api.py` |
| `TRUECLAIM_SHOPIFY_CLIENT_ID` | Shopify | Partner App Client ID | Required for live Shopify | Shopify Partners Dashboard | `app/integrations/adapters/shopify.py` |
| `TRUECLAIM_SHOPIFY_CLIENT_SECRET` | Shopify | Partner App Client Secret | Required for live Shopify | Shopify Partners Dashboard | `app/integrations/adapters/shopify.py` |
| `TRUECLAIM_SHOPIFY_WEBHOOK_SECRET` | Shopify | Webhook HMAC secret | Required for live Shopify webhooks | Shopify Partners / Admin Webhooks | `app/integrations/adapters/shopify.py` |
| `TRUECLAIM_SHOPIFY_API_VERSION` | Shopify | Admin REST API version | Optional (default: `2024-10`) | Shopify API release schedule | `app/integrations/adapters/shopify.py` |
| `TRUECLAIM_WOOCOMMERCE_CLIENT_KEY` | WooCommerce | Fallback REST Consumer Key | Required for live WooCommerce (or per-store callback) | Merchant WP Admin -> WooCommerce | `app/integrations/adapters/woocommerce.py` |
| `TRUECLAIM_WOOCOMMERCE_CLIENT_SECRET` | WooCommerce | Fallback REST Consumer Secret | Required for live WooCommerce | Merchant WP Admin -> WooCommerce | `app/integrations/adapters/woocommerce.py` |
| `TRUECLAIM_WOOCOMMERCE_WEBHOOK_SECRET` | WooCommerce | Webhook HMAC secret | Required for live WC webhooks | Merchant WP Admin -> Webhooks | `app/integrations/adapters/woocommerce.py` |
| `TRUECLAIM_AMAZON_LWA_CLIENT_ID` | Amazon SP-API | LWA Client ID | Required for live Amazon | Seller Central -> Develop Apps | `app/integrations/adapters/amazon_sp_api.py` |
| `TRUECLAIM_AMAZON_LWA_CLIENT_SECRET` | Amazon SP-API | LWA Client Secret | Required for live Amazon | Seller Central -> Develop Apps | `app/integrations/adapters/amazon_sp_api.py` |
| `TRUECLAIM_AMAZON_APP_ID` | Amazon SP-API | Solution/App ID | Required for live Amazon OAuth | Seller Central -> Develop Apps | `app/integrations/adapters/amazon_sp_api.py` |
| `TRUECLAIM_AMAZON_WEBHOOK_SECRET` | Amazon SP-API | Notification HMAC secret | Required for live Amazon webhooks | Configured notification secret | `app/integrations/adapters/amazon_sp_api.py` |
| `TRUECLAIM_AMAZON_SP_API_REGION` | Amazon SP-API | Region endpoint (`na` \| `eu` \| `fe`) | Optional (default: `na`) | Marketplace region | `app/integrations/adapters/amazon_sp_api.py` |

---

## 2. Frontend Environment Variables (`frontend-trueclaim`)

- **Current state**: `frontend-trueclaim` defines **0 environment variables** (`src/` has no `process.env` or `NEXT_PUBLIC_*` references yet).
- **Missing variables required for integration**:
  - `NEXT_PUBLIC_API_BASE_URL` (Backend FastAPI origin)
  - `NEXT_PUBLIC_SUPABASE_URL` (Supabase Auth project URL)
  - `NEXT_PUBLIC_SUPABASE_ANON_KEY` (Supabase public anon key)

---

## 3. Audit Findings: Inconsistencies, Gaps & Unused Variables

1. **Unused `Settings` fields**:
   - `TRUECLAIM_N8N_WEBHOOK_SHARED_SECRET` is defined in `Settings` and `.env.example`, **but no middleware or route checks it yet**.
   - `TRUECLAIM_NLP_DEVICE` is defined in `Settings`, **but `app/nlp/analyzer.py` does not pass `device=` to `pipeline(...)`**.
   - `TRUECLAIM_N8N_INTEGRATION_ENABLED` is defined in `Settings` and `.env.example`, **but routes do not gate on it**.
2. **Critical CORS configuration risk**:
   - `TRUECLAIM_CORS_ALLOW_METHODS` defaults to `["GET", "POST", "OPTIONS"]`, while the API exposes `PATCH /api/v1/investigations/{id}/review` and `DELETE /api/v1/integrations/connections/{id}`. **In production, `TRUECLAIM_CORS_ALLOW_METHODS` MUST include `PATCH` and `DELETE`** or browser requests from Next.js will fail CORS preflight!
3. **Settings present in `config.py` but omitted from `.env.example`**:
   - Tuning/override vars (`TRUECLAIM_RISK_FUSION_*`, `TRUECLAIM_REQUIRE_HUMAN_REVIEW_*`, `TRUECLAIM_LLM_TIMEOUT_SECONDS`, `TRUECLAIM_LLM_MAX_ITERATIONS`, `TRUECLAIM_INTEGRATION_MAX_RETRIES`, `TRUECLAIM_NLP_LOCAL_MODEL_PATH`, `TRUECLAIM_SHOPIFY_API_VERSION`, `TRUECLAIM_CORS_ALLOW_METHODS`) are omitted from `.env.example` (they rely on defaults unless documented).
4. **Missing secret for private Hugging Face repos**:
   - No `HF_TOKEN` / `TRUECLAIM_HF_TOKEN` is configured in `Settings` if private Hugging Face Hub downloads are used.
5. **Missing Supabase Storage / S3 variables**:
   - No object-storage credentials exist yet for uploading/signing evidence media (`EvidenceRecordModel.storage_uri`).

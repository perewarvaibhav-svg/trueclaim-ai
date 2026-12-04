# TrueClaim — Deployment Requirements & Architecture

> **Audit Scope & Grounding:** Reflects the exact state of `backend-trueclaim` and `frontend-trueclaim` today. **No deployment files (`Dockerfile`, `vercel.json`, `docker-compose.yml`, CI/CD workflows) exist in either repository yet** and must be created before deployment.

---

## Target Production Topology

```text
[Merchant Browser (Retailer Only)] ---> [Next.js 16 Frontend (Vercel)]
                                                |
                                      (HTTPS + Supabase JWT + X-Organization-ID)
                                                v
[Shopify / Woo / Amazon Webhooks] ---> [FastAPI Backend (Container Host)] <---> [External LLM API]
[n8n Workflows (WF-01..WF-10)]    --->          |
                                                +---> [Supabase PostgreSQL + RLS + Auth]
                                                +---> [Object Storage / Local Model Volume (models/)]
```

---

## Component-by-Component Requirements

### 1. Next.js Frontend (`frontend-trueclaim`)
- **Current state**: Next.js `16.4.6`, React `19.3.0`, Tailwind CSS `4.3.3` marketing/demo-OTP site (`/` landing, `/signin`, `/signup`, `/profile`). **No retailer dashboard or API client exists yet.**
- **Hosting options**: Vercel (recommended; `README.md` references Vercel), Netlify, or Node container.
- **Required code & env changes before deploy**:
  - Replace localStorage demo OTP (`AuthContext.tsx`) with Supabase Auth SDK (`@supabase/supabase-js` / `@supabase/ssr`).
  - Build authenticated retailer-only workspace routes (`/dashboard`, `/dashboard/investigations`, `/dashboard/fairness`, `/dashboard/integrations`); **do not build a customer-facing TrueClaim portal**.
  - Required frontend env vars (to add): `NEXT_PUBLIC_SUPABASE_URL`, `NEXT_PUBLIC_SUPABASE_ANON_KEY`, `NEXT_PUBLIC_API_BASE_URL` (e.g., `https://api.yourdomain.com`).
- **Domain & CORS**: Custom domain (e.g., `https://app.trueclaim.ai`) must be added to backend `TRUECLAIM_CORS_ORIGINS`.

### 2. FastAPI Backend (`backend-trueclaim`)
- **Current state**: FastAPI + Uvicorn + Pydantic v2 + CatBoost + SHAP + Hugging Face `transformers` (`app/main.py`). No `Dockerfile` exists yet.
- **Hosting options**:
  - Container PaaS: Render, Railway, Fly.io, AWS App Runner / ECS Fargate, or Google Cloud Run.
  - **Sizing requirement**: `CatBoost` + `SHAP` + `transformers` (`torch` + `xlm-roberta-base`) require **at least 2–4 GB RAM** (4 GB+ recommended if loading `xlm-roberta-base` in-memory).
- **Networking & CORS**:
  - Expose HTTPS (`443` via platform TLS termination) forwarding to `uvicorn app.main:app --host 0.0.0.0 --port 8000`.
  - Set `TRUECLAIM_CORS_ORIGINS` strictly to the deployed frontend origin(s) — never `*` in production with credentials.
  - Set `TRUECLAIM_LOG_JSON=true`, `TRUECLAIM_RUNTIME_MODE=production`, `TRUECLAIM_REQUIRE_VERIFIED_AUTH=true`.
- **Health Checks**:
  - Endpoint: `GET /health`
  - Verifies service liveness, `model_status`, `nlp_status`, `cost_matrix_loaded`, `persistence_backend`, and `supabase_configured`.
- **Secrets management**: Inject `TRUECLAIM_CREDENTIAL_ENCRYPTION_KEY`, `TRUECLAIM_SUPABASE_SERVICE_ROLE_KEY`, `TRUECLAIM_SUPABASE_JWT_SECRET`, `TRUECLAIM_LLM_API_KEY`, and platform secrets via host secret manager (never commit `.env`).
- **Operational cost note**: Container hosting with 2–4 GB RAM typically ranges roughly \$15–\$60+/month depending on provider and autoscaling *(verify current provider pricing before provisioning)*.

### 3. Supabase Database & Authentication
- **Hosting**: Managed Supabase project (or self-hosted Supabase).
- **Migration instructions**:
  1. On a fresh database: execute [configs/supabase_schema.sql](file:///C:/Users/Admin/Desktop/New%20folder/backend-trueclaim/configs/supabase_schema.sql).
  2. On an existing database that already has the initial 5 tables: execute [configs/migrations/002_investigation_evidence_fairness_rls.sql](file:///C:/Users/Admin/Desktop/New%20folder/backend-trueclaim/configs/migrations/002_investigation_evidence_fairness_rls.sql).
  3. Configure Supabase Auth so issued JWTs include `organization_id` (top-level claim or `app_metadata.organization_id`) matching `trueclaim_jwt_org_id()` RLS policies.
  4. **Critical backend gap to fix before live Supabase deployment**: Complete Supabase PostgREST read/write/delete paths in `app/services/persistence.py` for `sync_jobs`, `webhook_events`, `integration_audit_logs`, `list_connections`, `delete_connection`, `get_evidence_record`, `list_evidence_requests_for_return`, `get_dispute_dossier`, `get_counterfactual_result`, and `list_decision_history_for_return` (currently only partially persisted to Supabase in `persistence.py`).
- **Operational cost**: Pro plan recommended (avoid Free tier auto-pausing in production); ~\$25/month base *(verify at supabase.com/pricing)*.

### 4. n8n Workflow Engine
- **Hosting options**: n8n Cloud or self-hosted Docker container (e.g., Render/Railway/VPS with persistent PostgreSQL/SQLite volume).
- **Networking**: Needs outbound HTTPS access to FastAPI backend and inbound public HTTPS webhook URL if n8n receives triggers directly.
- **Secrets**: Store TrueClaim API URL, service/bot JWT or signed service auth, and `TRUECLAIM_N8N_WEBHOOK_SHARED_SECRET` (after implementing verification middleware/check in backend).

### 5. Model Artifacts & Evidence Storage
- **Model Artifacts (`models/`)**:
  - Backend loads `models/catboost_return_classifier.cbm`, `models/model_metadata.json`, `models/probability_calibrator.joblib`, and `TRUECLAIM_NLP_LOCAL_MODEL_PATH` from local disk on startup.
  - Because `models/*.cbm`, `*.joblib`, `*.safetensors`, `*.bin` are `.gitignore`d, deployment requires either:
    1. A startup download script pulling versioned artifacts from private S3/R2/Supabase Storage/HF Hub into `models/`, OR
    2. Mounting a persistent volume containing the trained artifacts.
- **Evidence Media (`EvidenceRecordModel.storage_uri`)**:
  - Provision a **private** Supabase Storage bucket or S3 bucket for uploaded return photos, carrier POD PDFs, and inspection images; issue short-lived signed URLs for the retailer dashboard.

### 6. External LLM APIs & Platform Webhooks
- **External LLM**: Outbound HTTPS (`443`) from backend container to `api.openai.com`, `api.anthropic.com`, or `generativelanguage.googleapis.com`; budget token usage via `TRUECLAIM_LLM_MAX_ITERATIONS` (default `5`).
- **Webhooks & OAuth Callbacks**:
  - Public HTTPS endpoints required (`TRUECLAIM_OAUTH_REDIRECT_BASE_URL=https://api.yourdomain.com/api/v1/integrations`):
    - `GET /api/v1/integrations/{platform}/callback`
    - `POST /api/v1/integrations/{platform}/webhooks`
  - Shopify, WooCommerce, and Amazon reject non-HTTPS callback/webhook URLs in production.

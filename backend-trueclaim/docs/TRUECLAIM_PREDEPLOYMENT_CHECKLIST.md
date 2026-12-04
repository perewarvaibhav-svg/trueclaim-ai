# TrueClaim — Master Pre-Deployment & n8n Dependency Checklist

> **Audit Scope & Grounding:** Covers all 10 n8n workflows and the complete prioritised execution checklist across accounts, APIs, credentials, datasets, models, backend/frontend gaps, infrastructure, and end-to-end tests. Every item is tagged accurately based on repository inspection.

---

## Part 1: n8n Workflow Dependency Audit (Workflows 1–10)

> **Critical Finding:** **Zero actual n8n workflow export JSON files exist in the repository.** Currently `GET /api/v1/integrations/n8n/contracts` exposes **8** machine-readable API contracts (`wf_initial_sync`, `wf_scheduled_sync`, `wf_webhook_processing`, `wf_retry_and_status_poll`, `wf_investigation_trigger`, `wf_adaptive_evidence_request`, `wf_escalation_and_human_review`, `wf_dispute_dossier_generation`). All 10 workflows below must be **built and exported** in n8n; WF-09 and WF-10 also require new/extended backend or external notification integrations.

| ID | Workflow Name | Trigger | Required Credentials | Backend API Endpoint | DB Operations (via API) | Dependencies & Prerequisites |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **WF-01** | Initial Store Sync | Called after `GET /integrations/{platform}/callback` | Backend JWT + `X-Organization-ID` | `POST /api/v1/integrations/{connection_id}/sync` (`job_type: initial_sync`) | Reads `platform_connections`; writes `sync_jobs`, `return_predictions`, `decision_audit_history`, `integration_audit_logs` | Connected OAuth store (`status=connected`); working Supabase sync_jobs persistence |
| **WF-02** | Scheduled Incremental Sync | Cron (e.g., every 15–60 min) | Backend JWT + `X-Organization-ID` | `GET /api/v1/integrations/connections` -> `POST /api/v1/integrations/{connection_id}/sync` (`job_type: scheduled_sync`, `cursor`) | Updates `sync_jobs`, `platform_connections.last_synced_at`, `return_predictions` | WF-01 initial cursor stored; Supabase `list_connections` query implemented |
| **WF-03** | Return Analysis & Webhook Processing | Platform webhook (`refunds/create`, `order.updated`, SP-API notification) | Platform HMAC secret (`X-Shopify-Hmac-Sha256` / `X-WC-Webhook-Signature` / `X-Amz-Spapi-Signature`) | `POST /api/v1/integrations/{platform}/webhooks` (or direct `POST /api/v1/predictions/analyze`) | Deduplicates in `webhook_events` (`idempotency_key`), writes `return_predictions`, `decision_audit_history` | Public HTTPS backend URL; trained models (for non-mock); Supabase `webhook_events` query implemented |
| **WF-04** | Retry & Sync Status Poll | Triggered when WF-01/02 hits `429`/`5xx` or `running` status | Backend JWT + `X-Organization-ID` | `GET /api/v1/integrations/{connection_id}/status` -> retry `POST .../sync` | Reads `sync_jobs` & `platform_connections` | WF-01 or WF-02 job ID; Supabase `sync_jobs` read implemented |
| **WF-05** | Automated Investigation Trigger | Triggered by WF-03 when `recommended_action` in (`inspect`, `escalate`) or `human_review_required=true` | Backend JWT + `X-Organization-ID` + `TRUECLAIM_LLM_API_KEY` (on backend) | `POST /api/v1/investigations` | Writes `investigations`, `investigation_reports`, `decision_audit_history` | WF-03 `prediction_id`; `TRUECLAIM_LLM_API_KEY` for live LLM synthesis |
| **WF-06** | Adaptive Evidence Collection | Triggered by WF-05 when `evidence_gaps` non-empty or `status=awaiting_evidence` | Backend JWT + `X-Organization-ID` + (optional email/portal webhook) | `POST /api/v1/evidence/recommendations` (`create_workflow_requests: true`) | Writes `evidence_requests`; fulfilled later via `POST /api/v1/evidence` | WF-03 `prediction_id` & WF-05 `investigation_id`; notification channel if emailing customer |
| **WF-07** | Escalation & Human-Review Routing | Triggered by WF-05/06 when `escalation_recommended=true` or inspection completed | Backend JWT + `X-Organization-ID` + Slack/Email creds | `PATCH /api/v1/investigations/{investigation_id}/review` | Updates `investigations`; appends `decision_audit_history` | WF-05 `investigation_id`; Slack/Email node for analyst alert; CORS `PATCH` enabled |
| **WF-08** | Dispute Dossier Generation | Triggered after human review / evidence verification / chargeback notice | Backend JWT + `X-Organization-ID` | `POST /api/v1/dossiers/generate` | Reads `return_predictions`, `evidence_records`, `investigation_reports`, `decision_audit_history`; writes `dispute_dossiers` | WF-03, WF-05, WF-06 completed; SHA-256 dossier checksum verified |
| **WF-09** | Fairness & False-Positive Monitoring *(Contract Not Yet in `/n8n/contracts`)* | Triggered after human review resolution (`PATCH .../review`) + weekly fairness digest cron | Backend JWT + `X-Organization-ID` + Alerting creds | `POST /api/v1/fairness/outcomes` -> `GET /api/v1/fairness/report` | Writes `fairness_outcomes`, `decision_audit_history`; aggregates FPR & segment disparity | **Needs workflow + contract**: route outputs of WF-07 human resolutions into `/fairness/outcomes`; alert if `alerts` non-empty |
| **WF-10** | Product Return Insights & Counterfactual Digest *(Contract Not Yet in `/n8n/contracts`)* | Scheduled weekly/daily merchant analytics cron or escalation pre-check | Backend JWT + `X-Organization-ID` + Email/Slack creds | `GET /api/v1/products/{product_id}/insights` & `POST /api/v1/counterfactuals/analyze` | Reads `return_predictions`; optionally writes `counterfactual_results` | **Needs workflow + contract**: populated `return_predictions` history; trained models for production counterfactual sensitivity |

### Request / Response & Error Handling Notes for All Workflows
- **Standard Request Headers**: `Authorization: Bearer <jwt>`, `X-Organization-ID: <org_id>`, `Content-Type: application/json`, `X-Request-ID: <n8n_exec_id>`.
- **Standard Error Envelope**: All `4xx`/`5xx` errors return `{"error": {"code": "...", "message": "...", "details": ..., "request_id": "..."}}`.
- **Retry & Idempotency**: Retry on `429`, `500`, `502`, `503` with exponential backoff; do **not** retry `400`, `401`, `403`, `404`, `422`. Webhook ingestion (`WF-03`) is idempotent via `idempotency_key`. **Policy invariant**: no workflow may auto-reject customers.

---

## Part 2: Master Prioritised Pre-Deployment Checklist

Status Legend:
- `ALREADY AVAILABLE` — Implemented and verified in repository.
- `NEEDS SETUP` — Configuration, account creation, or credential injection required.
- `NEEDS DEVELOPMENT` — Code, UI, workflow export, or infrastructure file missing and must be built.
- `NEEDS TRAINING` — ML/NLP model training/calibration required on real labelled data.
- `REQUIRES EXTERNAL APPROVAL` — Third-party business/app review or role approval required.

### 1. Accounts to Create
- [ ] **Supabase Account & Project** — `NEEDS SETUP` (PostgreSQL, Auth, Storage)
- [ ] **External LLM Provider Account** (OpenAI / Anthropic / Google AI Studio) — `NEEDS SETUP`
- [ ] **Hugging Face Account** (only if storing private fine-tuned checkpoints on Hub) — `NEEDS SETUP`
- [ ] **Hosting Accounts** (Vercel for Next.js; Render/Railway/AWS/GCP for FastAPI & n8n) — `NEEDS SETUP`
- [ ] **Shopify Partners Account** — `NEEDS SETUP`
- [ ] **Amazon Seller Central Developer Account** (if supporting Amazon) — `NEEDS SETUP`
- [ ] **Email / Alerting Provider** (Resend / SendGrid / SES / Slack workspace) — `NEEDS SETUP`

### 2. APIs to Activate & External Approvals
- [ ] **Supabase REST (PostgREST) & Auth JWT** — `NEEDS SETUP`
- [ ] **LLM Chat Completions / Tool Calling API** — `NEEDS SETUP`
- [ ] **Shopify Partner App & Protected Customer Data Approval** (`read_orders`, `read_customers`) — `REQUIRES EXTERNAL APPROVAL`
- [ ] **Amazon SP-API Developer Profile & Restricted Data Token (RDT) / PII Role** — `REQUIRES EXTERNAL APPROVAL`
- [ ] **WooCommerce Merchant Store REST API v3 Consent** (per store) — `NEEDS SETUP`
- [ ] **Flipkart / Myntra Partner Onboarding** (Post-MVP India channels) — `REQUIRES EXTERNAL APPROVAL`

### 3. Credentials to Obtain
- [ ] `TRUECLAIM_CREDENTIAL_ENCRYPTION_KEY` (generate 32-byte Fernet key) — `NEEDS SETUP`
- [ ] `TRUECLAIM_SUPABASE_URL`, `TRUECLAIM_SUPABASE_SERVICE_ROLE_KEY`, `TRUECLAIM_SUPABASE_JWT_SECRET`, frontend `NEXT_PUBLIC_SUPABASE_ANON_KEY` — `NEEDS SETUP`
- [ ] `TRUECLAIM_LLM_API_KEY` — `NEEDS SETUP`
- [ ] `TRUECLAIM_SHOPIFY_CLIENT_ID`, `TRUECLAIM_SHOPIFY_CLIENT_SECRET`, `TRUECLAIM_SHOPIFY_WEBHOOK_SECRET` — `NEEDS SETUP`
- [ ] `TRUECLAIM_WOOCOMMERCE_CLIENT_KEY`, `TRUECLAIM_WOOCOMMERCE_CLIENT_SECRET`, `TRUECLAIM_WOOCOMMERCE_WEBHOOK_SECRET` — `NEEDS SETUP`
- [ ] `TRUECLAIM_AMAZON_LWA_CLIENT_ID`, `TRUECLAIM_AMAZON_LWA_CLIENT_SECRET`, `TRUECLAIM_AMAZON_APP_ID`, `TRUECLAIM_AMAZON_WEBHOOK_SECRET` — `NEEDS SETUP`
- [ ] `TRUECLAIM_N8N_WEBHOOK_SHARED_SECRET` — `NEEDS SETUP`

### 4. Datasets to Collect
- [ ] **Historical labelled 5-entity return dataset** (anonymized, point-in-time snapshots, 4 classes: `abusive`, `genuine_quality`, `genuine_fit`, `genuine_wrong_item`) — `NEEDS SETUP` (from authorized pilot retailer data)
- [ ] **Multilingual return-reason text corpus** labelled across the 4 classes — `NEEDS SETUP`
- [ ] **Verified human-review ground-truth outcomes** (`fairness_outcomes`) — `NEEDS SETUP`

### 5. Models to Train & 6. Model Artifacts to Generate
- [ ] Fine-tune `xlm-roberta-base` -> export checkpoint directory (`TRUECLAIM_NLP_LOCAL_MODEL_PATH`) — `NEEDS TRAINING`
- [ ] Train `CatBoostClassifier` (with OOF NLP features + temporal split) -> export `models/catboost_return_classifier.cbm` + `models/model_metadata.json` — `NEEDS TRAINING`
- [ ] Fit probability calibrator on validation split -> export `models/probability_calibrator.joblib` — `NEEDS TRAINING`
- [ ] Validate retailer cost matrix (`configs/cost_matrix.json`) — `ALREADY AVAILABLE` (confirm dollar values with retailer finance before launch)

### 7. Backend Changes Required
- [ ] Core AI modules, Decision Engine, Integration Layer, Investigation Agent, Evidence/Dossiers, Fairness, Counterfactuals, JWT Auth & RLS SQL — `ALREADY AVAILABLE`
- [ ] **Complete Supabase PostgREST queries/deletes in `persistence.py`** for `sync_jobs`, `webhook_events`, `integration_audit_logs`, `list_connections`, `delete_connection`, `get_evidence_record`, `list_evidence_requests_for_return`, `get_dispute_dossier`, `get_counterfactual_result`, and `list_decision_history_for_return` — `NEEDS DEVELOPMENT`
- [ ] **Enforce `TRUECLAIM_N8N_WEBHOOK_SHARED_SECRET`** on n8n-triggered routes (or enforce verified JWT) — `NEEDS DEVELOPMENT`
- [ ] **Wire `TRUECLAIM_NLP_DEVICE`** into `app/nlp/analyzer.py` and add `torch` to `requirements.txt` — `NEEDS DEVELOPMENT`
- [ ] **Create offline training & calibration scripts** (`scripts/train_nlp.py`, `scripts/train_catboost.py`) — `NEEDS DEVELOPMENT`
- [ ] **Create `Dockerfile` + artifact-sync entrypoint** — `NEEDS DEVELOPMENT`
- [ ] **Add `PATCH` and `DELETE` to `TRUECLAIM_CORS_ALLOW_METHODS`** in production env — `NEEDS SETUP`
- [ ] **Implement Flipkart / Myntra adapters** (Post-MVP) — `NEEDS DEVELOPMENT`

### 8. Frontend Work Required (`frontend-trueclaim` — Retailer Only)
- [ ] Next.js 16 + Tailwind marketing/auth shell — `ALREADY AVAILABLE`
- [ ] Replace demo `localStorage` OTP auth with Supabase Auth JWT carrying `organization_id` — `NEEDS DEVELOPMENT`
- [ ] Build authenticated Retailer Dashboard, Investigation Workspace, Evidence Viewer, Dispute Dossier export, Fairness Analytics, and Counterfactual Insights UI — `NEEDS DEVELOPMENT`

### 9. Infrastructure to Deploy
- [ ] Apply `configs/supabase_schema.sql` (or migration `002`) + enable RLS + configure JWT org claims — `NEEDS SETUP`
- [ ] Provision private object storage bucket for evidence media & model artifacts — `NEEDS SETUP`
- [ ] Deploy FastAPI container (2–4 GB+ RAM), Next.js app, and n8n instance with HTTPS domains — `NEEDS SETUP`

### 10. n8n Workflows to Build and Connect
- [ ] Build & export `WF-01` through `WF-08` matching `/api/v1/integrations/n8n/contracts` — `NEEDS DEVELOPMENT`
- [ ] Build & export `WF-09` (Fairness outcomes + FPR alerts) and `WF-10` (Product insights + counterfactual digest) + add contracts to `/n8n/contracts` — `NEEDS DEVELOPMENT`

### 11. End-to-End Tests Required Before Go-Live
- [ ] Unit/integration suite (28 mock/test-scoped tests) — `ALREADY AVAILABLE`
- [ ] Live Supabase PostgREST + RLS cross-tenant isolation test (verify Org A JWT cannot read/write Org B rows in PostgreSQL) — `NEEDS DEVELOPMENT`
- [ ] Live Shopify/WooCommerce sandbox OAuth + webhook HMAC + sync test — `NEEDS SETUP`
- [ ] Live external LLM tool-calling investigation smoke test (verify budget/timeout/schema parsing) — `NEEDS SETUP`
- [ ] Offline holdout evaluation report verifying CatBoost + calibrated NLP metrics & expected-cost reduction before setting `TRUECLAIM_RUNTIME_MODE=production` — `NEEDS TRAINING`

---

## Recommended Execution Order (Dependencies)
1. **Supabase Setup & Backend Persistence Completion**: Provision Supabase -> apply schema + RLS -> finish remaining PostgREST methods in `persistence.py` -> verify JWT/RLS isolation.
2. **Backend Hardening & Containerization**: Add `torch` + `nlp_device` fix -> enforce n8n secret -> create `Dockerfile` -> deploy FastAPI staging + health checks.
3. **Data Collection & Model Training**: Collect anonymized historical return data -> fine-tune NLP -> train CatBoost + calibrator -> validate holdout metrics -> upload artifacts to `models/`.
4. **Platform Approvals & Live Integrations**: Obtain Shopify/WooCommerce/Amazon credentials & approvals -> test OAuth/webhooks in staging.
5. **Frontend & n8n Wiring**: Connect `frontend-trueclaim` to Supabase Auth + FastAPI -> build `WF-01`..`WF-10` -> run full E2E staging tests before production cutover.

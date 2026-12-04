# TrueClaim — External API & Service Checklist

> **Audit Scope & Grounding:** Every entry below is derived strictly from inspecting `backend-trueclaim` (`app/`, `configs/`, `requirements.txt`, `.env.example`) and the sibling `frontend-trueclaim` (`package.json`, `src/`). No external accounts were accessed, no live APIs were tested, and planned/unimplemented integrations are explicitly distinguished from implemented code.

---

## Summary Matrix

| Service / Platform | Code Usage Status | MVP Mandatory? | External Approval / Verification |
| :--- | :--- | :--- | :--- |
| **Supabase (PostgreSQL + Auth)** | Implemented (PostgREST + HS256 JWT) | **Yes** | Account + project creation (no partner review) |
| **External LLM API (OpenAI / Anthropic / Gemini)** | Implemented (`httpx` tool-calling loop) | **Yes** (for live Investigation Agent) | Billing / API tier activation |
| **Hugging Face (`transformers`)** | Implemented (local/hub `AutoTokenizer` + `AutoModelForSequenceClassification`) | **Yes** (for live NLP scoring) | None for public models; HF token if private repo |
| **Shopify Admin API & OAuth** | Implemented (`ShopifyAdapter` + mock fallback) | **Depends on merchant channel** | **Yes** — Shopify Partner App review for Protected Customer Data |
| **WooCommerce REST API v3** | Implemented (`WooCommerceAdapter` + mock fallback) | **Depends on merchant channel** | Merchant store HTTPS + consumer key consent |
| **Amazon SP-API & LWA** | Implemented (`AmazonSPAPIAdapter` + mock fallback) | **Depends on merchant channel** | **Yes** — SP-API Developer registration + **RDT / PII Role approval** |
| **Flipkart Seller API** | **Not implemented (Planned only)** | No (Post-MVP / India expansion) | **Yes** — Flipkart Partner/Seller onboarding |
| **Myntra Partner API** | **Not implemented (Planned only)** | No (Post-MVP / India expansion) | **Yes** — Myntra B2B/Partner onboarding |
| **n8n Workflow Automation** | Contracts defined in API; **no workflow JSON exports exist** | **Yes** (for scheduled sync & WF-03) | Self-hosted or n8n Cloud account |
| **Email / Notification Services** | **Not implemented** (delegated to n8n / Supabase Auth) | Recommended for escalation alerts | SMTP / Resend / SendGrid / SES verification |
| **Hosting & Deployment Providers** | **Not configured** (no Dockerfile/CI/deploy config in repo) | **Yes** | Cloud account + domain DNS |
| **Model & Evidence Object Storage** | **Not implemented** (models read from local `models/`; evidence stores `storage_uri` string) | **Yes** (for photos & `.cbm`/HF weights) | Bucket setup (Supabase Storage / S3 / R2) |

---

## Detailed Service Audit

### 1. Supabase (PostgreSQL Database, PostgREST & Auth)
1. **Exact purpose in TrueClaim**: Primary relational persistence for predictions, e-commerce connections, sync jobs, webhook idempotency, investigations, evidence chain, dispute dossiers, fairness outcomes, counterfactuals, and audit logs; plus HS256 JWT authentication and PostgreSQL Row Level Security (RLS) tenant isolation.
2. **Whether actual code currently uses it**: **Yes** (`app/services/persistence.py` via `httpx` to `/rest/v1/{table}`, `app/core/auth.py` via `PyJWT`, `configs/supabase_schema.sql`, `configs/migrations/002_investigation_evidence_fairness_rls.sql`). *Gap observed*: in `persistence.py`, `sync_jobs`, `webhook_events`, `integration_audit_logs`, `list_connections`, `delete_connection`, `get_evidence_record`, `list_evidence_requests_for_return`, `get_dispute_dossier`, `get_counterfactual_result`, and `list_decision_history_for_return` currently read/delete from in-memory dicts rather than executing Supabase PostgREST queries/deletes.
3. **Portal required**: Supabase Dashboard (`https://supabase.com/dashboard`).
4. **Credentials required**: Project URL, Service Role Key (backend only — never expose to frontend), JWT Secret, Anon Key (for Next.js `frontend-trueclaim` auth).
5. **API permissions and scopes**: Backend uses `service_role` key (`Accept-Profile`/`Content-Profile: public`); frontend uses `anon` key + authenticated user JWT carrying `organization_id` (or `app_metadata.organization_id`) for RLS.
6. **Setup instructions & official docs**:
   - Create project -> run `configs/supabase_schema.sql` in SQL Editor -> enable Custom Access Token Hook or populate `app_metadata.organization_id` in Auth users.
   - Docs: https://supabase.com/docs/guides/database/overview | https://supabase.com/docs/guides/auth | https://supabase.com/docs/guides/database/postgres/row-level-security
7. **Free-tier & paid requirements**: Free tier exists (2 active projects, 500 MB DB, 50k MAU, pauses after 7 days of inactivity — **not suitable for always-on production**); Pro plan starts around \$25/month *(verify current pricing on supabase.com/pricing)*.
8. **Verification/approval required**: No partner review; standard account signup only.
9. **MVP status**: **Mandatory** for production multi-tenant persistence and verified JWT auth.
10. **Exact environment variables**: `TRUECLAIM_PERSISTENCE_BACKEND`, `TRUECLAIM_SUPABASE_URL`, `TRUECLAIM_SUPABASE_SERVICE_ROLE_KEY`, `TRUECLAIM_SUPABASE_JWT_SECRET`, `TRUECLAIM_SUPABASE_JWT_AUDIENCE`, `TRUECLAIM_SUPABASE_SCHEMA`, `TRUECLAIM_SUPABASE_PREDICTIONS_TABLE`, `TRUECLAIM_SUPABASE_TIMEOUT_SECONDS`, `TRUECLAIM_REQUIRE_VERIFIED_AUTH`.

---

### 2. External LLM Providers (OpenAI, Anthropic, Google Gemini)
1. **Exact purpose in TrueClaim**: Powers the multi-step tool-calling loop in `ReturnInvestigationAgent` (`app/agents/investigation_agent.py`) to synthesize structured investigation reports.
2. **Whether actual code currently uses it**: **Yes** (`ExternalLLMClient` in `app/agents/investigation_agent.py` implements HTTP requests for `openai` / `openai_compatible` (`/v1/chat/completions`), `anthropic` (`/v1/messages`), and `gemini` (`:generateContent`)). *Note*: Only OpenAI-compatible tool-calling was tested via `httpx.MockTransport`; Anthropic and Gemini endpoints were not tested against live APIs.
3. **Portal required**:
   - OpenAI Platform (`https://platform.openai.com`)
   - Anthropic Console (`https://console.anthropic.com`)
   - Google AI Studio (`https://aistudio.google.com`)
4. **Credentials required**: API key for the chosen provider (and optional `base_url` for OpenAI-compatible proxies/self-hosted gateways).
5. **API permissions and scopes**: Standard inference/chat-completions API key with access to the configured model (e.g., `gpt-4o-mini`).
6. **Setup instructions & official docs**:
   - OpenAI: https://platform.openai.com/docs/guides/function-calling
   - Anthropic: https://docs.anthropic.com/en/docs/build-with-claude/tool-use
   - Gemini: https://ai.google.dev/gemini-api/docs/function-calling
7. **Free-tier & paid requirements**: Pay-as-you-go token billing required for reliable OpenAI/Anthropic production use; Gemini AI Studio offers a rate-limited free tier subject to data-usage terms *(verify current pricing & enterprise privacy terms per provider)*.
8. **Verification/approval required**: Payment method / billing tier setup for higher RPM/TPM limits; no app store review.
9. **MVP status**: **Mandatory** if running live automated LLM investigations (`LLM_LIVE`); optional if running deterministic/human-only review (`llm_not_configured` mode).
10. **Exact environment variables**: `TRUECLAIM_LLM_PROVIDER`, `TRUECLAIM_LLM_API_KEY`, `TRUECLAIM_LLM_MODEL`, `TRUECLAIM_LLM_BASE_URL`, `TRUECLAIM_LLM_TIMEOUT_SECONDS`, `TRUECLAIM_LLM_MAX_ITERATIONS`, `TRUECLAIM_LLM_TEMPERATURE`.

---

### 3. Hugging Face (`transformers` & Model Hub)
1. **Exact purpose in TrueClaim**: Multilingual return-reason text tokenization and sequence classification (`xlm-roberta-base` by default or fine-tuned local checkpoint).
2. **Whether actual code currently uses it**: **Yes** (`app/nlp/analyzer.py` imports `AutoTokenizer`, `AutoModelForSequenceClassification`, `pipeline` from `transformers`). Currently defaults to `TRUECLAIM_NLP_LOCAL_FILES_ONLY=true` with no weights stored in `models/`.
3. **Portal required**: Hugging Face (`https://huggingface.co`).
4. **Credentials required**: None for public base models (`xlm-roberta-base`); Hugging Face Access Token (`HF_TOKEN`, *not currently wired in `Settings`*) required if pulling private fine-tuned TrueClaim models from Hugging Face Hub.
5. **API permissions and scopes**: `read` token scope if hosting private model weights on Hub.
6. **Setup instructions & official docs**: https://huggingface.co/docs/transformers/index | https://huggingface.co/xlm-roberta-base
7. **Free-tier & paid requirements**: Downloading open weights and running local CPU/GPU inference is free; private Hub repos / Inference Endpoints have paid tiers *(verify pricing at huggingface.co/pricing)*. Note: `torch` is required by `transformers` at runtime for tensor inference and is **not** currently pinned in `requirements.txt` (must be added or verified in deployment container).
8. **Verification/approval required**: None.
9. **MVP status**: **Mandatory** for live NLP return-reason classification (note: `xlm-roberta-base` itself only ships masked-LM weights and **must be fine-tuned** on 4-class return labels before `AutoModelForSequenceClassification` produces valid class probabilities).
10. **Exact environment variables**: `TRUECLAIM_NLP_MODEL_NAME`, `TRUECLAIM_NLP_LOCAL_MODEL_PATH`, `TRUECLAIM_NLP_LOCAL_FILES_ONLY`, `TRUECLAIM_NLP_MAX_LENGTH`, `TRUECLAIM_NLP_DEVICE`.

---

### 4. Shopify (Admin REST API, OAuth 2.0 & Webhooks)
1. **Exact purpose in TrueClaim**: Connects merchant Shopify stores, syncs orders/refunds, ingests signed webhooks, and normalizes data into `ReturnAnalysisPayload`.
2. **Whether actual code currently uses it**: **Yes** (`app/integrations/adapters/shopify.py`).
3. **Portal required**: Shopify Partners Dashboard (`https://partners.shopify.com`).
4. **Credentials required**: App Client ID, App Client Secret, and Webhook Signing Secret (often Client Secret for Partner apps or Admin webhook secret).
5. **API permissions and scopes**: Configured default scopes in code: `read_orders`, `read_returns`, `read_customers`, `read_products`.
6. **Setup instructions & official docs**:
   - Create App in Shopify Partners -> configure App URL & Allowed Redirection URL (`{TRUECLAIM_OAUTH_REDIRECT_BASE_URL}/shopify/callback`) -> request Protected Customer Data access.
   - Docs: https://shopify.dev/docs/apps/build/authentication-authorization/access-tokens/authorization-code-grant | https://shopify.dev/docs/apps/launch/protected-customer-data | https://shopify.dev/docs/api/admin-rest
7. **Free-tier & paid requirements**: Shopify Partner account & development stores are free; live App Store / production merchant distribution requires Partner compliance.
8. **Verification/approval required**: **Yes** — Shopify **Protected Customer Data** approval is mandatory for `read_orders` and `read_customers` on live stores; App Store review required if distributed publicly.
9. **MVP status**: **Mandatory** for Shopify merchants; mock adapter works without credentials in `mock_development`.
10. **Exact environment variables**: `TRUECLAIM_SHOPIFY_CLIENT_ID`, `TRUECLAIM_SHOPIFY_CLIENT_SECRET`, `TRUECLAIM_SHOPIFY_WEBHOOK_SECRET`, `TRUECLAIM_SHOPIFY_API_VERSION`.

---

### 5. WooCommerce (REST API v3, WC Auth & Webhooks)
1. **Exact purpose in TrueClaim**: Connects WordPress/WooCommerce stores via `/wc-auth/v1/authorize`, pulls refunded orders (`wp-json/wc/v3/orders`), and verifies `X-WC-Webhook-Signature`.
2. **Whether actual code currently uses it**: **Yes** (`app/integrations/adapters/woocommerce.py`).
3. **Portal required**: No central developer portal; configured per-merchant in WordPress Admin -> WooCommerce -> Settings -> Advanced -> REST API / Webhooks, plus `/wc-auth/v1/authorize` consent handshake.
4. **Credentials required**: Consumer Key (`ck_...`), Consumer Secret (`cs_...`), and per-webhook signing Secret.
5. **API permissions and scopes**: `read` (configured in `build_oauth_authorization_url`).
6. **Setup instructions & official docs**: https://woocommerce.github.io/woocommerce-rest-api-docs/ | https://developer.woocommerce.com/docs/apis/rest-api/
7. **Free-tier & paid requirements**: Free open-source plugin; merchant store must have valid HTTPS/TLS.
8. **Verification/approval required**: No central app approval; individual merchant consent per store.
9. **MVP status**: Optional unless targeting WooCommerce merchants.
10. **Exact environment variables**: `TRUECLAIM_WOOCOMMERCE_CLIENT_KEY`, `TRUECLAIM_WOOCOMMERCE_CLIENT_SECRET`, `TRUECLAIM_WOOCOMMERCE_WEBHOOK_SECRET`.

---

### 6. Amazon Selling Partner API (SP-API) & Login with Amazon (LWA)
1. **Exact purpose in TrueClaim**: Connects Amazon Seller accounts via LWA OAuth, pulls `/orders/v0/orders`, verifies notifications, and conservatively normalizes returns while respecting buyer PII limits.
2. **Whether actual code currently uses it**: **Yes** (`app/integrations/adapters/amazon_sp_api.py`). *Limitation*: Current code uses `Orders` v0 (`CreatedAfter`) and does not yet call the SP-API Reports/Returns API (`GET_FBA_FULFILLMENT_CUSTOMER_RETURNS_DATA`) or Restricted Data Token (`/tokens/2021-03-01/restrictedDataToken`) endpoint.
3. **Portal required**: Amazon Seller Central (`https://sellercentral.amazon.com`) -> Partner Network / Develop Apps + AWS IAM.
4. **Credentials required**: LWA Client ID, LWA Client Secret, SP-API Application ID (`amzn1.sp.solution...`), and Webhook/Notification verification secret. *(Note: AWS IAM role/user credentials may also be needed depending on SP-API app configuration, though modern SP-API apps removed SigV4 requirement for standard calls — verify current SP-API auth guide.)*
5. **API permissions and scopes**: Orders (`sellingpartnerapi::orders`), Reports/Returns (`sellingpartnerapi::reports`), and **Direct-to-Consumer Shipping / Tax / Buyer PII Restricted Roles** if unmasked buyer data is needed.
6. **Setup instructions & official docs**: https://developer-docs.amazon.com/sp-api/ | https://developer-docs.amazon.com/sp-api/docs/tokens-api-use-case-guide
7. **Free-tier & paid requirements**: Amazon Professional Selling Plan required for Seller Central developer registration (subscription fee varies by marketplace; *cannot verify exact regional fee offline*).
8. **Verification/approval required**: **Yes (Strict)** — Developer profile approval, App review, Security Audit / Data Protection Policy compliance, and explicit **Restricted Data Token (RDT)** role approval for PII. Cross-seller customer lifetime history is never exposed by Amazon.
9. **MVP status**: Optional / Phase-2 marketplace integration.
10. **Exact environment variables**: `TRUECLAIM_AMAZON_LWA_CLIENT_ID`, `TRUECLAIM_AMAZON_LWA_CLIENT_SECRET`, `TRUECLAIM_AMAZON_APP_ID`, `TRUECLAIM_AMAZON_WEBHOOK_SECRET`, `TRUECLAIM_AMAZON_SP_API_REGION`.

---

### 7. Future Integrations: Flipkart & Myntra (Planned Only)
1. **Exact purpose in TrueClaim**: Planned Indian marketplace adapters to normalize Flipkart and Myntra returns/orders into `ReturnAnalysisPayload`.
2. **Whether actual code currently uses it**: **No** — neither adapter exists in `app/integrations/adapters/` nor in `PlatformType` (`app/db/models.py`).
3. **Portal / Credentials / Approvals (Needs Verification & Onboarding)**:
   - **Flipkart**: Flipkart Seller Hub / Marketplace Developer Portal (`https://seller.flipkart.com` / API portal) — requires registered seller/partner account, App ID/Secret (OAuth2 client credentials / authorization code), and partner onboarding approval. Official public self-serve developer docs are limited; direct partner onboarding is typically required *(cannot verify exact current API endpoints/scopes offline)*.
   - **Myntra**: Myntra Partner / Seller Portal (`https://partners.myntra.com`) — Myntra APIs (PPMP / Omni / Returns) are private B2B partner APIs requiring commercial brand/seller agreement and whitelist onboarding *(cannot verify exact public docs offline)*.
4. **MVP status**: **Post-MVP (Planned)**.
5. **Environment variables**: None exist in current code.

---

### 8. n8n Workflow Automation
1. **Exact purpose in TrueClaim**: Orchestrates initial sync, scheduled sync, webhook routing, retry/DLQ polling, automated investigation triggers, adaptive evidence collection, human-review escalation, and dispute dossier generation.
2. **Whether actual code currently uses it**: **Partially** — `GET /api/v1/integrations/n8n/contracts` returns 8 workflow contracts and metadata fields exist on `SyncJobModel` (`n8n_execution_id`) and `RequestMetadata` (`workflow_id`). **No `.json` n8n workflow export files exist in the repository**, and `TRUECLAIM_N8N_WEBHOOK_SHARED_SECRET` is not yet enforced in route handlers.
3. **Portal required**: Self-hosted n8n instance or n8n Cloud (`https://app.n8n.cloud`).
4. **Credentials required**: TrueClaim API base URL, Supabase JWT or service credential (`Authorization`, `X-Organization-ID`), shared webhook secret, plus email/Slack credentials for escalation notifications.
5. **Setup & docs**: https://docs.n8n.io/
6. **Free-tier & paid requirements**: Self-hosted Community Edition is free (infrastructure cost only); n8n Cloud has paid plans *(verify pricing at n8n.io/pricing)*.
7. **Verification/approval required**: None.
8. **MVP status**: **Mandatory** if relying on automated WF-03 scheduling/escalation.
9. **Exact environment variables**: `TRUECLAIM_N8N_INTEGRATION_ENABLED`, `TRUECLAIM_N8N_WEBHOOK_SHARED_SECRET` (unused in enforcement logic currently).

---

### 9. Email / Notification Services
1. **Exact purpose in TrueClaim**: Sending customer adaptive evidence requests, analyst escalation alerts, and Supabase Auth magic links/OTPs.
2. **Whether actual code currently uses it**: **No** — no SMTP, SendGrid, Resend, or SES SDK exists in `backend-trueclaim/requirements.txt` or `app/`. (`frontend-trueclaim` currently uses a hardcoded demo OTP `482910` in `AuthContext.tsx`.)
3. **Portal / Credentials**: Resend (`resend.com`), SendGrid (`sendgrid.com`), or AWS SES — API key + verified sender domain (SPF/DKIM/DMARC).
4. **MVP status**: Optional in backend (handle via Supabase Auth SMTP + n8n email/Slack nodes).
5. **Environment variables**: None in current code.

---

### 10. Hosting, Deployment & File/Model Storage Providers
1. **Exact purpose in TrueClaim**:
   - Hosting for Next.js (`frontend-trueclaim`), FastAPI (`backend-trueclaim`), and n8n.
   - Object storage for customer/warehouse evidence files (`EvidenceRecordModel.storage_uri`) and trained ML/NLP model artifacts (`models/*.cbm`, `*.joblib`, fine-tuned Hugging Face checkpoints).
2. **Whether actual code currently uses it**: **No** — no `Dockerfile`, `docker-compose.yml`, `vercel.json`, `render.yaml`, `fly.toml`, or S3/Supabase Storage upload client exists in the repo. `EvidenceRecordModel` stores `storage_uri` as a string reference; `CatBoostReturnClassifier` and `MultilingualReturnNLPAnalyzer` read from local filesystem paths (`models/`).
3. **Options & docs**:
   - Next.js: Vercel (`https://vercel.com/docs`)
   - FastAPI (needs 2–4 GB+ RAM if running CatBoost + PyTorch/XLM-RoBERTa): Render, Railway, Fly.io, AWS ECS/App Runner, or Google Cloud Run.
   - Storage: Supabase Storage (`https://supabase.com/docs/guides/storage`) or AWS S3 / Cloudflare R2 for evidence media + model artifact sync on startup.
4. **MVP status**: **Mandatory** for production deployment.
5. **Environment variables**: `TRUECLAIM_HOST`, `TRUECLAIM_PORT`, `TRUECLAIM_CORS_ORIGINS`, `TRUECLAIM_MODELS_DIR`, `TRUECLAIM_NLP_LOCAL_MODEL_PATH`.

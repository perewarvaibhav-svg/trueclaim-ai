-- Supabase PostgreSQL schema for TrueClaim Core AI Backend & E-commerce Integration Layer
-- Apply in Supabase SQL Editor or via migrations. Never store plaintext OAuth tokens.

CREATE TABLE IF NOT EXISTS public.return_predictions (
    prediction_id TEXT PRIMARY KEY,
    return_id TEXT NOT NULL,
    customer_id TEXT NOT NULL,
    order_id TEXT NOT NULL,
    order_item_id TEXT NOT NULL,
    product_id TEXT NOT NULL,
    organization_id TEXT,
    model_version TEXT NOT NULL,
    prediction_status TEXT NOT NULL,
    predicted_class TEXT,
    class_probabilities JSONB,
    confidence DOUBLE PRECISION,
    recommended_action TEXT,
    expected_cost DOUBLE PRECISION,
    human_review_required BOOLEAN NOT NULL DEFAULT TRUE,
    nlp_findings JSONB NOT NULL DEFAULT '{}'::jsonb,
    response_payload JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_return_predictions_product_id ON public.return_predictions (product_id);
CREATE INDEX IF NOT EXISTS idx_return_predictions_org_id ON public.return_predictions (organization_id);

CREATE TABLE IF NOT EXISTS public.platform_connections (
    id TEXT PRIMARY KEY,
    organization_id TEXT NOT NULL,
    platform TEXT NOT NULL CHECK (platform IN ('shopify', 'woocommerce', 'amazon_sp_api')),
    store_identifier TEXT NOT NULL,
    store_domain TEXT,
    display_name TEXT,
    status TEXT NOT NULL CHECK (status IN ('pending_oauth', 'connected', 'disconnected', 'error', 'token_expired')),
    scopes JSONB NOT NULL DEFAULT '[]'::jsonb,
    encrypted_credentials TEXT,
    token_expires_at TIMESTAMPTZ,
    oauth_state TEXT,
    is_mock_connection BOOLEAN NOT NULL DEFAULT FALSE,
    platform_metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    last_synced_at TIMESTAMPTZ,
    last_error TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_platform_connections_org ON public.platform_connections (organization_id);
CREATE UNIQUE INDEX IF NOT EXISTS idx_platform_connections_org_store
    ON public.platform_connections (organization_id, platform, store_identifier);

CREATE TABLE IF NOT EXISTS public.sync_jobs (
    id TEXT PRIMARY KEY,
    connection_id TEXT NOT NULL REFERENCES public.platform_connections(id) ON DELETE CASCADE,
    organization_id TEXT NOT NULL,
    platform TEXT NOT NULL,
    job_type TEXT NOT NULL,
    status TEXT NOT NULL,
    records_fetched INTEGER NOT NULL DEFAULT 0,
    records_normalized INTEGER NOT NULL DEFAULT 0,
    records_analyzed INTEGER NOT NULL DEFAULT 0,
    records_failed INTEGER NOT NULL DEFAULT 0,
    cursor TEXT,
    retry_count INTEGER NOT NULL DEFAULT 0,
    max_retries INTEGER NOT NULL DEFAULT 3,
    error_message TEXT,
    n8n_execution_id TEXT,
    started_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_sync_jobs_conn ON public.sync_jobs (connection_id, created_at DESC);

CREATE TABLE IF NOT EXISTS public.webhook_events (
    id TEXT PRIMARY KEY,
    connection_id TEXT REFERENCES public.platform_connections(id) ON DELETE SET NULL,
    organization_id TEXT,
    platform TEXT NOT NULL,
    topic TEXT NOT NULL,
    external_event_id TEXT NOT NULL,
    idempotency_key TEXT NOT NULL UNIQUE,
    payload_hash TEXT NOT NULL,
    signature_verified BOOLEAN NOT NULL DEFAULT FALSE,
    status TEXT NOT NULL,
    normalized_return_id TEXT,
    prediction_id TEXT,
    error_message TEXT,
    received_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    processed_at TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS public.integration_audit_logs (
    id TEXT PRIMARY KEY,
    organization_id TEXT NOT NULL,
    actor_id TEXT,
    action TEXT NOT NULL,
    resource_type TEXT NOT NULL,
    resource_id TEXT NOT NULL,
    platform TEXT,
    request_id TEXT,
    details JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_audit_logs_org ON public.integration_audit_logs (organization_id, created_at DESC);

ALTER TABLE public.return_predictions
    ADD COLUMN IF NOT EXISTS request_payload JSONB;

CREATE TABLE IF NOT EXISTS public.investigations (
    id TEXT PRIMARY KEY,
    organization_id TEXT NOT NULL,
    return_id TEXT NOT NULL,
    prediction_id TEXT REFERENCES public.return_predictions(prediction_id) ON DELETE SET NULL,
    order_id TEXT,
    customer_id TEXT,
    product_id TEXT,
    status TEXT NOT NULL,
    trigger_reason TEXT NOT NULL,
    agent_execution_mode TEXT NOT NULL,
    llm_provider TEXT,
    llm_model TEXT,
    human_review_required BOOLEAN NOT NULL DEFAULT TRUE,
    assigned_reviewer_id TEXT,
    tool_trace JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    completed_at TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_investigations_org_return
    ON public.investigations (organization_id, return_id, created_at DESC);

CREATE TABLE IF NOT EXISTS public.investigation_reports (
    id TEXT PRIMARY KEY,
    investigation_id TEXT NOT NULL REFERENCES public.investigations(id) ON DELETE CASCADE,
    organization_id TEXT NOT NULL,
    return_id TEXT NOT NULL,
    agent_execution_mode TEXT NOT NULL,
    executive_summary TEXT NOT NULL,
    risk_assessment TEXT NOT NULL,
    supporting_signals JSONB NOT NULL DEFAULT '[]'::jsonb,
    mitigating_signals JSONB NOT NULL DEFAULT '[]'::jsonb,
    evidence_gaps JSONB NOT NULL DEFAULT '[]'::jsonb,
    recommended_next_steps JSONB NOT NULL DEFAULT '[]'::jsonb,
    escalation_recommended BOOLEAN NOT NULL DEFAULT FALSE,
    human_review_required BOOLEAN NOT NULL DEFAULT TRUE,
    raw_findings JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS public.evidence_records (
    id TEXT PRIMARY KEY,
    organization_id TEXT NOT NULL,
    return_id TEXT NOT NULL,
    prediction_id TEXT REFERENCES public.return_predictions(prediction_id) ON DELETE SET NULL,
    investigation_id TEXT REFERENCES public.investigations(id) ON DELETE SET NULL,
    evidence_type TEXT NOT NULL,
    source TEXT NOT NULL,
    title TEXT NOT NULL,
    description TEXT,
    storage_uri TEXT,
    sha256_checksum TEXT,
    inspection_outcome TEXT NOT NULL DEFAULT 'pending',
    inspector_id TEXT,
    inspector_notes TEXT,
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    captured_at TIMESTAMPTZ NOT NULL,
    inspected_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_evidence_records_org_return
    ON public.evidence_records (organization_id, return_id, captured_at ASC);

CREATE TABLE IF NOT EXISTS public.evidence_requests (
    id TEXT PRIMARY KEY,
    organization_id TEXT NOT NULL,
    return_id TEXT NOT NULL,
    prediction_id TEXT REFERENCES public.return_predictions(prediction_id) ON DELETE SET NULL,
    investigation_id TEXT REFERENCES public.investigations(id) ON DELETE SET NULL,
    evidence_type TEXT NOT NULL,
    priority TEXT NOT NULL DEFAULT 'medium',
    rationale TEXT NOT NULL,
    instructions TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    fulfilled_by_evidence_id TEXT REFERENCES public.evidence_records(id) ON DELETE SET NULL,
    due_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS public.dispute_dossiers (
    id TEXT PRIMARY KEY,
    organization_id TEXT NOT NULL,
    return_id TEXT NOT NULL,
    prediction_id TEXT REFERENCES public.return_predictions(prediction_id) ON DELETE SET NULL,
    investigation_id TEXT REFERENCES public.investigations(id) ON DELETE SET NULL,
    dossier_version TEXT NOT NULL DEFAULT '1.0.0',
    dossier_checksum TEXT NOT NULL,
    summary TEXT NOT NULL,
    return_context JSONB NOT NULL DEFAULT '{}'::jsonb,
    ai_assessment JSONB NOT NULL DEFAULT '{}'::jsonb,
    evidence_chain JSONB NOT NULL DEFAULT '[]'::jsonb,
    investigation_reports JSONB NOT NULL DEFAULT '[]'::jsonb,
    decision_history JSONB NOT NULL DEFAULT '[]'::jsonb,
    policy_statement TEXT NOT NULL,
    generated_by TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS public.fairness_outcomes (
    id TEXT PRIMARY KEY,
    organization_id TEXT NOT NULL,
    prediction_id TEXT NOT NULL REFERENCES public.return_predictions(prediction_id) ON DELETE CASCADE,
    return_id TEXT NOT NULL,
    predicted_class TEXT,
    recommended_action TEXT,
    predicted_abuse_probability DOUBLE PRECISION,
    actual_outcome TEXT NOT NULL,
    customer_segment TEXT NOT NULL DEFAULT 'standard',
    return_category TEXT NOT NULL DEFAULT 'general',
    return_channel TEXT NOT NULL DEFAULT 'portal',
    language TEXT NOT NULL DEFAULT 'unknown',
    reviewer_id TEXT NOT NULL,
    notes TEXT,
    is_false_positive BOOLEAN NOT NULL DEFAULT FALSE,
    is_synthetic BOOLEAN NOT NULL DEFAULT FALSE,
    reviewed_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS public.counterfactual_results (
    id TEXT PRIMARY KEY,
    organization_id TEXT NOT NULL,
    prediction_id TEXT REFERENCES public.return_predictions(prediction_id) ON DELETE SET NULL,
    return_id TEXT NOT NULL,
    is_counterfactual BOOLEAN NOT NULL DEFAULT TRUE,
    hypothetical_disclaimer TEXT NOT NULL,
    counterfactual_status TEXT NOT NULL,
    baseline_predicted_class TEXT,
    baseline_recommended_action TEXT,
    baseline_expected_cost DOUBLE PRECISION,
    baseline_probabilities JSONB,
    scenarios JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS public.decision_audit_history (
    id TEXT PRIMARY KEY,
    organization_id TEXT NOT NULL,
    return_id TEXT NOT NULL,
    prediction_id TEXT REFERENCES public.return_predictions(prediction_id) ON DELETE SET NULL,
    investigation_id TEXT REFERENCES public.investigations(id) ON DELETE SET NULL,
    event_type TEXT NOT NULL,
    actor_id TEXT NOT NULL,
    previous_action TEXT,
    new_action TEXT,
    rationale TEXT NOT NULL,
    details JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE OR REPLACE FUNCTION public.trueclaim_jwt_org_id() RETURNS TEXT
LANGUAGE sql STABLE AS $$
    SELECT COALESCE(
        auth.jwt() ->> 'organization_id',
        auth.jwt() -> 'app_metadata' ->> 'organization_id',
        auth.jwt() -> 'user_metadata' ->> 'organization_id'
    );
$$;

DO $$
DECLARE
    tbl TEXT;
    org_tables TEXT[] := ARRAY[
        'return_predictions',
        'platform_connections',
        'sync_jobs',
        'webhook_events',
        'integration_audit_logs',
        'investigations',
        'investigation_reports',
        'evidence_records',
        'evidence_requests',
        'dispute_dossiers',
        'fairness_outcomes',
        'counterfactual_results',
        'decision_audit_history'
    ];
BEGIN
    FOREACH tbl IN ARRAY org_tables LOOP
        EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY;', tbl);
        EXECUTE format('DROP POLICY IF EXISTS org_isolation_policy ON public.%I;', tbl);
        EXECUTE format(
            'CREATE POLICY org_isolation_policy ON public.%I
             USING (organization_id = public.trueclaim_jwt_org_id())
             WITH CHECK (organization_id = public.trueclaim_jwt_org_id());',
            tbl
        );
    END LOOP;
END $$;

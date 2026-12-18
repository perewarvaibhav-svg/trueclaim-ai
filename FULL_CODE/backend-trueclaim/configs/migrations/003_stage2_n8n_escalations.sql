-- Migration 003: Stage-2 n8n Workflow Definitions and Escalate Automation Records
-- Safe incremental migration after 002_investigation_evidence_fairness_rls.sql.

CREATE TABLE IF NOT EXISTS public.n8n_workflows (
    id TEXT PRIMARY KEY,
    organization_id TEXT NOT NULL,
    external_workflow_id TEXT,
    name TEXT NOT NULL,
    active BOOLEAN NOT NULL DEFAULT FALSE,
    node_count INTEGER NOT NULL DEFAULT 0,
    trigger_nodes JSONB NOT NULL DEFAULT '[]'::jsonb,
    ai_agent_nodes JSONB NOT NULL DEFAULT '[]'::jsonb,
    llm_nodes JSONB NOT NULL DEFAULT '[]'::jsonb,
    decision_nodes JSONB NOT NULL DEFAULT '[]'::jsonb,
    http_endpoints JSONB NOT NULL DEFAULT '[]'::jsonb,
    pinned_return_ids JSONB NOT NULL DEFAULT '[]'::jsonb,
    workflow_sha256 TEXT NOT NULL,
    summary TEXT NOT NULL,
    warnings JSONB NOT NULL DEFAULT '[]'::jsonb,
    workflow_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    uploaded_by TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_n8n_workflows_org
    ON public.n8n_workflows (organization_id, updated_at DESC);

CREATE TABLE IF NOT EXISTS public.escalation_automations (
    id TEXT PRIMARY KEY,
    organization_id TEXT NOT NULL,
    return_id TEXT NOT NULL,
    prediction_id TEXT REFERENCES public.return_predictions(prediction_id) ON DELETE SET NULL,
    investigation_id TEXT REFERENCES public.investigations(id) ON DELETE SET NULL,
    workflow_id TEXT REFERENCES public.n8n_workflows(id) ON DELETE SET NULL,
    n8n_execution_id TEXT,
    stage1_decision TEXT,
    stage1_abuse_probability DOUBLE PRECISION,
    verdict TEXT NOT NULL CHECK (verdict IN ('accept', 'reject')),
    verdict_confidence DOUBLE PRECISION NOT NULL,
    is_maybe_true BOOLEAN NOT NULL DEFAULT FALSE,
    is_confirmed_abusive BOOLEAN NOT NULL DEFAULT FALSE,
    why_escalated JSONB NOT NULL DEFAULT '[]'::jsonb,
    thorough_checks JSONB NOT NULL DEFAULT '[]'::jsonb,
    supporting_abuse_points JSONB NOT NULL DEFAULT '[]'::jsonb,
    accept_plausibility_points JSONB NOT NULL DEFAULT '[]'::jsonb,
    reasoning_summary TEXT NOT NULL,
    counterfactual_flipped BOOLEAN NOT NULL DEFAULT FALSE,
    agent_execution_mode TEXT NOT NULL,
    llm_provider TEXT,
    llm_model TEXT,
    raw_findings JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_escalation_automations_org_return
    ON public.escalation_automations (organization_id, return_id, created_at DESC);

DO $$
DECLARE
    tbl TEXT;
    s2_tables TEXT[] := ARRAY['n8n_workflows', 'escalation_automations'];
BEGIN
    FOREACH tbl IN ARRAY s2_tables LOOP
        EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY;', tbl);
        EXECUTE format('DROP POLICY IF EXISTS org_isolation_policy ON public.%I;', tbl);
        EXECUTE format(
            'CREATE POLICY org_isolation_policy ON public.%I
             USING (organization_id = public.returniq_jwt_org_id())
             WITH CHECK (organization_id = public.returniq_jwt_org_id());',
            tbl
        );
    END LOOP;
END $$;

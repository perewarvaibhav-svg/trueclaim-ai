import { getDemoSession } from "@/services/demo-auth";

const DEFAULT_API_BASE = process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000";
const DEFAULT_ORG_ID = process.env.NEXT_PUBLIC_ORGANIZATION_ID ?? "org_saffron_retail";
const SETTINGS_STORAGE_KEY = "returniq-workspace-settings";

export type WorkspaceSettings = {
  apiBaseUrl: string;
  organizationId: string;
  displayName: string;
  compactTables: boolean;
  reduceMotion: boolean;
  theme: string;
};

export function getWorkspaceSettings(): WorkspaceSettings {
  const defaults: WorkspaceSettings = {
    apiBaseUrl: DEFAULT_API_BASE,
    organizationId: DEFAULT_ORG_ID,
    displayName: "ReturnIQ Reviewer",
    compactTables: false,
    reduceMotion: false,
    theme: "Light",
  };
  if (typeof window === "undefined") return defaults;
  try {
    const raw = window.localStorage.getItem(SETTINGS_STORAGE_KEY);
    if (!raw) return defaults;
    const parsed = JSON.parse(raw) as Partial<WorkspaceSettings>;
    return {
      apiBaseUrl: parsed.apiBaseUrl?.trim() || defaults.apiBaseUrl,
      organizationId: parsed.organizationId?.trim() || defaults.organizationId,
      displayName: parsed.displayName?.trim() || defaults.displayName,
      compactTables: Boolean(parsed.compactTables),
      reduceMotion: Boolean(parsed.reduceMotion),
      theme: parsed.theme || defaults.theme,
    };
  } catch {
    return defaults;
  }
}

export function saveWorkspaceSettings(next: Partial<WorkspaceSettings>): WorkspaceSettings {
  const merged = { ...getWorkspaceSettings(), ...next };
  if (typeof window !== "undefined") {
    window.localStorage.setItem(SETTINGS_STORAGE_KEY, JSON.stringify(merged));
    window.dispatchEvent(new Event("returniq-settings-change"));
  }
  return merged;
}

async function apiFetch<T>(path: string, init?: RequestInit): Promise<T> {
  const settings = getWorkspaceSettings();
  const base = settings.apiBaseUrl.replace(/\/+$/, "");
  const session = typeof window !== "undefined" ? getDemoSession() : null;
  const headers = new Headers(init?.headers);
  if (!headers.has("Content-Type") && init?.body) {
    headers.set("Content-Type", "application/json");
  }
  headers.set("X-Organization-ID", settings.organizationId);
  if (session?.email) {
    headers.set("X-Actor-ID", session.email);
  }
  const resp = await fetch(`${base}${path}`, {
    ...init,
    headers,
    cache: "no-store",
  });
  if (!resp.ok) {
    let detail = `HTTP ${resp.status}`;
    try {
      const errBody = await resp.json();
      detail = errBody?.error?.message || errBody?.detail || detail;
    } catch {
      // ignore non-json error body
    }
    throw new Error(detail);
  }
  return (await resp.json()) as T;
}

export type HealthStatus = {
  status: string;
  service: string;
  version: string;
  environment: string;
  runtime_mode: string;
  model_status: string;
  nlp_status: string;
  cost_matrix_loaded: boolean;
  persistence_backend: string;
  timestamp: string;
};

export type ModelInfo = {
  model_version: string;
  model_status: string;
  runtime_mode: string;
  is_trained: boolean;
  classes: string[];
  feature_names: string[];
  calibration_method: string | null;
  nlp_model_name: string;
  nlp_status: string;
  decision_engine_version: string;
  cost_matrix_version: string | null;
  evaluation_metrics: Record<string, unknown> | null;
  trained_at: string | null;
  llm_provider: string | null;
  llm_model: string | null;
  llm_fallback_models?: string[];
  llm_available_models?: string[];
  llm_configured: boolean;
  notes: string;
};

export type ScoredCase = {
  return_id: string;
  order_id: string;
  customer_id: string;
  product_id: string;
  category: string;
  sub_category: string;
  size_ordered: string;
  order_date: string;
  delivery_date: string;
  return_request_date: string;
  delivery_days: number;
  days_since_delivery: number;
  order_value_inr: number;
  item_price_inr: number;
  discount_pct: number;
  items_in_order: number;
  payment_method: string;
  fulfilment_centre: string;
  customer_tenure_days: number;
  prior_orders_count: number;
  prior_return_rate: number | null;
  customer_reason: string;
  city_tier: string | number;
  brand: string;
  title: string;
  fabric: string;
  fit_type: string;
  size_chart_mean_dev_cm: number;
  decision: "auto_approve" | "inspect" | "escalate";
  confidence: number;
  justification: string;
  predicted_class: string;
  prob_abusive: number;
  prob_genuine_quality: number;
  prob_genuine_fit: number;
  prob_genuine_wrong_item: number;
};

export type WorkspaceOverview = {
  connected: boolean;
  model_status: string;
  model_version: string;
  is_trained: boolean;
  runtime_mode: string;
  total_dataset_returns: number;
  total_train_returns: number;
  total_test_scored: number;
  live_predictions_count: number;
  pending_review_count: number;
  escalated_count: number;
  inspect_count: number;
  auto_approve_count: number;
  active_investigations_count: number;
  verified_outcomes_count: number;
  validation_metrics: {
    primary_score_without_size_chart: number | null;
    estimated_primary_score_with_size_chart: number | null;
    savings: number | null;
    fairness_score: number | null;
    average_precision: number | null;
    brier: number | null;
    ece_10_bins: number | null;
    multiclass_accuracy: number | null;
    flag_precision: number | null;
    flag_recall: number | null;
  };
  monthly_returns: { label: string; value: number }[];
  decision_distribution: { label: string; value: number }[];
  confidence_distribution: { label: string; value: number }[];
  complaint_distribution: { label: string; value: number }[];
  fulfilment_centres: {
    fulfilment_centre: string;
    city: string;
    region: string;
    total_returns: number;
    flagged_returns: number;
    flag_rate: number;
    avg_abuse_confidence: number;
    class_counts: Record<string, number>;
  }[];
  recent_cases: ScoredCase[];
};

export type ShapFeature = {
  feature: string;
  value: string | number | boolean | null;
  shap_value: number;
  impact_direction: "increases_risk" | "decreases_risk" | "neutral";
  description?: string | null;
};

export type CaseDetailResponse = {
  case: ScoredCase;
  payload: Record<string, unknown>;
  live_probabilities: Record<string, number> | null;
  shap_abusive: {
    explanation_status: string;
    is_mock: boolean;
    target_class: string | null;
    base_value: number | null;
    top_features: ShapFeature[];
    summary: string;
  } | null;
  shap_predicted: {
    explanation_status: string;
    target_class: string | null;
    top_features: ShapFeature[];
    summary: string;
  } | null;
  behavioural_indicators: { code: string; severity: string; description: string }[];
  evidence_records: Record<string, unknown>[];
  investigations: Record<string, unknown>[];
  audit_history: Record<string, unknown>[];
};

export type PredictionAnalyzeResponse = {
  prediction_id: string;
  model_version: string;
  prediction_status: string;
  is_mock: boolean;
  predicted_class: string | null;
  class_probabilities: {
    abusive: number;
    genuine_quality: number;
    genuine_fit: number;
    genuine_wrong_item: number;
  } | null;
  confidence: number | null;
  recommended_action: "auto_approve" | "inspect" | "escalate" | null;
  expected_cost: number | null;
  action_expected_costs: { action: string; expected_cost: number }[];
  human_review_required: boolean;
  policy_note: string;
  nlp_findings: {
    nlp_status: string;
    model_name: string;
    detected_language: string | null;
    script_type: string | null;
    text_length: number;
    word_count: number;
    inferred_reason_theme: string | null;
    nlp_risk_score: number | null;
    class_signal_scores: Record<string, number> | null;
    notes: string | null;
  };
  shap_explanations: {
    explanation_status: string;
    top_features: ShapFeature[];
    summary: string;
  };
};

export const apiClient = {
  getHealth: () => apiFetch<HealthStatus>("/health"),
  getModelInfo: () => apiFetch<ModelInfo>("/api/v1/model/info"),
  getWorkspaceOverview: () => apiFetch<WorkspaceOverview>("/api/v1/workspace/overview"),
  getWorkspaceCases: (params: {
    search?: string;
    decision?: string;
    category?: string;
    predicted_class?: string;
    limit?: number;
    offset?: number;
  }) => {
    const qs = new URLSearchParams();
    if (params.search) qs.set("search", params.search);
    if (params.decision && params.decision !== "all") qs.set("decision", params.decision);
    if (params.category && params.category !== "all") qs.set("category", params.category);
    if (params.predicted_class && params.predicted_class !== "all") qs.set("predicted_class", params.predicted_class);
    qs.set("limit", String(params.limit ?? 30));
    qs.set("offset", String(params.offset ?? 0));
    return apiFetch<{ cases: ScoredCase[]; total: number; categories: string[] }>(
      `/api/v1/workspace/cases?${qs.toString()}`,
    );
  },
  getWorkspaceCaseDetail: (returnId: string) =>
    apiFetch<CaseDetailResponse>(`/api/v1/workspace/cases/${encodeURIComponent(returnId)}`),
  analyzePrediction: (payload: Record<string, unknown>) =>
    apiFetch<PredictionAnalyzeResponse>("/api/v1/predictions/analyze", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  getWorkspaceAnalytics: (dateRange: string, interval: string) =>
    apiFetch<{
      total_filtered_returns: number;
      date_range: string;
      interval: string;
      trend: { label: string; value: number }[];
      categories: { label: string; value: number }[];
      performance: Record<string, unknown>;
    }>(`/api/v1/workspace/analytics?date_range=${encodeURIComponent(dateRange)}&interval=${encodeURIComponent(interval)}`),
  getExportCsvUrl: () => {
    const base = getWorkspaceSettings().apiBaseUrl.replace(/\/+$/, "");
    return `${base}/api/v1/workspace/export/predictions`;
  },
  getWorkspaceProducts: () =>
    apiFetch<{
      size_chart_top5: {
        rank: number;
        product_id: string;
        title: string;
        category: string;
        sub_category: string;
        brand: string;
        size_chart_id: string;
        fit_train: number;
        tot_train: number;
        fit_share_train: number;
        fit_kw_test: number;
        tot_test: number;
        size_chart_abs_dev_cm: number;
      }[];
      category_breakdown: { label: string; value: number }[];
      fit_signals: { label: string; value: number }[];
      top_fit_subcategories: { label: string; value: number }[];
      catalog_products: Record<string, unknown>[];
      total_catalog_products: number;
    }>("/api/v1/workspace/products"),
  getProductInsights: (productId: string) =>
    apiFetch<{
      product_id: string;
      insight_status: string;
      data_sufficiency: string;
      total_analyzed_returns: number;
      class_distribution: Record<string, number>;
      average_abuse_probability: number | null;
      dominant_genuine_issue: string | null;
      fit_issue_share: number | null;
      quality_defect_share: number | null;
      wrong_item_share: number | null;
      recommended_product_actions: string[];
      notes: string;
    }>(`/api/v1/products/${encodeURIComponent(productId)}/insights`),
  getSampleCustomers: () =>
    apiFetch<{
      customers: {
        customer_id: string;
        test_returns: number;
        prior_orders: number;
        prior_return_rate: number | null;
        city_tier: number | string;
        max_confidence: number;
      }[];
    }>("/api/v1/workspace/customers"),
  getCustomerProfile: (customerId: string) =>
    apiFetch<{
      customer_id: string;
      signup_date: string | null;
      city_tier: number | string | null;
      tenure_days: number | null;
      prior_orders_count: number | null;
      prior_return_rate: number | null;
      total_logged_returns: number;
      privacy_note: string;
      returns: Record<string, unknown>[];
    }>(`/api/v1/workspace/customers/${encodeURIComponent(customerId)}`),
  createInvestigation: (payload: Record<string, unknown>) =>
    apiFetch<Record<string, unknown>>("/api/v1/investigations", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  analyzeCounterfactuals: (payload: Record<string, unknown>) =>
    apiFetch<Record<string, unknown>>("/api/v1/counterfactuals/analyze", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  generateDossier: (payload: Record<string, unknown>) =>
    apiFetch<Record<string, unknown>>("/api/v1/dossiers/generate", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  askCopilot: (question: string, model?: string) =>
    apiFetch<{ answer: string; mode: string; model_used?: string | null; citations: string[] }>("/api/v1/workspace/copilot", {
      method: "POST",
      body: JSON.stringify(model ? { question, model } : { question }),
    }),
  getAuditTrail: () =>
    apiFetch<{
      events: {
        id: string;
        return_id: string;
        event_type: string;
        actor_id: string;
        previous_action: string | null;
        new_action: string | null;
        rationale: string;
        created_at: string;
      }[];
      investigations_count: number;
      predictions_count: number;
      model_version: string;
      trained_at: string | null;
    }>("/api/v1/workspace/audit-trail"),
  listIntegrations: () =>
    apiFetch<{
      platforms: {
        platform: string;
        display_name: string;
        oauth_supported: boolean;
        webhooks_supported: boolean;
        pii_restricted: boolean;
      }[];
    }>("/api/v1/integrations"),
  listConnections: () =>
    apiFetch<{ connections: Record<string, unknown>[]; total: number }>(
      "/api/v1/integrations/connections",
    ),
};

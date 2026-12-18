export type WorkspaceKey =
  | "overview"
  | "global-intelligence"
  | "investigation-studio"
  | "grievance-intelligence"
  | "analytics-reports"
  | "product-intelligence"
  | "customer-insights"
  | "ai-copilot"
  | "audit-trail"
  | "settings";

export type NavigationItem = {
  key: WorkspaceKey;
  href: string;
  label: string;
  abbreviation: string;
};

export type WorkspaceDefinition = {
  title: string;
  description: string;
};

export type ChartPoint = {
  label: string;
  value: number;
};

export type PreviewInvestigation = {
  id: string;
  category: string;
  region: string;
  status: "Needs review" | "In progress" | "Resolved";
  confidence: number;
  updated: string;
};

export type PreviewTimelineEvent = {
  date: string;
  title: string;
  description: string;
};

export type PreviewOrder = {
  id: string;
  date: string;
  category: string;
  status: string;
};

export type PreviewAuditEvent = {
  caseId: string;
  event: string;
  reviewer: string;
  statusChange: string;
  timestamp: string;
};

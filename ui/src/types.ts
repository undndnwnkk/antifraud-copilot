export type Status = "new" | "queued" | "in_review" | "approved" | "rejected";
export type Recommendation = "likely_fraud" | "needs_review" | "likely_legit";
export type Action = "approve" | "reject";

export const STATUSES: Status[] = ["new", "queued", "in_review", "approved", "rejected"];

export interface Summary {
  id: string;
  payment_id: string;
  client_id: string;
  rule: "amount_spike" | "new_device_at_night" | "burst";
  alert_ts: string;
  status: Status;
  created_at: string;
  updated_at: string;
  investigation_status: "completed" | "failed" | null;
  recommendation: Recommendation | null;
  scenario: string | null;
  risk_score: number | null;
  decision: Action | null;
}

export interface Evidence {
  ref: string;
  claim: string;
  payment_ids: string[];
}

export interface Dossier {
  recommendation: Recommendation;
  scenario: string;
  risk_score: number;
  summary: string;
  evidence: Evidence[];
  next_steps: string[];
}

export type Cell = string | number | boolean | null | Cell[] | { [key: string]: Cell };

export interface ToolResult {
  ref: string;
  tool: string;
  arguments: Record<string, Cell>;
  columns: string[];
  rows: Cell[][];
  truncated: boolean;
  source: "client_data" | "knowledge";
}

export interface Investigation {
  case_id: string;
  status: "completed" | "failed";
  dossier: Dossier | null;
  failure: string | null;
  model: string;
  steps: number;
  results: ToolResult[];
  cost_nano_usd: number | null;
  elapsed_ms: number;
}

export interface DecisionDetails {
  action: Action;
  analyst: string;
  comment: string;
  decided_at: string;
}

export interface Detail extends Summary {
  investigation: Investigation | null;
  decision_details: DecisionDetails | null;
}

export interface CaseList {
  cases: Summary[];
  limit: number;
  offset: number;
}

export interface Me {
  username: string;
  roles: string[];
}

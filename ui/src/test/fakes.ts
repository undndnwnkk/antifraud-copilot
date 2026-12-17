import { vi } from "vitest";

import { Api } from "../api";
import type { Detail, Investigation, Summary } from "../types";
import investigationJson from "./fixtures/investigation.json";

export const investigation = investigationJson as unknown as Investigation;

export const summary: Summary = {
  id: "8cfb1806-3186-5fe9-99a9-c63d90b5cf5b",
  payment_id: "691d3077-0db9-38a2-da47-b178a09a8a71",
  client_id: "b1fbb587-a514-b3fc-c809-a0b471a84189",
  rule: "amount_spike",
  alert_ts: "2026-11-15T23:06:00Z",
  status: "in_review",
  created_at: "2026-12-17T20:52:34Z",
  updated_at: "2026-12-17T21:00:00Z",
  investigation_status: "completed",
  recommendation: "likely_fraud",
  scenario: "ato",
  risk_score: 90,
  decision: null,
};

export function detail(changes: Partial<Detail> = {}): Detail {
  return { ...summary, investigation, decision_details: null, ...changes };
}

export function fakeApi(overrides: Partial<Record<keyof Api, unknown>> = {}): Api {
  const api = new Api("http://gateway/api", () => Promise.resolve("token"));
  return Object.assign(api, {
    me: vi.fn(() => Promise.resolve({ username: "analyst", roles: ["analyst"] })),
    listCases: vi.fn(() => Promise.resolve({ cases: [summary], limit: 50, offset: 0 })),
    getCase: vi.fn(() => Promise.resolve(detail())),
    requestInvestigation: vi.fn(() => Promise.resolve({ ...summary, status: "queued" })),
    decide: vi.fn(() => Promise.resolve(detail())),
    ...overrides,
  });
}

const groups = /\B(?=(\d{3})+(?!\d))/g;

export function formatKopecks(value: number | bigint): string {
  const kopecks = BigInt(value);
  const negative = kopecks < 0n;
  const abs = negative ? -kopecks : kopecks;
  const rubles = (abs / 100n).toString().replace(groups, " ");
  const rest = (abs % 100n).toString().padStart(2, "0");
  return `${negative ? "−" : ""}${rubles}.${rest} ₽`;
}

export function isMoneyColumn(column: string): boolean {
  return column.endsWith("_kopecks");
}

export function formatTime(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) {
    return iso;
  }
  return date.toISOString().replace("T", " ").slice(0, 16) + " UTC";
}

export function shortId(id: string): string {
  return id.slice(0, 8);
}

export const RULE_LABELS: Record<string, string> = {
  amount_spike: "Amount spike",
  new_device_at_night: "New device at night",
  burst: "Burst",
};

export const RECOMMENDATION_LABELS: Record<string, string> = {
  likely_fraud: "Likely fraud",
  needs_review: "Needs review",
  likely_legit: "Likely legit",
};

export const STATUS_LABELS: Record<string, string> = {
  new: "New",
  queued: "Queued for the agent",
  in_review: "In review",
  approved: "Approved",
  rejected: "Rejected",
};

import { RECOMMENDATION_LABELS, STATUS_LABELS } from "../format";
import type { Recommendation, Status } from "../types";

export function StatusBadge({ status }: { status: Status }) {
  return <span className={`badge status-${status}`}>{STATUS_LABELS[status] ?? status}</span>;
}

export function RecommendationBadge({ value }: { value: Recommendation | null }) {
  if (!value) {
    return <span className="muted">—</span>;
  }
  return <span className={`badge rec-${value}`}>{RECOMMENDATION_LABELS[value] ?? value}</span>;
}

export function RiskMeter({ score }: { score: number | null }) {
  if (score === null) {
    return <span className="muted">—</span>;
  }
  const level = score >= 70 ? "high" : score >= 40 ? "medium" : "low";
  return (
    <span className="risk" title={`Risk ${score} of 100`}>
      <span className={`risk-bar risk-${level}`} style={{ width: `${score}%` }} />
      <span className="risk-value">{score}</span>
    </span>
  );
}

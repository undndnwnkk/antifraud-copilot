import { useEffect, useState } from "react";

import { ApiError, type Api } from "../api";
import { RULE_LABELS, STATUS_LABELS, formatTime, shortId } from "../format";
import { STATUSES, type Status, type Summary } from "../types";
import { caseHref } from "../useHashRoute";
import { RecommendationBadge, RiskMeter, StatusBadge } from "./Badges";

const PAGE = 50;

export function Queue({ api }: { api: Api }) {
  const [status, setStatus] = useState<Status | undefined>("in_review");
  const [offset, setOffset] = useState(0);
  const [cases, setCases] = useState<Summary[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  const [version, setVersion] = useState(0);

  useEffect(() => {
    let active = true;
    api.listCases({ status, limit: PAGE, offset }).then(
      (page) => {
        if (active) {
          setCases(page.cases);
          setError(null);
        }
      },
      (err: unknown) => {
        if (active) {
          setError(err instanceof ApiError ? err.message : String(err));
        }
      },
    );
    return () => {
      active = false;
    };
  }, [api, status, offset, version]);

  const choose = (next: Status | undefined) => {
    setStatus(next);
    setOffset(0);
    setCases(null);
    setVersion((v) => v + 1);
  };

  return (
    <section>
      <div className="toolbar">
        <div className="tabs" role="tablist">
          {[undefined, ...STATUSES].map((s) => (
            <button
              key={s ?? "all"}
              role="tab"
              aria-selected={status === s}
              className={status === s ? "tab active" : "tab"}
              onClick={() => choose(s)}
            >
              {s ? STATUS_LABELS[s] : "All"}
            </button>
          ))}
        </div>
        <button className="secondary" onClick={() => setVersion((v) => v + 1)}>
          Refresh
        </button>
      </div>
      {error && <p className="error" role="alert">{error}</p>}
      {cases === null && !error && <p className="muted">Loading…</p>}
      {cases !== null && cases.length === 0 && <p className="muted">No cases here.</p>}
      {cases !== null && cases.length > 0 && !error && (
        <table className="cases">
          <thead>
            <tr>
              <th>Alert</th>
              <th>Rule</th>
              <th>Client</th>
              <th>Status</th>
              <th>Agent suggests</th>
              <th>Risk</th>
            </tr>
          </thead>
          <tbody>
            {cases.map((c) => (
              <tr key={c.id} onClick={() => (window.location.hash = caseHref(c.id))}>
                <td>
                  <a href={caseHref(c.id)}>{formatTime(c.alert_ts)}</a>
                </td>
                <td>{RULE_LABELS[c.rule] ?? c.rule}</td>
                <td className="mono">{shortId(c.client_id)}</td>
                <td>
                  <StatusBadge status={c.status} />
                </td>
                <td>
                  <RecommendationBadge value={c.recommendation} />
                </td>
                <td>
                  <RiskMeter score={c.risk_score} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <div className="pager">
        <button className="secondary" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))}>
          Previous
        </button>
        <span className="muted">
          {cases && cases.length > 0 ? `${offset + 1}–${offset + cases.length}` : ""}
        </span>
        <button
          className="secondary"
          disabled={cases === null || cases.length < PAGE}
          onClick={() => setOffset(offset + PAGE)}
        >
          Next
        </button>
      </div>
    </section>
  );
}

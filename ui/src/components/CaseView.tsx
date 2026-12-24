import { useCallback, useEffect, useState } from "react";

import { ApiError, type Api } from "../api";
import { RULE_LABELS, formatTime } from "../format";
import type { Detail, Investigation } from "../types";
import { RecommendationBadge, RiskMeter, StatusBadge } from "./Badges";
import { DecisionPanel } from "./DecisionPanel";
import { ToolResultTable } from "./ToolResultTable";

const POLL_MS = 5000;

function formatUsd(nano: number | null): string {
  if (nano === null || !Number.isFinite(nano) || nano < 0) {
    return "unknown";
  }
  const units = BigInt(Math.round(nano));
  const dollars = units / 1_000_000_000n;
  const fraction = ((units % 1_000_000_000n) / 100_000n).toString().padStart(4, "0");
  return `$${dollars}.${fraction}`;
}

function Dossier({ investigation }: { investigation: Investigation }) {
  const [open, setOpen] = useState<string | null>(null);
  const results = new Map(investigation.results.map((r) => [r.ref, r]));
  const dossier = investigation.dossier;
  return (
    <section className="dossier">
      <h2>Agent's dossier</h2>
      <p className="muted">
        {investigation.model}, {investigation.steps} steps, {(investigation.elapsed_ms / 1000).toFixed(1)} s, cost{" "}
        {formatUsd(investigation.cost_nano_usd)}
      </p>
      {investigation.status === "failed" && (
        <p className="error" role="alert">The investigation failed: {investigation.failure ?? "no reason given"}</p>
      )}
      {dossier && (
        <>
          <div className="verdict">
            <RecommendationBadge value={dossier.recommendation} />
            <span>scenario: {dossier.scenario}</span>
            <RiskMeter score={dossier.risk_score} />
          </div>
          <p className="summary">{dossier.summary}</p>
          <h3>Evidence</h3>
          <ol className="evidence">
            {dossier.evidence.map((e, i) => {
              const result = results.get(e.ref);
              const key = `${e.ref}-${i}`;
              return (
                <li key={key}>
                  <p>
                    <button
                      className="ref"
                      aria-expanded={open === key}
                      onClick={() => setOpen(open === key ? null : key)}
                    >
                      {e.ref}
                      {result ? ` · ${result.tool}` : ""}
                    </button>{" "}
                    {e.claim}
                  </p>
                  {open === key && result && <ToolResultTable result={result} highlight={new Set(e.payment_ids)} />}
                </li>
              );
            })}
          </ol>
          {dossier.next_steps.length > 0 && (
            <>
              <h3>Checks the agent suggests</h3>
              <ul>
                {dossier.next_steps.map((step, i) => (
                  <li key={i}>{step}</li>
                ))}
              </ul>
            </>
          )}
        </>
      )}
    </section>
  );
}

export function CaseView({ api, id, canDecide }: { api: Api; id: string; canDecide: boolean }) {
  const [detail, setDetail] = useState<Detail | null>(null);
  const [error, setError] = useState<string | null>(null);

  const [version, setVersion] = useState(0);
  const [answered, setAnswered] = useState(-1);
  const reload = useCallback(() => setVersion((v) => v + 1), []);
  const changed = useCallback(
    (d?: Detail) => {
      if (d) {
        setDetail(d);
      }
      reload();
    },
    [reload],
  );

  useEffect(() => {
    let active = true;
    api.getCase(id).then(
      (d) => {
        if (active) {
          setDetail(d);
          setError(null);
          setAnswered(version);
        }
      },
      (err: unknown) => {
        if (active) {
          setError(err instanceof ApiError ? err.message : String(err));
          setAnswered(version);
        }
      },
    );
    return () => {
      active = false;
    };
  }, [api, id, version]);

  useEffect(() => {
    if (detail?.status !== "queued" || answered !== version) {
      return;
    }
    const timer = window.setTimeout(reload, POLL_MS);
    return () => window.clearTimeout(timer);
  }, [detail?.status, answered, version, reload]);

  if (!detail) {
    return error ? (
      <section>
        <a href="#/">← Cases</a>
        <p className="error" role="alert">{error}</p>
      </section>
    ) : (
      <p className="muted">Loading…</p>
    );
  }
  return (
    <section>
      <a href="#/">← Cases</a>
      {error && (
        <p className="error" role="alert">
          {error} The case below may be out of date.
        </p>
      )}
      <header className="case-header">
        <h1>
          {RULE_LABELS[detail.rule] ?? detail.rule} <StatusBadge status={detail.status} />
        </h1>
        <dl>
          <dt>Alert</dt>
          <dd>{formatTime(detail.alert_ts)}</dd>
          <dt>Client</dt>
          <dd className="mono">{detail.client_id}</dd>
          <dt>Payment</dt>
          <dd className="mono">{detail.payment_id}</dd>
          <dt>Case</dt>
          <dd className="mono">{detail.id}</dd>
        </dl>
      </header>
      <div className="case-body">
        <div>
          {detail.investigation ? (
            <Dossier investigation={detail.investigation} />
          ) : (
            <p className="muted">
              {detail.status === "queued" ? "The agent is investigating this case…" : "No investigation yet."}
            </p>
          )}
        </div>
        <DecisionPanel api={api} detail={detail} canDecide={canDecide} onChange={changed} />
      </div>
    </section>
  );
}

import { useState } from "react";

import { ApiError, type Api } from "../api";
import { formatTime } from "../format";
import type { Action, Detail } from "../types";

interface Props {
  api: Api;
  detail: Detail;
  canDecide: boolean;
  onChange: (detail?: Detail) => void;
}

const ACTION_TEXT: Record<Action, string> = {
  approve: "Approve: the payment is legitimate",
  reject: "Reject: fraud confirmed",
};

const focusWhenShown = (element: HTMLElement | null) => element?.focus();

const outcomeUnknown = (err: unknown) => err instanceof ApiError && (err.status === 0 || err.status >= 500);
const caseMovedOn = (err: unknown) => err instanceof ApiError && err.status === 409;

export function DecisionPanel({ api, detail, canDecide, onChange }: Props) {
  const [comment, setComment] = useState("");
  const [asked, setAsked] = useState<{ action: Action; version: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const pending = asked?.version === detail.updated_at ? asked.action : null;
  const ask = (action: Action) => setAsked({ action, version: detail.updated_at });

  if (detail.decision_details) {
    const d = detail.decision_details;
    return (
      <aside className="panel decided">
        <h3>{d.action === "approve" ? "Approved" : "Rejected"}</h3>
        <p>
          by <strong>{d.analyst}</strong>, {formatTime(d.decided_at)}
        </p>
        {d.comment && <blockquote>{d.comment}</blockquote>}
      </aside>
    );
  }

  if (!canDecide) {
    return (
      <aside className="panel">
        <h3>Decision</h3>
        <p className="muted">Waiting for an analyst. You can read this case but not decide it.</p>
      </aside>
    );
  }

  const run = async (work: () => Promise<Detail | undefined>) => {
    setBusy(true);
    setError(null);
    try {
      const updated = await work();
      setAsked(null);
      onChange(updated);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : String(err));
      if (caseMovedOn(err) || outcomeUnknown(err)) {
        setAsked(null);
        onChange();
      }
    } finally {
      setBusy(false);
    }
  };

  return (
    <aside className="panel">
      <h3>Your decision</h3>
      <p className="muted">The agent only suggests. Only you approve or reject.</p>
      <label htmlFor="comment">Comment</label>
      <textarea
        id="comment"
        maxLength={1000}
        value={comment}
        onChange={(e) => setComment(e.target.value)}
        placeholder="What did you check?"
      />
      {pending === null ? (
        <div className="actions">
          <button className="approve" disabled={busy} onClick={() => ask("approve")}>
            Approve
          </button>
          <button className="reject" disabled={busy} onClick={() => ask("reject")}>
            Reject
          </button>
        </div>
      ) : (
        <div className="confirm" role="alertdialog" aria-label="Confirm decision" tabIndex={-1} ref={focusWhenShown}>
          <p>{ACTION_TEXT[pending]}?</p>
          <div className="actions">
            <button
              className={pending}
              disabled={busy}
              onClick={() => void run(() => api.decide(detail.id, pending, comment.trim(), detail.updated_at))}
            >
              Confirm
            </button>
            <button className="secondary" disabled={busy} onClick={() => setAsked(null)}>
              Cancel
            </button>
          </div>
        </div>
      )}
      <hr />
      <button
        className="secondary"
        disabled={busy || detail.status === "queued"}
        onClick={() => void run(() => api.requestInvestigation(detail.id).then(() => undefined))}
      >
        {detail.status === "queued"
          ? "The agent is on it"
          : detail.investigation
            ? "Investigate again"
            : "Ask the agent to investigate"}
      </button>
      {error && <p className="error" role="alert">{error}</p>}
    </aside>
  );
}

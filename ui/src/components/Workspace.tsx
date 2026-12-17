import { useEffect, useState } from "react";

import { ApiError, type Api } from "../api";
import type { Me } from "../types";
import { useHashRoute } from "../useHashRoute";
import { CaseView } from "./CaseView";
import { Queue } from "./Queue";

export function Workspace({ api, onSignOut }: { api: Api; onSignOut: () => void }) {
  const route = useHashRoute();
  const [me, setMe] = useState<Me | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api.me().then(setMe, (err: unknown) => setError(err instanceof ApiError ? err.message : String(err)));
  }, [api]);

  const canDecide = (me?.roles.includes("analyst") ?? false) && !(me?.roles.includes("agent") ?? false);
  return (
    <div className="app">
      <header className="topbar">
        <a href="#/" className="brand">
          Antifraud copilot
        </a>
        <span className="who">
          {me ? `${me.username} · ${me.roles.join(", ") || "no role"}` : ""}
          <button className="secondary" onClick={onSignOut}>
            Sign out
          </button>
        </span>
      </header>
      <main>
        {error && (
          <p className="error" role="alert">
            {error}
          </p>
        )}
        {me && (route.page === "case" ? <CaseView key={route.id} api={api} id={route.id} canDecide={canDecide} /> : <Queue api={api} />)}
      </main>
    </div>
  );
}

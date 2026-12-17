import type { User, UserManager } from "oidc-client-ts";
import { useEffect, useMemo, useState } from "react";

import { Api, ApiError } from "./api";
import { completeSignIn } from "./auth";
import { Workspace } from "./components/Workspace";
import { config } from "./config";

type State = { kind: "loading" } | { kind: "signed-out"; error?: string } | { kind: "signed-in"; user: User };

export function App({ manager }: { manager: UserManager }) {
  const [state, setState] = useState<State>({ kind: "loading" });

  useEffect(() => {
    completeSignIn(manager).then(
      (user) => setState(user ? { kind: "signed-in", user } : { kind: "signed-out" }),
      (err: unknown) => setState({ kind: "signed-out", error: `Sign-in failed: ${String(err)}` }),
    );
    const loaded = (user: User) => setState({ kind: "signed-in", user });
    const gone = () => setState({ kind: "signed-out", error: "Your session ended. Sign in again." });
    manager.events.addUserLoaded(loaded);
    manager.events.addUserSignedOut(gone);
    manager.events.addAccessTokenExpired(gone);
    return () => {
      manager.events.removeUserLoaded(loaded);
      manager.events.removeUserSignedOut(gone);
      manager.events.removeAccessTokenExpired(gone);
    };
  }, [manager]);

  const api = useMemo(
    () =>
      new Api(
        config.apiUrl,
        async () => {
          const user = await manager.getUser();
          if (!user || user.expired) {
            throw new ApiError(401, "Your session ended. Sign in again.");
          }
          return user.access_token;
        },
        undefined,
        () => {
          void manager.removeUser();
          setState({ kind: "signed-out", error: "Your session ended. Sign in again." });
        },
      ),
    [manager],
  );

  if (state.kind === "loading") {
    return <p className="center muted">Loading…</p>;
  }
  if (state.kind === "signed-out") {
    return (
      <div className="center login">
        <h1>Antifraud copilot</h1>
        <p className="muted">Case review for fraud analysts. The AI agent suggests; analysts decide.</p>
        {state.error && (
          <p className="error" role="alert">
            {state.error}
          </p>
        )}
        <button onClick={() => void manager.signinRedirect()}>Sign in with Keycloak</button>
      </div>
    );
  }
  return <Workspace api={api} onSignOut={() => void manager.signoutRedirect()} />;
}

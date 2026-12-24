import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { App } from "./App";
import { createUserManager } from "./auth";
import { config } from "./config";
import { detail, summary } from "./test/fakes";

const TOKEN_URL = `${config.authority}/protocol/openid-connect/token`;
const START = new Date("2026-12-24T10:00:00Z");
const MINUTE = 60_000;

interface Backend {
  renewals: number;
  tokenFailures: number;
  tokenDelayMs: number;
  keycloakDown: boolean;
  refused: boolean;
}

let backend: Backend;

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

async function answer(input: RequestInfo | URL): Promise<Response> {
  const url = input instanceof Request ? input.url : String(input);
  if (url.startsWith(config.authority) && backend.keycloakDown) {
    throw new TypeError("Failed to fetch");
  }
  if (url === `${config.authority}/.well-known/openid-configuration`) {
    return json({
      issuer: config.authority,
      authorization_endpoint: `${config.authority}/protocol/openid-connect/auth`,
      token_endpoint: TOKEN_URL,
      end_session_endpoint: `${config.authority}/protocol/openid-connect/logout`,
      jwks_uri: `${config.authority}/protocol/openid-connect/certs`,
    });
  }
  if (url === TOKEN_URL) {
    backend.renewals += 1;
    if (backend.refused) {
      return json({ error: "invalid_grant", error_description: "Token is not active" }, 400);
    }
    if (backend.tokenFailures > 0) {
      backend.tokenFailures -= 1;
      throw new TypeError("Failed to fetch");
    }
    await new Promise((resolve) => setTimeout(resolve, backend.tokenDelayMs));
    return json({
      access_token: `renewed-${backend.renewals}`,
      refresh_token: "refresh-2",
      token_type: "Bearer",
      expires_in: 300,
      scope: "openid profile",
    });
  }
  if (url === `${config.apiUrl}/me`) {
    return json({ username: "analyst", roles: ["analyst"] });
  }
  if (url.startsWith(`${config.apiUrl}/cases?`)) {
    return json({ cases: [summary], limit: 50, offset: 0 });
  }
  return json(detail());
}

function signedIn(): void {
  window.sessionStorage.setItem(
    `oidc.user:${config.authority}:${config.clientId}`,
    JSON.stringify({
      access_token: "first",
      refresh_token: "refresh-1",
      token_type: "Bearer",
      scope: "openid profile",
      profile: { sub: "anna" },
      expires_at: Math.floor(START.getTime() / 1000) + 300,
    }),
  );
}

const settle = (ms = 0) => act(() => vi.advanceTimersByTimeAsync(ms));

beforeEach(() => {
  backend = { renewals: 0, tokenFailures: 0, tokenDelayMs: 0, keycloakDown: false, refused: false };
  vi.useFakeTimers({ now: START });
  vi.stubGlobal("fetch", vi.fn(answer));
  window.sessionStorage.clear();
  window.history.replaceState({}, "", "/");
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  window.location.hash = "";
});

describe("an awake tab", () => {
  it("renews before the token expires and stays signed in", async () => {
    signedIn();
    render(<App manager={createUserManager()} />);
    for (let elapsed = 0; elapsed < 11 * MINUTE; elapsed += 1_000) {
      await settle(1_000);
    }
    expect(backend.renewals).toBeGreaterThan(1);
    expect(screen.getByRole("button", { name: "Refresh" })).toBeInTheDocument();
  });
});

describe("a laptop that slept 10 minutes (SSO idle is 30, the refresh token is still valid)", () => {
  it("renews the token when the analyst clicks before the 5 s oidc timer ticks", async () => {
    signedIn();
    render(<App manager={createUserManager()} />);
    await settle();
    expect(screen.getByRole("button", { name: "Refresh" })).toBeInTheDocument();

    vi.setSystemTime(START.getTime() + 10 * MINUTE);
    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    await settle();
    await settle(10_000);

    expect(backend.renewals).toBeGreaterThan(0);
    expect(screen.queryByText(/Your session ended/)).not.toBeInTheDocument();
  });

  it("keeps the comment being written while the token is renewed", async () => {
    signedIn();
    backend.tokenDelayMs = 200;
    window.location.hash = `#/cases/${summary.id}`;
    render(<App manager={createUserManager()} />);
    await settle();
    fireEvent.change(screen.getByLabelText("Comment"), { target: { value: "called the client, denies the purchase" } });

    vi.setSystemTime(START.getTime() + 10 * MINUTE);
    for (let elapsed = 0; elapsed < 7_000; elapsed += 50) {
      await settle(50);
    }

    expect(backend.renewals).toBe(1);
    expect(screen.getByLabelText("Comment")).toHaveValue("called the client, denies the purchase");
  });
});

describe("a short network failure at the moment of renewal", () => {
  it("does not end a session whose refresh token is valid", async () => {
    signedIn();
    backend.tokenFailures = 1;
    render(<App manager={createUserManager()} />);
    await settle();
    for (let elapsed = 0; elapsed < 6 * MINUTE; elapsed += 1_000) {
      await settle(1_000);
    }
    expect(screen.queryByText(/Your session ended/)).not.toBeInTheDocument();
    expect(backend.renewals).toBeGreaterThan(1);
  });
});

describe("a refresh token Keycloak no longer accepts", () => {
  it("ends the session and says so", async () => {
    signedIn();
    backend.refused = true;
    render(<App manager={createUserManager()} />);
    await settle();
    vi.setSystemTime(START.getTime() + 45 * MINUTE);
    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    await settle(1_000);
    expect(screen.getByRole("alert")).toHaveTextContent("Your session ended");
    expect(screen.queryByText("Amount spike")).not.toBeInTheDocument();
  });
});

describe("Keycloak is unreachable", () => {
  it("keeps the session and explains why a click failed", async () => {
    signedIn();
    render(<App manager={createUserManager()} />);
    await settle();
    backend.keycloakDown = true;
    vi.setSystemTime(START.getTime() + 10 * MINUTE);
    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    await settle(1_000);
    expect(screen.getByRole("alert")).toHaveTextContent("Keycloak does not answer");
    backend.keycloakDown = false;
    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    await settle(1_000);
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("tells the visitor that sign-in did not start", async () => {
    backend.keycloakDown = true;
    const manager = createUserManager();
    const started = vi.spyOn(manager, "signinRedirect").mockImplementation(() => Promise.reject(new Error("Failed to fetch")));
    render(<App manager={manager} />);
    await settle();
    fireEvent.click(screen.getByRole("button", { name: "Sign in with Keycloak" }));
    await settle(1_000);
    expect(started).toHaveBeenCalled();
    expect(screen.getByRole("alert")).toBeInTheDocument();
  });

  it("does not leave client data on screen after Sign out", async () => {
    signedIn();
    const manager = createUserManager();
    render(<App manager={manager} />);
    await settle();
    backend.keycloakDown = true;
    fireEvent.click(screen.getByRole("button", { name: "Sign out" }));
    await settle(1_000);
    expect(await manager.getUser()).toBeNull();
    expect(screen.queryByText("Amount spike")).not.toBeInTheDocument();
  });
});

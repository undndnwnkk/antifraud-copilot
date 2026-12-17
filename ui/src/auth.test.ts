import type { User, UserManager } from "oidc-client-ts";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { completeSignIn, isCallback } from "./auth";

function manager(overrides: Partial<Record<keyof UserManager, unknown>> = {}): UserManager {
  return {
    signinRedirectCallback: vi.fn(() => Promise.resolve({ expired: false } as unknown as User)),
    getUser: vi.fn(() => Promise.resolve(null)),
    signinSilent: vi.fn(() => Promise.resolve({ expired: false, access_token: "new" } as unknown as User)),
    removeUser: vi.fn(() => Promise.resolve()),
    ...overrides,
  } as unknown as UserManager;
}

function visit(path: string) {
  window.history.replaceState({}, "", path);
}

describe("isCallback", () => {
  it("knows a code or an error with a state", () => {
    expect(isCallback(new URL("http://ui/?code=c&state=s"))).toBe(true);
    expect(isCallback(new URL("http://ui/?error=access_denied&state=s"))).toBe(true);
    expect(isCallback(new URL("http://ui/?state=s"))).toBe(false);
    expect(isCallback(new URL("http://ui/?code=c"))).toBe(false);
  });
});

describe("completeSignIn", () => {
  beforeEach(() => {
    visit("/");
  });

  it("finishes the redirect once, even if StrictMode asks twice, and clears the query", async () => {
    visit("/?code=abc&state=xyz#/cases/1");
    const m = manager();
    const [first, second] = await Promise.all([completeSignIn(m), completeSignIn(m)]);
    expect(first).toBe(second);
    expect(m.signinRedirectCallback).toHaveBeenCalledTimes(1);
    expect(window.location.search).toBe("");
    expect(window.location.hash).toBe("#/cases/1");
  });

  it("surfaces an error from Keycloak and still clears the query", async () => {
    visit("/?error=access_denied&state=xyz");
    const m = manager({ signinRedirectCallback: vi.fn(() => Promise.reject(new Error("access_denied"))) });
    await expect(completeSignIn(m)).rejects.toThrow("access_denied");
    expect(window.location.search).toBe("");
  });

  it("drops the state Keycloak sends back after sign-out", async () => {
    visit("/?state=after-logout");
    const m = manager();
    await expect(completeSignIn(m)).resolves.toBeNull();
    expect(m.signinRedirectCallback).not.toHaveBeenCalled();
    expect(window.location.search).toBe("");
  });

  it("renews an expired session with the refresh token", async () => {
    const m = manager({ getUser: vi.fn(() => Promise.resolve({ expired: true } as unknown as User)) });
    await expect(completeSignIn(m)).resolves.toMatchObject({ access_token: "new" });
  });

  it("signs out when renewal fails", async () => {
    const m = manager({
      getUser: vi.fn(() => Promise.resolve({ expired: true } as unknown as User)),
      signinSilent: vi.fn(() => Promise.reject(new Error("login_required"))),
    });
    await expect(completeSignIn(m)).resolves.toBeNull();
    expect(m.removeUser).toHaveBeenCalled();
  });
});

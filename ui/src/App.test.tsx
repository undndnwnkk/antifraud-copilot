import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { UserManager } from "oidc-client-ts";
import { describe, expect, it, vi } from "vitest";

import { App } from "./App";

function manager(user: unknown = null) {
  const events = {
    addUserLoaded: vi.fn(),
    addUserSignedOut: vi.fn(),
    addAccessTokenExpiring: vi.fn(),
    addAccessTokenExpired: vi.fn(),
    removeUserLoaded: vi.fn(),
    removeUserSignedOut: vi.fn(),
    removeAccessTokenExpiring: vi.fn(),
    removeAccessTokenExpired: vi.fn(),
  };
  return {
    events,
    getUser: vi.fn(() => Promise.resolve(user)),
    removeUser: vi.fn(() => Promise.resolve()),
    signinRedirect: vi.fn(() => Promise.resolve()),
    signoutRedirect: vi.fn(() => Promise.resolve()),
  } as unknown as UserManager;
}

describe("App", () => {
  it("offers Keycloak sign-in to a visitor", async () => {
    const m = manager();
    render(<App manager={m} />);
    await userEvent.click(await screen.findByRole("button", { name: "Sign in with Keycloak" }));
    expect(m.signinRedirect).toHaveBeenCalled();
  });

  it("treats an expired session as signed out", async () => {
    render(<App manager={manager({ expired: true, access_token: "old" })} />);
    expect(await screen.findByRole("button", { name: "Sign in with Keycloak" })).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });
});

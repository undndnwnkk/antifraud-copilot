import { ErrorResponse, UserManager, WebStorageStateStore, type User } from "oidc-client-ts";

import { config } from "./config";

export function createUserManager(): UserManager {
  const origin = window.location.origin;
  return new UserManager({
    authority: config.authority,
    client_id: config.clientId,
    redirect_uri: `${origin}/`,
    post_logout_redirect_uri: `${origin}/`,
    response_type: "code",
    scope: "openid profile",
    automaticSilentRenew: false,
    userStore: new WebStorageStateStore({ store: window.sessionStorage }),
    stateStore: new WebStorageStateStore({ store: window.sessionStorage }),
  });
}

export function isCallback(url: URL): boolean {
  return url.searchParams.has("state") && (url.searchParams.has("code") || url.searchParams.has("error"));
}

function clearQuery(url: URL): void {
  window.history.replaceState({}, document.title, url.pathname + url.hash);
}

const renewals = new WeakMap<UserManager, Promise<User | null>>();

export function renew(manager: UserManager): Promise<User | null> {
  let running = renewals.get(manager);
  if (!running) {
    running = exchangeRefreshToken(manager).finally(() => renewals.delete(manager));
    renewals.set(manager, running);
  }
  return running;
}

async function exchangeRefreshToken(manager: UserManager): Promise<User | null> {
  const user = await manager.getUser();
  if (user?.refresh_token) {
    try {
      return await manager.signinSilent();
    } catch (err) {
      if (!(err instanceof ErrorResponse)) {
        throw err;
      }
    }
  }
  await manager.removeUser();
  return null;
}

export async function currentUser(manager: UserManager): Promise<User | null> {
  const user = await manager.getUser();
  return user?.expired ? renew(manager) : user;
}

const pending = new WeakMap<UserManager, Promise<User | null>>();

export function completeSignIn(manager: UserManager): Promise<User | null> {
  let result = pending.get(manager);
  if (!result) {
    result = finishSignIn(manager);
    pending.set(manager, result);
  }
  return result;
}

async function finishSignIn(manager: UserManager): Promise<User | null> {
  const url = new URL(window.location.href);
  if (isCallback(url)) {
    try {
      return await manager.signinRedirectCallback();
    } finally {
      clearQuery(url);
    }
  }
  if (url.searchParams.has("state")) {
    clearQuery(url);
  }
  return currentUser(manager);
}

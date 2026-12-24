export interface Settings {
  apiUrl: string;
  authority: string;
  clientId: string;
}

export function readSettings(env: Partial<Record<string, string>>): Settings {
  return {
    apiUrl: (env.VITE_API_URL ?? "http://localhost:8080/api").replace(/\/$/, ""),
    authority: env.VITE_OIDC_AUTHORITY ?? "http://localhost:8180/realms/antifraud",
    clientId: env.VITE_OIDC_CLIENT_ID ?? "analyst-ui",
  };
}

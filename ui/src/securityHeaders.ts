import type { Settings } from "./settings";

function origin(url: string): string {
  const parsed = new URL(url);
  if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
    throw new Error(`${url} is not an http(s) URL`);
  }
  return parsed.origin;
}

export function securityHeaders({ apiUrl, authority }: Settings): string {
  const api = origin(apiUrl);
  const keycloak = origin(authority);
  const policy = [
    "default-src 'self'",
    `connect-src 'self' ${api} ${keycloak}`,
    "frame-ancestors 'none'",
    "base-uri 'self'",
    `form-action 'self' ${keycloak}`,
  ].join("; ");
  return [
    "add_header X-Content-Type-Options nosniff always;",
    "add_header X-Frame-Options DENY always;",
    "add_header Referrer-Policy no-referrer always;",
    `add_header Content-Security-Policy "${policy}" always;`,
    "",
  ].join("\n");
}

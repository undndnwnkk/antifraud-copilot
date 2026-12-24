import { describe, expect, it } from "vitest";

import { securityHeaders } from "./securityHeaders";
import { readSettings } from "./settings";

describe("securityHeaders", () => {
  it("lets the page call the gateway and Keycloak it was built for", () => {
    const headers = securityHeaders(
      readSettings({
        VITE_API_URL: "http://localhost:18080/api",
        VITE_OIDC_AUTHORITY: "https://login.example.com/realms/antifraud",
      }),
    );
    expect(headers).toContain("connect-src 'self' http://localhost:18080 https://login.example.com;");
    expect(headers).toContain("form-action 'self' https://login.example.com\"");
    expect(headers).not.toContain("localhost:8080");
    expect(headers).not.toContain("localhost:8180");
  });

  it("keeps the default policy for the default ports", () => {
    expect(securityHeaders(readSettings({}))).toContain(
      'add_header Content-Security-Policy "default-src \'self\'; connect-src \'self\' http://localhost:8080 ' +
        "http://localhost:8180; frame-ancestors 'none'; base-uri 'self'; form-action 'self' http://localhost:8180\" always;",
    );
  });

  it.each(["", "/api", "localhost:8080/api"])("fails the build for the URL %j", (url) => {
    expect(() => securityHeaders(readSettings({ VITE_API_URL: url }))).toThrow();
  });
});

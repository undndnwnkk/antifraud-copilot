import { describe, expect, it, vi } from "vitest";

import { Api, ApiError } from "./api";

function respond(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

describe("Api", () => {
  it("sends the bearer token and the filters", async () => {
    const fetcher = vi.fn<typeof fetch>(() => Promise.resolve(respond(200, { cases: [], limit: 50, offset: 100 })));
    const api = new Api("http://gateway/api", () => Promise.resolve("t0k"), fetcher);
    await api.listCases({ status: "in_review", limit: 50, offset: 100 });
    const [url, init] = fetcher.mock.calls[0] ?? [];
    expect(url).toBe("http://gateway/api/cases?limit=50&offset=100&status=in_review");
    expect((init?.headers as Record<string, string>).Authorization).toBe("Bearer t0k");
  });

  it("posts a decision as JSON", async () => {
    const fetcher = vi.fn<typeof fetch>(() => Promise.resolve(respond(200, {})));
    const api = new Api("http://gateway/api", () => Promise.resolve("t"), fetcher);
    await api.decide("abc", "reject", "client confirmed", "2026-12-17T21:00:00.123456Z");
    const [url, init] = fetcher.mock.calls[0] ?? [];
    expect(url).toBe("http://gateway/api/cases/abc/decision");
    expect(init?.method).toBe("POST");
    expect(JSON.parse(init?.body as string)).toEqual({
      action: "reject",
      comment: "client confirmed",
      seen_updated_at: "2026-12-17T21:00:00.123456Z",
    });
  });

  it("turns error bodies into ApiError", async () => {
    const fetcher = vi.fn<typeof fetch>(() =>
      Promise.resolve(respond(409, { error: "decided", message: "case already decided" })),
    );
    const api = new Api("http://gateway/api", () => Promise.resolve("t"), fetcher);
    await expect(api.decide("abc", "approve", "", "2026-12-17T21:00:00Z")).rejects.toEqual(
      new ApiError(409, "case already decided"),
    );
  });

  it("reports an unreachable gateway", async () => {
    const fetcher = vi.fn<typeof fetch>(() => Promise.reject(new TypeError("Failed to fetch")));
    const api = new Api("http://gateway/api", () => Promise.resolve("t"), fetcher);
    await expect(api.me()).rejects.toMatchObject({ status: 0 });
  });
});

describe("Api on 401", () => {
  it("tells the app the session is gone", async () => {
    const onUnauthorized = vi.fn();
    const fetcher = vi.fn<typeof fetch>(() => Promise.resolve(respond(401, { error: "unauthorized", message: "a valid bearer token is required" })));
    const api = new Api("http://gateway/api", () => Promise.resolve("t"), fetcher, onUnauthorized);
    await expect(api.me()).rejects.toMatchObject({ status: 401 });
    expect(onUnauthorized).toHaveBeenCalled();
  });

  it("does not call the gateway without a token", async () => {
    const onUnauthorized = vi.fn();
    const fetcher = vi.fn<typeof fetch>();
    const api = new Api("http://gateway/api", () => Promise.reject(new Error("no user")), fetcher, onUnauthorized);
    await expect(api.me()).rejects.toMatchObject({ status: 401 });
    expect(fetcher).not.toHaveBeenCalled();
    expect(onUnauthorized).toHaveBeenCalled();
  });

  it("wraps an unreadable body", async () => {
    const fetcher = vi.fn<typeof fetch>(() => Promise.resolve(new Response("<html>", { status: 200 })));
    const api = new Api("http://gateway/api", () => Promise.resolve("t"), fetcher);
    await expect(api.me()).rejects.toBeInstanceOf(ApiError);
  });
});

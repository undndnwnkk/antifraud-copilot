import type { Action, CaseList, Detail, Me, Status, Summary } from "./types";

export class ApiError extends Error {
  readonly status: number;

  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

export type TokenSource = () => Promise<string>;

export interface ListQuery {
  status?: Status;
  limit: number;
  offset: number;
}

export class Api {
  private readonly baseUrl: string;
  private readonly token: TokenSource;
  private readonly fetcher: typeof fetch;

  private readonly onUnauthorized: () => void;

  constructor(
    baseUrl: string,
    token: TokenSource,
    fetcher: typeof fetch = fetch.bind(globalThis),
    onUnauthorized: () => void = () => undefined,
  ) {
    this.baseUrl = baseUrl;
    this.token = token;
    this.fetcher = fetcher;
    this.onUnauthorized = onUnauthorized;
  }

  private async request<T>(method: string, path: string, body?: unknown): Promise<T> {
    let token: string;
    try {
      token = await this.token();
    } catch (err) {
      const reason = err instanceof ApiError ? err : new ApiError(401, "Your session ended. Sign in again.");
      if (reason.status === 401) {
        this.onUnauthorized();
      }
      throw reason;
    }
    const headers: Record<string, string> = { Authorization: `Bearer ${token}` };
    if (body !== undefined) {
      headers["Content-Type"] = "application/json";
    }
    let response: Response;
    try {
      response = await this.fetcher(`${this.baseUrl}${path}`, {
        method,
        headers,
        body: body === undefined ? undefined : JSON.stringify(body),
      });
    } catch {
      throw new ApiError(0, "The gateway is unreachable.");
    }
    if (response.status === 401) {
      this.onUnauthorized();
    }
    if (!response.ok) {
      throw new ApiError(response.status, await errorMessage(response));
    }
    try {
      return (await response.json()) as T;
    } catch {
      throw new ApiError(response.status, "The gateway sent an unreadable answer.");
    }
  }

  me(): Promise<Me> {
    return this.request("GET", "/me");
  }

  listCases(query: ListQuery): Promise<CaseList> {
    const params = new URLSearchParams({ limit: String(query.limit), offset: String(query.offset) });
    if (query.status) {
      params.set("status", query.status);
    }
    return this.request("GET", `/cases?${params.toString()}`);
  }

  getCase(id: string): Promise<Detail> {
    return this.request("GET", `/cases/${encodeURIComponent(id)}`);
  }

  requestInvestigation(id: string): Promise<Summary> {
    return this.request("POST", `/cases/${encodeURIComponent(id)}/investigate`);
  }

  decide(id: string, action: Action, comment: string, seenUpdatedAt: string): Promise<Detail> {
    return this.request("POST", `/cases/${encodeURIComponent(id)}/decision`, {
      action,
      comment,
      seen_updated_at: seenUpdatedAt,
    });
  }
}

async function errorMessage(response: Response): Promise<string> {
  try {
    const body = (await response.json()) as { message?: unknown };
    if (typeof body.message === "string") {
      return body.message;
    }
  } catch {
    return `HTTP ${response.status}`;
  }
  return `HTTP ${response.status}`;
}

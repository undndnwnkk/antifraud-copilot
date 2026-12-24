import { act, fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "../api";
import type { Action, Detail } from "../types";
import { detail, fakeApi, investigation, summary } from "../test/fakes";
import { CaseView } from "./CaseView";

describe("CaseView", () => {
  it("shows the dossier and opens the data behind a claim", async () => {
    render(<CaseView api={fakeApi()} id={summary.id} canDecide />);
    expect(await screen.findByText("Agent's dossier")).toBeInTheDocument();
    expect(screen.getByText("Likely fraud")).toBeInTheDocument();
    expect(screen.getByText(/scenario: ato/)).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "E1 · client_history" }));
    const table = screen.getByRole("table");
    expect(within(table).getByText("55 700.60 ₽")).toBeInTheDocument();
    const marked = table.querySelectorAll("tr.marked");
    expect(marked.length).toBe(3);
  });

  it("says when the investigation failed", async () => {
    const failed = detail({
      investigation: { ...investigation, status: "failed", dossier: null, failure: "time budget of 300 s is used up" },
    });
    render(<CaseView api={fakeApi({ getCase: vi.fn(() => Promise.resolve(failed)) })} id={summary.id} canDecide />);
    expect(await screen.findByText(/time budget of 300 s is used up/)).toBeInTheDocument();
  });

  it("shows errors from the gateway", async () => {
    const api = fakeApi({ getCase: vi.fn(() => Promise.reject(new Error("case not found"))) });
    render(<CaseView api={api} id={summary.id} canDecide />);
    expect(await screen.findByText(/case not found/)).toBeInTheDocument();
  });
});

describe("CaseView polling", () => {
  it("polls while the agent works and stops when the dossier arrives", async () => {
    vi.useFakeTimers();
    try {
      const queued = detail({ status: "queued", investigation: null });
      const getCase = vi.fn().mockResolvedValueOnce(queued).mockResolvedValueOnce(queued).mockResolvedValue(detail());
      const { unmount } = render(<CaseView api={fakeApi({ getCase })} id={summary.id} canDecide />);
      await act(() => vi.advanceTimersByTimeAsync(0));
      expect(screen.getByText(/The agent is investigating/)).toBeInTheDocument();
      await act(() => vi.advanceTimersByTimeAsync(5000));
      await act(() => vi.advanceTimersByTimeAsync(5000));
      expect(screen.getByText("Agent's dossier")).toBeInTheDocument();
      const calls = getCase.mock.calls.length;
      await act(() => vi.advanceTimersByTimeAsync(20000));
      expect(getCase).toHaveBeenCalledTimes(calls);
      unmount();
    } finally {
      vi.useRealTimers();
    }
  });
});

const rejected = detail({
  status: "rejected",
  decision: "reject",
  decision_details: { action: "reject", analyst: "boris", comment: "client denies it", decided_at: "2026-12-17T21:03:23Z" },
});

async function decide(action: Action) {
  await userEvent.click(await screen.findByRole("button", { name: action === "approve" ? "Approve" : "Reject" }));
  await userEvent.click(screen.getByRole("button", { name: "Confirm" }));
}

describe("CaseView after a decision", () => {
  it.each([
    ["a colleague decided first", new ApiError(409, "case already decided")],
    ["the answer was lost behind a 502", new ApiError(502, "case-api is unavailable")],
    ["the connection dropped", new ApiError(0, "The gateway is unreachable.")],
  ])("shows the stored decision when %s", async (_, error) => {
    let stored = detail();
    const api = fakeApi({
      getCase: vi.fn(() => Promise.resolve(stored)),
      decide: vi.fn(() => {
        stored = rejected;
        return Promise.reject(error);
      }),
    });
    render(<CaseView api={api} id={summary.id} canDecide />);
    await decide("approve");
    expect(await screen.findByRole("heading", { name: "Rejected" })).toBeInTheDocument();
    expect(screen.getByText("boris")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Approve" })).not.toBeInTheDocument();
  });

  it("shows the decision from the answer even if the next read fails", async () => {
    const getCase = vi
      .fn()
      .mockResolvedValueOnce(detail())
      .mockRejectedValue(new ApiError(502, "case-api is unavailable"));
    render(<CaseView api={fakeApi({ getCase, decide: vi.fn(() => Promise.resolve(rejected)) })} id={summary.id} canDecide />);
    await decide("reject");
    expect(await screen.findByRole("heading", { name: "Rejected" })).toBeInTheDocument();
    expect(await screen.findByText(/case-api is unavailable/)).toBeInTheDocument();
    expect(getCase).toHaveBeenCalledTimes(2);
  });

  it("offers no buttons while the case is read again", async () => {
    const getCase = vi.fn().mockResolvedValueOnce(detail()).mockReturnValue(new Promise<Detail>(() => undefined));
    render(<CaseView api={fakeApi({ getCase, decide: vi.fn(() => Promise.resolve(rejected)) })} id={summary.id} canDecide />);
    await decide("reject");
    expect(screen.queryByRole("button", { name: "Approve" })).not.toBeInTheDocument();
  });
});

describe("CaseView polling on a bad network", () => {
  const queued = detail({ status: "queued", investigation: null });
  const settle = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));

  beforeEach(() => {
    vi.useFakeTimers();
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it("keeps the case and the comment when one poll fails", async () => {
    const getCase = vi
      .fn()
      .mockResolvedValueOnce(queued)
      .mockRejectedValueOnce(new ApiError(502, "case-api is unavailable"))
      .mockResolvedValue(queued);
    render(<CaseView api={fakeApi({ getCase })} id={summary.id} canDecide />);
    await settle(0);
    fireEvent.change(screen.getByLabelText("Comment"), { target: { value: "client called back" } });
    await settle(5000);
    expect(screen.getByRole("alert")).toHaveTextContent("case-api is unavailable");
    expect(screen.getByLabelText("Comment")).toHaveValue("client called back");
    await settle(5000);
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.getByLabelText("Comment")).toHaveValue("client called back");
  });

  it("waits for a slow answer instead of dropping it", async () => {
    let calls = 0;
    const getCase = vi.fn(() => {
      calls += 1;
      const [answer, delay] = calls === 1 ? [queued, 0] : [detail(), 6000];
      return new Promise<Detail>((resolve) => setTimeout(() => resolve(answer), delay));
    });
    render(<CaseView api={fakeApi({ getCase })} id={summary.id} canDecide />);
    await settle(0);
    await settle(5000);
    await settle(6000);
    expect(screen.getByText("Agent's dossier")).toBeInTheDocument();
    expect(getCase).toHaveBeenCalledTimes(2);
  });
});

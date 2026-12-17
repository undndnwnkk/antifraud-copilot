import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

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

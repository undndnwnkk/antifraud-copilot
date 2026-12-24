import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { ApiError } from "../api";
import { detail, fakeApi } from "../test/fakes";
import { DecisionPanel } from "./DecisionPanel";

describe("DecisionPanel", () => {
  it("lets an auditor read but not decide", () => {
    render(<DecisionPanel api={fakeApi()} detail={detail()} canDecide={false} onChange={vi.fn()} />);
    expect(screen.queryByRole("button", { name: "Approve" })).not.toBeInTheDocument();
    expect(screen.getByText(/not decide it/)).toBeInTheDocument();
  });

  it("asks for confirmation before a decision", async () => {
    const api = fakeApi();
    const onChange = vi.fn();
    render(<DecisionPanel api={api} detail={detail()} canDecide onChange={onChange} />);
    await userEvent.type(screen.getByLabelText("Comment"), "  called the client  ");
    await userEvent.click(screen.getByRole("button", { name: "Reject" }));
    expect(api.decide).not.toHaveBeenCalled();
    expect(screen.getByText("Reject: fraud confirmed?")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Confirm" }));
    expect(api.decide).toHaveBeenCalledWith(detail().id, "reject", "called the client", detail().updated_at);
    expect(onChange).toHaveBeenCalled();
  });

  it("sends approve for Approve", async () => {
    const api = fakeApi();
    render(<DecisionPanel api={api} detail={detail()} canDecide onChange={vi.fn()} />);
    await userEvent.click(screen.getByRole("button", { name: "Approve" }));
    expect(screen.getByText("Approve: the payment is legitimate?")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Confirm" }));
    expect(api.decide).toHaveBeenCalledWith(detail().id, "approve", "", detail().updated_at);
  });

  it("does not confirm when Enter is held on Approve", async () => {
    const api = fakeApi();
    render(<DecisionPanel api={api} detail={detail()} canDecide onChange={vi.fn()} />);
    screen.getByRole("button", { name: "Approve" }).focus();
    await userEvent.keyboard("{Enter>5/}");
    expect(screen.getByRole("alertdialog")).toHaveFocus();
    expect(api.decide).not.toHaveBeenCalled();
  });

  it("sends a decision once while the answer is on its way", async () => {
    const api = fakeApi({ decide: vi.fn(() => new Promise(() => undefined)) });
    render(<DecisionPanel api={api} detail={detail()} canDecide onChange={vi.fn()} />);
    await userEvent.click(screen.getByRole("button", { name: "Reject" }));
    await userEvent.dblClick(screen.getByRole("button", { name: "Confirm" }));
    expect(screen.getByRole("button", { name: "Confirm" })).toBeDisabled();
    expect(api.decide).toHaveBeenCalledTimes(1);
  });

  it("can cancel a decision", async () => {
    const api = fakeApi();
    render(<DecisionPanel api={api} detail={detail()} canDecide onChange={vi.fn()} />);
    await userEvent.click(screen.getByRole("button", { name: "Approve" }));
    await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(api.decide).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Approve" })).toBeInTheDocument();
  });

  it("shows a conflict from the server", async () => {
    const api = fakeApi({
      decide: vi.fn(() => Promise.reject(new ApiError(409, "case already decided"))),
    });
    const onChange = vi.fn();
    render(<DecisionPanel api={api} detail={detail()} canDecide onChange={onChange} />);
    await userEvent.click(screen.getByRole("button", { name: "Approve" }));
    await userEvent.click(screen.getByRole("button", { name: "Confirm" }));
    expect(await screen.findByText(/case already decided/)).toBeInTheDocument();
    expect(onChange).toHaveBeenCalled();
  });

  it("drops an open confirmation when a new dossier arrives, but keeps the comment", async () => {
    const api = fakeApi();
    const { rerender } = render(<DecisionPanel api={api} detail={detail()} canDecide onChange={vi.fn()} />);
    await userEvent.type(screen.getByLabelText("Comment"), "looks fine");
    await userEvent.click(screen.getByRole("button", { name: "Approve" }));
    expect(screen.getByRole("button", { name: "Confirm" })).toBeInTheDocument();

    const replaced = detail({ updated_at: "2026-12-17T21:05:00Z", recommendation: "likely_fraud" });
    rerender(<DecisionPanel api={api} detail={replaced} canDecide onChange={vi.fn()} />);
    expect(screen.queryByRole("button", { name: "Confirm" })).not.toBeInTheDocument();
    expect(screen.getByLabelText("Comment")).toHaveValue("looks fine");
  });

  it("shows the decision once made", () => {
    const decided = detail({
      status: "rejected",
      decision_details: { action: "reject", analyst: "anna", comment: "confirmed", decided_at: "2026-12-17T21:03:23Z" },
    });
    render(<DecisionPanel api={fakeApi()} detail={decided} canDecide onChange={vi.fn()} />);
    expect(screen.getByRole("heading", { name: "Rejected" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Approve" })).not.toBeInTheDocument();
  });

  it("asks the agent and waits while the case is queued", async () => {
    const api = fakeApi();
    const { rerender } = render(
      <DecisionPanel api={api} detail={detail({ investigation: null, status: "new" })} canDecide onChange={vi.fn()} />,
    );
    await userEvent.click(screen.getByRole("button", { name: "Ask the agent to investigate" }));
    expect(api.requestInvestigation).toHaveBeenCalledWith(detail().id);
    rerender(<DecisionPanel api={api} detail={detail({ status: "queued" })} canDecide onChange={vi.fn()} />);
    expect(screen.getByRole("button", { name: "The agent is on it" })).toBeDisabled();
  });
});

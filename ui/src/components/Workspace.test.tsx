import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { detail, fakeApi, summary } from "../test/fakes";
import { Workspace } from "./Workspace";

const OTHER = "11111111-2222-3333-4444-555555555555";

afterEach(() => {
  window.location.hash = "";
});

describe("Workspace", () => {
  it("gives an auditor no decision buttons", async () => {
    window.location.hash = `#/cases/${summary.id}`;
    const api = fakeApi({ me: vi.fn(() => Promise.resolve({ username: "olga", roles: ["auditor"] })) });
    render(<Workspace api={api} onSignOut={vi.fn()} />);
    expect(await screen.findByText("Agent's dossier")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Approve" })).not.toBeInTheDocument();
  });

  it("starts each case with an empty decision form", async () => {
    window.location.hash = `#/cases/${summary.id}`;
    const api = fakeApi({
      getCase: vi.fn((id: string) => Promise.resolve(detail({ id }))),
    });
    render(<Workspace api={api} onSignOut={vi.fn()} />);
    await userEvent.type(await screen.findByLabelText("Comment"), "about the first case");
    await userEvent.click(screen.getByRole("button", { name: "Reject" }));
    expect(screen.getByRole("alertdialog")).toBeInTheDocument();

    act(() => {
      window.location.hash = `#/cases/${OTHER}`;
      window.dispatchEvent(new HashChangeEvent("hashchange"));
    });
    expect(await screen.findByText(OTHER)).toBeInTheDocument();
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(screen.getByLabelText("Comment")).toHaveValue("");
  });
});

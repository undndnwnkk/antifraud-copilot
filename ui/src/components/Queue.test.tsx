import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { fakeApi } from "../test/fakes";
import { Queue } from "./Queue";

describe("Queue", () => {
  it("lists cases in review first and filters by status", async () => {
    const api = fakeApi();
    render(<Queue api={api} />);
    expect(await screen.findByText("2026-11-15 23:06 UTC")).toBeInTheDocument();
    expect(screen.getByText("Amount spike")).toBeInTheDocument();
    expect(api.listCases).toHaveBeenCalledWith({ status: "in_review", limit: 50, offset: 0 });

    await userEvent.click(screen.getByRole("tab", { name: "New" }));
    expect(api.listCases).toHaveBeenLastCalledWith({ status: "new", limit: 50, offset: 0 });
    await userEvent.click(screen.getByRole("tab", { name: "All" }));
    expect(api.listCases).toHaveBeenLastCalledWith({ status: undefined, limit: 50, offset: 0 });
  });

  it("loads the list again when the open tab is clicked", async () => {
    const api = fakeApi();
    render(<Queue api={api} />);
    await screen.findByText("2026-11-15 23:06 UTC");

    await userEvent.click(screen.getByRole("tab", { name: "In review" }));
    expect(await screen.findByText("2026-11-15 23:06 UTC")).toBeInTheDocument();
    expect(api.listCases).toHaveBeenCalledTimes(2);

    await userEvent.click(screen.getByRole("tab", { name: "New" }));
    await screen.findByText("2026-11-15 23:06 UTC");
    expect(api.listCases).toHaveBeenCalledTimes(3);
  });
});

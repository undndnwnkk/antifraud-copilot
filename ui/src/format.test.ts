import { describe, expect, it } from "vitest";

import { formatKopecks, formatTime, isMoneyColumn } from "./format";
import { parseHash } from "./useHashRoute";

describe("formatKopecks", () => {
  it("formats rubles and kopecks with integer math", () => {
    expect(formatKopecks(5570060)).toBe("55 700.60 ₽");
    expect(formatKopecks(5)).toBe("0.05 ₽");
    expect(formatKopecks(-120000)).toBe("−1 200.00 ₽");
    expect(formatKopecks(10_000_000_000_000n)).toBe("100 000 000 000.00 ₽");
  });

  it("knows money columns by name", () => {
    expect(isMoneyColumn("avg_check_kopecks")).toBe(true);
    expect(isMoneyColumn("payments_cnt")).toBe(false);
  });
});

describe("formatTime", () => {
  it("shows UTC minutes and keeps garbage as is", () => {
    expect(formatTime("2026-11-15T23:06:00Z")).toBe("2026-11-15 23:06 UTC");
    expect(formatTime("soon")).toBe("soon");
  });
});

describe("parseHash", () => {
  it("routes case ids and falls back to the queue", () => {
    expect(parseHash("#/cases/8cfb1806-3186-5fe9-99a9-c63d90b5cf5b")).toEqual({
      page: "case",
      id: "8cfb1806-3186-5fe9-99a9-c63d90b5cf5b",
    });
    expect(parseHash("#/cases/../admin")).toEqual({ page: "queue" });
    expect(parseHash("")).toEqual({ page: "queue" });
  });
});

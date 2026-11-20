import { describe, expect, it } from "vitest";

import {
  DASHBOARD_DEFAULT_FROM,
  DASHBOARD_DEFAULT_TO,
  defaultDashboardDateRange,
  toExclusiveApiEndDate,
} from "@/lib/dashboardDateRange";

describe("dashboardDateRange", () => {
  it("defaults to July 1 – November 30 2026 inclusive", () => {
    expect(defaultDashboardDateRange()).toEqual({
      from: "2026-07-01",
      to: "2026-11-30",
    });
    expect(DASHBOARD_DEFAULT_FROM).toBe("2026-07-01");
    expect(DASHBOARD_DEFAULT_TO).toBe("2026-11-30");
  });

  it("maps inclusive end dates to exclusive API boundaries", () => {
    expect(toExclusiveApiEndDate("2026-11-30")).toBe("2026-12-01");
    expect(toExclusiveApiEndDate("2026-07-01")).toBe("2026-07-02");
    expect(toExclusiveApiEndDate("2026-01-31")).toBe("2026-02-01");
  });
});

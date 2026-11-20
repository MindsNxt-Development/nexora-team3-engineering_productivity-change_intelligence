import { describe, expect, it } from "vitest";

import {
  extractDiscoverySummary,
  formatWorkflowDiscoveryWarning,
  isWorkflowDiscoveryWarningStatus,
  type DiscoveryRunSummary,
} from "@/types/workflowRegistry";

function summary(partial: Partial<DiscoveryRunSummary> = {}): DiscoveryRunSummary {
  return {
    discovery_ran: true,
    discovery_complete: false,
    discovery_truncated: true,
    discovery_rate_limited: false,
    discovery_status: "partial",
    catalogue_total: 5,
    repositories_inspected: 3,
    repositories_skipped: 1,
    repositories_failed: 1,
    workflows_discovered: 0,
    yaml_files_inspected: 0,
    skip_reasons: [],
    failure_reasons: [],
    stale_reconciliation_performed: false,
    warnings: [],
    ...partial,
  };
}

describe("formatWorkflowDiscoveryWarning", () => {
  it("returns a completion message for complete discovery", () => {
    const message = formatWorkflowDiscoveryWarning(
      summary({
        discovery_status: "complete",
        discovery_complete: true,
        discovery_truncated: false,
        repositories_skipped: 0,
        repositories_failed: 0,
        repositories_inspected: 5,
      }),
    );
    expect(message).toMatch(/completed/i);
    expect(message).toContain("5 of 5 repositories inspected");
    expect(message).toMatch(/high-confidence verified/i);
    expect(message).toMatch(/excluded from DORA/i);
  });

  it("includes repository counts and exclusion messaging for partial discovery", () => {
    const message = formatWorkflowDiscoveryWarning(summary());
    expect(message).toMatch(/uncertain or incomplete/i);
    expect(message).toContain("3 of 5 repositories inspected");
    expect(message).toContain("1 skipped");
    expect(message).toContain("1 could not be inspected");
    expect(message).toMatch(/excluded from DORA/i);
    expect(message).toMatch(/may be incomplete/i);
  });

  it("describes incomplete discovery when nothing was inspected", () => {
    const message = formatWorkflowDiscoveryWarning(
      summary({
        discovery_status: "incomplete",
        catalogue_total: 4,
        repositories_inspected: 0,
        repositories_skipped: 4,
        repositories_failed: 0,
      }),
    );
    expect(message).toMatch(/incomplete/i);
    expect(message).toContain("0 of 4 repositories inspected");
    expect(message).toMatch(/excluded from DORA/i);
  });
});

describe("isWorkflowDiscoveryWarningStatus", () => {
  it("treats partial, incomplete, and failed as warnings", () => {
    expect(isWorkflowDiscoveryWarningStatus("partial")).toBe(true);
    expect(isWorkflowDiscoveryWarningStatus("incomplete")).toBe(true);
    expect(isWorkflowDiscoveryWarningStatus("failed")).toBe(true);
    expect(isWorkflowDiscoveryWarningStatus("complete")).toBe(false);
    expect(isWorkflowDiscoveryWarningStatus(null)).toBe(false);
  });
});

describe("extractDiscoverySummary", () => {
  it("normalises optional discovery fields", () => {
    expect(
      extractDiscoverySummary({
        discovery_ran: true,
        discovery_complete: true,
        discovery_truncated: false,
        discovery_rate_limited: false,
        dora_uses_registry: true,
        warnings: ["note"],
      }),
    ).toEqual(
      expect.objectContaining({
        discovery_status: null,
        catalogue_total: 0,
        repositories_inspected: 0,
        warnings: ["note"],
      }),
    );
  });
});

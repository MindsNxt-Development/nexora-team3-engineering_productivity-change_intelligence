import { describe, expect, it } from "vitest";

import {
  buildRepositoryRows,
  doraBandDeploymentFrequency,
  doraBandLeadTime,
  formatRevisitValue,
  formatTimeAgo,
  isoWeekStart,
  presetDateRange,
  repositoryRowsToCsv,
  revisitHasNoFiles,
  weeklyChurnSeries,
} from "@/features/engineering-metrics/metricsDashboardUtils";
import * as dashboardUtils from "@/features/engineering-metrics/metricsDashboardUtils";
import type {
  DeploymentFrequencyMetric,
  FileRevisitRateMetric,
  LeadTimeForChangesMetric,
} from "@/types/engineeringMetrics";
import type { UnifiedRepositoryMetricResult } from "@/types/unifiedEngineeringMetrics";

describe("metricsDashboardUtils", () => {
  it("computes ISO week starts in UTC", () => {
    expect(isoWeekStart("2026-11-18T10:00:00Z")).toBe("2026-11-16");
    expect(isoWeekStart(null)).toBeNull();
  });

  it("derives preset ranges from the anchor date", () => {
    expect(presetDateRange("30d", "2026-11-30")).toEqual({ from: "2026-11-01", to: "2026-11-30" });
    expect(presetDateRange("90d", "2026-11-30")).toEqual({ from: "2026-09-02", to: "2026-11-30" });
    expect(presetDateRange("ytd", "2026-11-30")).toEqual({ from: "2026-01-01", to: "2026-11-30" });
    expect(presetDateRange("custom", "2026-11-30")).toBeNull();
  });

  it("keeps DORA bands for the two genuine DORA metrics", () => {
    expect(doraBandDeploymentFrequency(null)).toBeNull();
    expect(
      doraBandDeploymentFrequency({
        available: true,
        value: 14,
        frequency_per_day: 2,
      } as DeploymentFrequencyMetric),
    ).toBe("Elite");
    expect(doraBandLeadTime(null)).toBeNull();
    expect(doraBandLeadTime({ available: true, median: 4 } as LeadTimeForChangesMetric)).toBe(
      "High",
    );
  });

  it("exposes no DORA band helpers for the deployment-based proxy metrics", () => {
    expect("doraBandChangeFailureRate" in dashboardUtils).toBe(false);
    expect("doraBandRestore" in dashboardUtils).toBe(false);
  });

  it("formats File Revisit without treating zero touched files as 0%", () => {
    const base = {
      available: true,
      value: 0,
      unique_files_touched: 0,
      unique_files_revisited: 0,
      sample_complete: true,
    } as FileRevisitRateMetric;
    expect(revisitHasNoFiles(base)).toBe(true);
    expect(formatRevisitValue(base)).toBe("No data");
    const genuineZero = { ...base, unique_files_touched: 3 };
    expect(revisitHasNoFiles(genuineZero)).toBe(false);
    expect(formatRevisitValue(genuineZero)).toBe("0.0%");
    expect(formatRevisitValue({ ...base, unique_files_touched: 4, value: 25 })).toBe("25.0%");
    const incomplete = {
      ...base,
      available: false,
      value: null,
      unique_files_touched: 5,
      sample_complete: false,
    } as FileRevisitRateMetric;
    expect(revisitHasNoFiles(incomplete)).toBe(false);
    expect(formatRevisitValue(incomplete)).toBe("Unavailable");
    expect(formatRevisitValue(undefined)).toBe("Unavailable");
  });

  it("shows No data in the by-repository table when no files were touched", () => {
    const row = (revisit: Partial<FileRevisitRateMetric>, name: string) =>
      ({
        full_name: `o/${name}`,
        owner_login: "o",
        name,
        metrics: {
          file_revisit_rate: {
            available: true,
            value: 0,
            unique_files_touched: 0,
            unique_files_revisited: 0,
            sample_complete: true,
            ...revisit,
          },
        },
      }) as unknown as UnifiedRepositoryMetricResult;
    const rows = buildRepositoryRows(
      [
        row({}, "empty"),
        row({ unique_files_touched: 2 }, "zero"),
        row({ available: false, value: null, sample_complete: false }, "partial"),
      ],
      String,
    );
    expect(rows.map((r) => r.revisit)).toEqual(["No data", "0.0%", "—"]);
  });

  it("formats relative time", () => {
    const now = Date.parse("2026-11-17T12:00:00Z");
    expect(formatTimeAgo("2026-11-17T11:55:00Z", now)).toBe("5 min ago");
    expect(formatTimeAgo(undefined, now)).toBeNull();
  });

  it("buckets churn by merged week and escapes CSV cells", () => {
    expect(
      weeklyChurnSeries([
        { merged_at: "2026-11-16T10:00:00Z", size_available: true, churn: 5 },
        { merged_at: "2026-11-17T10:00:00Z", size_available: true, churn: 7 },
        { merged_at: "2026-11-17T10:00:00Z", size_available: false, churn: 99 },
      ] as never),
    ).toEqual([{ weekStart: "2026-11-16", value: 12 }]);
    expect(
      repositoryRowsToCsv([
        {
          fullName: 'a/"b"',
          ownerLogin: "a",
          name: "b",
          deploys: "1",
          leadTime: "2 h",
          failureRate: "—",
          churn: "3",
          revisit: "4%",
        },
      ]),
    ).toBe('Repository,Deploys,Lead Time,Failure Rate,Churn,Revisit\n"a/""b""",1,2 h,—,3,4%');
  });
});

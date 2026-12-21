import { describe, expect, it } from "vitest";

import {
  ALL_SELECTION,
  filterPullRequests,
  findPullRequest,
  listStateFromParams,
  listStateToParams,
  readinessPercent,
  reportPath,
  sanitizeSelection,
  summarizeReadiness,
} from "@/features/change-intelligence/changeIntelligenceDashboard";
import type { PocPullRequest, ReadinessStatusName } from "@/types/changeIntelligence";

function pullRequest(
  number: number,
  readiness: ReadinessStatusName,
  hierarchy: {
    organization_id?: string | null;
    organization_name?: string | null;
    team_id?: string | null;
    team_name?: string | null;
    project_id?: string | null;
    project_name?: string | null;
    employee_id?: string | null;
    employee_name?: string | null;
    title?: string;
    author?: string;
    task_title?: string;
  } = {},
): PocPullRequest {
  return {
    id: `repo:${number}`,
    pull_request_number: number,
    title: hierarchy.title ?? `Change ${number}`,
    repository_name: "shopcore/checkout",
    source_branch: "feature/checkout",
    target_branch: "main",
    author: hierarchy.author ?? "checkout-owner",
    created_at: "2026-03-02T09:00:00Z",
    state: "open",
    organization_id: hierarchy.organization_id ?? null,
    organization_name: hierarchy.organization_name ?? null,
    team_id: hierarchy.team_id ?? null,
    team_name: hierarchy.team_name ?? null,
    project_id: hierarchy.project_id ?? null,
    project_name: hierarchy.project_name ?? null,
    employee_id: hierarchy.employee_id ?? null,
    employee_name: hierarchy.employee_name ?? null,
    task_id: hierarchy.task_title ? `task-${number}` : null,
    task_title: hierarchy.task_title ?? null,
    files_changed: 1,
    lines_added: 1,
    lines_deleted: 0,
    readiness_status: readiness,
    risk_level: "low",
    risk_score: 10,
    last_run_at: "2026-03-02T09:00:00Z",
    report_generated_at: "2026-03-02T09:00:00Z",
    files: [],
    task: {
      task_id: hierarchy.task_title ? `task-${number}` : null,
      title: hierarchy.task_title ?? null,
      description: null,
      category: null,
      mapping_status: hierarchy.task_title ? "resolved" : "missing",
      mapping_method: hierarchy.task_title ? "explicit" : "none",
      mapping_explanation: hierarchy.task_title
        ? "Explicit mapping supplied."
        : "No explicit task mapping was supplied.",
      explicit_mapping: Boolean(hierarchy.task_title),
    },
    scope: {
      within_scope: hierarchy.task_title ? "in_scope" : null,
      summary: null,
      out_of_scope_paths: [],
      in_scope_paths: [],
      partially_related_paths: [],
      uncertain_paths: [],
      requirements_covered: [],
      requirements_not_covered: [],
      missing_evidence: [],
      other_tasks: [],
      declared_task_dependencies: [],
      task_requirements: [],
      files: [],
    },
    change_summary: null,
    impact: {
      available: false,
      status: "unavailable",
      status_explanation: null,
      coverage_gaps: [],
      explanation: null,
      edges: [],
      unresolved: [],
      limitations: [],
    },
    risk: {
      available: true,
      level: "low",
      score: 10,
      explanation: "Risk copied from the assessment.",
      coverage_ratio: 1,
      coverage_explanation: null,
      meets_minimum_coverage: true,
      unscored_dimensions: [],
      dimensions: [],
      limitations: [],
    },
    tests: [],
    validation: { available: false, explanation: null, checks: [], missing_evidence: [], limitations: [] },
    readiness: {
      available: true,
      status: readiness,
      summary: readiness,
      explanation: readiness,
      blockers: [],
      conditions: [],
      missing_evidence: [],
      rationale: [],
    },
    report_sections: [],
    stages: [],
    limitations: [],
  };
}

const shopcore = {
  organization_id: "org-shopcore",
  organization_name: "Shopcore",
  team_id: "team-checkout",
  team_name: "Checkout Team",
  project_id: "proj-checkout",
  project_name: "Shopcore Checkout",
  employee_id: "emp-mina",
  employee_name: "Mina S.",
  task_title: "Reserve inventory",
};

const catalog = [
  pullRequest(88, "conditionally_ready", shopcore),
  pullRequest(90, "not_ready", { ...shopcore, title: "Failed required check" }),
  pullRequest(89, "insufficient_evidence", { title: "Unmapped checkout change", author: "checkout-owner" }),
  pullRequest(12, "ready", {
    organization_id: "org-other",
    organization_name: "Northwind",
    team_id: "team-other",
    team_name: "Platform Team",
    project_id: "proj-other",
    project_name: "Platform",
    employee_id: "emp-ravi",
    employee_name: "Ravi",
    title: "Platform change",
    task_title: "Platform task",
  }),
];

describe("change intelligence hierarchy filters", () => {
  it("starts with every pull request when every filter is All", () => {
    expect(filterPullRequests(catalog, ALL_SELECTION, "").map((item) => item.pull_request_number)).toEqual([
      88, 90, 89, 12,
    ]);
  });

  it("filters by organisation without requiring the other filters", () => {
    const selection = sanitizeSelection(catalog, { ...ALL_SELECTION, organization: "org-shopcore" });
    expect(filterPullRequests(catalog, selection, "").map((item) => item.pull_request_number)).toEqual([
      88, 90,
    ]);
  });

  it("filters by team inside the selected organisation", () => {
    const selection = sanitizeSelection(catalog, {
      ...ALL_SELECTION,
      organization: "org-shopcore",
      team: "team-checkout",
    });
    expect(filterPullRequests(catalog, selection, "").map((item) => item.pull_request_number)).toEqual([
      88, 90,
    ]);
  });

  it("filters by project and employee", () => {
    const byProject = filterPullRequests(catalog, {
      ...ALL_SELECTION,
      organization: "org-shopcore",
      team: "team-checkout",
      project: "proj-checkout",
    }, "");
    const byEmployee = filterPullRequests(catalog, {
      ...ALL_SELECTION,
      organization: "org-shopcore",
      team: "team-checkout",
      project: "proj-checkout",
      employee: "emp-mina",
    }, "");
    expect(byProject.map((item) => item.pull_request_number)).toEqual([88, 90]);
    expect(byEmployee.map((item) => item.pull_request_number)).toEqual([88, 90]);
  });

  it("restores the broader set when a filter returns to All", () => {
    const shopcoreOnly = { ...ALL_SELECTION, organization: "org-shopcore", team: "team-checkout" };
    const restored = { ...shopcoreOnly, team: "all" };
    expect(filterPullRequests(catalog, restored, "")).toHaveLength(2);
    expect(filterPullRequests(catalog, ALL_SELECTION, "")).toHaveLength(4);
  });

  it("drops a team, project, and employee that do not belong to the new organisation", () => {
    const next = sanitizeSelection(catalog, {
      organization: "org-other",
      team: "team-checkout",
      project: "proj-checkout",
      employee: "emp-mina",
    });
    expect(next).toEqual({
      organization: "org-other",
      team: "all",
      project: "all",
      employee: "all",
    });
  });

  it("recalculates readiness counts from the filtered pull requests", () => {
    const shopcore = filterPullRequests(catalog, { ...ALL_SELECTION, organization: "org-shopcore" }, "");
    expect(summarizeReadiness(shopcore)).toMatchObject({
      total: 2,
      conditionally_ready: 1,
      not_ready: 1,
      ready: 0,
      insufficient_evidence: 0,
    });
    expect(readinessPercent(1, 2)).toBe(50);
  });

  it("searches inside the current hierarchy result", () => {
    const selection = { ...ALL_SELECTION, organization: "org-shopcore" };
    expect(filterPullRequests(catalog, selection, "failed").map((item) => item.pull_request_number)).toEqual([
      90,
    ]);
    expect(filterPullRequests(catalog, selection, "unmapped")).toEqual([]);
  });

  it("finds a pull request for the report route by its number", () => {
    expect(findPullRequest(catalog, "90")?.pull_request_number).toBe(90);
    expect(findPullRequest(catalog, "999")).toBeNull();
    expect(findPullRequest(catalog, "90abc")).toBeNull();
    expect(findPullRequest(catalog, undefined)).toBeNull();
    expect(reportPath(88)).toBe("/change-intelligence/pull-requests/88");
    expect(reportPath(88, { mode: "mock" })).toBe(
      "/change-intelligence/pull-requests/88?mode=mock",
    );
    expect(reportPath(7, { mode: "hybrid" })).toBe(
      "/change-intelligence/pull-requests/7?mode=hybrid",
    );
    expect(reportPath(7, { search: "?mode=hybrid&org=x" })).toBe(
      "/change-intelligence/pull-requests/7?mode=hybrid",
    );
    expect(
      reportPath(7, { mode: "hybrid", repository: "acme/checkout" }),
    ).toBe("/change-intelligence/pull-requests/7?mode=hybrid&repository=acme%2Fcheckout");
  });

  it("round-trips the list filters, search, and page through URL parameters", () => {
    const state = {
      selection: { ...ALL_SELECTION, organization: "org-shopcore", employee: "emp-mina" },
      query: "checkout",
      page: 2,
    };
    const params = listStateToParams(state);
    expect(params.toString()).toBe("org=org-shopcore&employee=emp-mina&q=checkout&page=2");
    expect(listStateFromParams(params)).toEqual(state);
  });

  it("omits defaults from the URL and ignores an invalid page", () => {
    expect(listStateToParams({ selection: ALL_SELECTION, query: "", page: 1 }).toString()).toBe("");
    expect(listStateFromParams(new URLSearchParams("page=-3&team="))).toEqual({
      selection: ALL_SELECTION,
      query: "",
      page: 1,
    });
  });

  it("keeps an unselected team from excluding pull requests", () => {
    const withTeam = filterPullRequests(
      catalog,
      { ...ALL_SELECTION, organization: "org-shopcore", team: "all" },
      "",
    );
    expect(withTeam.map((item) => item.pull_request_number)).toEqual([88, 90]);
  });
});

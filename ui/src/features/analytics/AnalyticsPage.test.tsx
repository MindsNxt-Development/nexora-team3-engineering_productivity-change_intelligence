import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import {
  AnalyticsPage,
  buildThroughputTrend,
  formatDurationHours,
} from "@/features/analytics/AnalyticsPage";
import * as analyticsApi from "@/services/analyticsApi";
import * as githubApi from "@/services/githubIntegrationApi";
import * as repositoryApi from "@/services/repositoryApi";
import type { UnifiedPrWorkflowAnalyticsResponse } from "@/types/analytics";
import type {
  CatalogueRepository,
  GitHubStatus,
  UnifiedRepositoryCatalogue,
} from "@/types/github";

vi.mock("@/services/githubIntegrationApi");
vi.mock("@/services/repositoryApi");
vi.mock("@/services/analyticsApi");

const connectedStatus: GitHubStatus = {
  connected: true,
  connection_status: "connected",
  organisation: "acme-org",
  organisation_name: "Acme Organisation",
  account_login: "octocat",
  membership_verified: true,
  last_validated_at: "2026-11-08T12:00:00+00:00",
  message: "GitHub organisation is connected.",
};

const disconnectedStatus: GitHubStatus = {
  connected: false,
  connection_status: "disconnected",
  organisation: null,
  organisation_name: null,
  account_login: null,
  membership_verified: false,
  last_validated_at: null,
  message: "GitHub organisation is not connected.",
};

const repo: CatalogueRepository = {
  id: 1,
  name: "alpha",
  full_name: "acme-org/alpha",
  owner_login: "acme-org",
  description: "Alpha",
  html_url: "https://github.com/acme-org/alpha",
  private: false,
  visibility: "public",
  default_branch: "main",
  language: "TypeScript",
  created_at: null,
  updated_at: null,
  pushed_at: null,
  archived: false,
  disabled: false,
  fork: false,
  stargazers_count: 0,
  forks_count: 0,
  accessible_via: ["conn-a"],
  organisations: ["acme-org"],
};

const betaRepo: CatalogueRepository = {
  ...repo,
  id: 2,
  name: "beta",
  full_name: "beta-org/beta",
  owner_login: "beta-org",
  organisations: ["beta-org"],
  accessible_via: ["conn-b"],
};

function catalogueResponse(
  repositories: CatalogueRepository[] = [repo, betaRepo],
): UnifiedRepositoryCatalogue {
  return {
    repositories,
    total_repositories: repositories.length,
    connection_results: [],
    discovery_complete: true,
    truncated: false,
    warnings: [],
    message: "ok",
  };
}

function analyticsResponse(
  overrides: Partial<UnifiedPrWorkflowAnalyticsResponse> = {},
): UnifiedPrWorkflowAnalyticsResponse {
  const asOf = "2024-06-08T00:00:00+00:00";
  return {
    scope: {
      organisation: null,
      repository: null,
      selected_repository_count: 1,
      successful_repository_count: 1,
      failed_repository_count: 0,
      catalogue_repository_count: 2,
      catalogue_discovery_complete: true,
      catalogue_truncated: false,
    },
    range_from: "2024-06-01T00:00:00+00:00",
    range_to: "2024-06-08T00:00:00+00:00",
    as_of: asOf,
    data_freshness: "live_github",
    open_pr_age: {
      open_count: 2,
      draft_count: 1,
      ready_count: 1,
      median_age_hours: 36,
      buckets: [
        { label: "<1d", min_hours: 0, max_hours: 24, count: 0, draft_count: 0, ready_count: 0 },
        { label: "1–3d", min_hours: 24, max_hours: 72, count: 2, draft_count: 1, ready_count: 1 },
        { label: "3–7d", min_hours: 72, max_hours: 168, count: 0, draft_count: 0, ready_count: 0 },
        { label: ">7d", min_hours: 168, max_hours: null, count: 0, draft_count: 0, ready_count: 0 },
      ],
      meta: {
        sample_size: 2,
        excluded_count: 0,
        excluded_missing_data: 0,
        excluded_drafts: null,
        excluded_self_reviews: null,
        excluded_pending_reviews: null,
        size_unknown: null,
        basis: "created_at",
        unit: "hours",
        as_of: asOf,
        available: true,
        unavailable_reason: null,
        sample_complete: true,
      },
    },
    pr_size: {
      average_additions: 10,
      average_deletions: 2,
      average_changed_files: 3,
      average_lines_touched: 12,
      meta: {
        sample_size: 1,
        excluded_count: 0,
        excluded_missing_data: 0,
        excluded_drafts: null,
        excluded_self_reviews: null,
        excluded_pending_reviews: null,
        size_unknown: 0,
        basis: "pull_request_detail",
        unit: "lines_and_files",
        as_of: asOf,
        available: true,
        unavailable_reason: null,
        sample_complete: true,
      },
    },
    throughput: {
      count: 1,
      meta: {
        sample_size: 1,
        excluded_count: 0,
        excluded_missing_data: 0,
        excluded_drafts: null,
        excluded_self_reviews: null,
        excluded_pending_reviews: null,
        size_unknown: null,
        basis: "merged_at",
        unit: "pull_requests",
        as_of: asOf,
        available: true,
        unavailable_reason: null,
        sample_complete: true,
      },
    },
    cycle_time: {
      median_hours: 48,
      mean_hours: 48,
      primary_count: 0,
      fallback_count: 1,
      meta: {
        sample_size: 1,
        excluded_count: 0,
        excluded_missing_data: 0,
        excluded_drafts: null,
        excluded_self_reviews: null,
        excluded_pending_reviews: null,
        size_unknown: null,
        basis: "created_at",
        unit: "hours",
        as_of: asOf,
        available: true,
        unavailable_reason: null,
        sample_complete: true,
      },
    },
    time_to_first_review: {
      median_hours: null,
      mean_hours: null,
      primary_count: 0,
      fallback_count: 0,
      meta: {
        sample_size: 0,
        excluded_count: 1,
        excluded_missing_data: 1,
        excluded_drafts: null,
        excluded_self_reviews: 0,
        excluded_pending_reviews: 0,
        size_unknown: null,
        basis: "created_at",
        unit: "hours",
        as_of: asOf,
        available: false,
        unavailable_reason: "No qualifying submitted reviews were found.",
        sample_complete: true,
      },
    },
    review_activity: {
      submitted_review_count: 2,
      approved_review_count: 1,
      changes_requested_count: 1,
      unique_reviewer_count: 2,
      meta: {
        sample_size: 2,
        excluded_count: 0,
        excluded_missing_data: 0,
        excluded_drafts: null,
        excluded_self_reviews: null,
        excluded_pending_reviews: 0,
        size_unknown: null,
        basis: "pull_request_reviews",
        unit: "reviews",
        as_of: asOf,
        available: true,
        unavailable_reason: null,
        sample_complete: true,
      },
    },
    pull_requests: [
      {
        number: 3,
        title: "Ship analytics",
        state: "closed",
        draft: false,
        user_login: "octocat",
        html_url: "https://github.com/acme-org/alpha/pull/3",
        created_at: "2024-06-01T00:00:00Z",
        merged_at: "2024-06-03T00:00:00Z",
        closed_at: "2024-06-03T00:00:00Z",
        additions: 10,
        deletions: 2,
        changed_files: 3,
        lines_touched: 12,
        open_age_hours: null,
        cycle_time_hours: 48,
        cycle_time_basis: "created_at",
        cycle_time_fallback: true,
        time_to_first_review_hours: null,
        time_to_first_review_basis: null,
        time_to_first_review_fallback: null,
        ready_for_review_at: "2024-06-01T00:00:00Z",
        submitted_review_count: 0,
        first_review_at: null,
        reopen_count: 1,
        reopened_at_least_once: true,
        reopening_data_available: true,
        review_request_wait_median_hours: 2,
        matched_review_request_count: 1,
        unmatched_review_count: 0,
        review_request_data_available: true,
        included_in: ["throughput", "cycle_time", "pr_size", "reopening", "review_request_wait"],
        owner: "acme-org",
        repo: "alpha",
        full_name: "acme-org/alpha",
      },
    ],
    repository_results: [
      {
        full_name: "acme-org/alpha",
        owner_login: "acme-org",
        name: "alpha",
        status: "success",
        connection_id: "conn-a",
        sample_complete: true,
        truncated: false,
        error_code: null,
        error_message: null,
        warnings: [],
      },
    ],
    limits: {
      max_open_prs: 30,
      max_closed_prs: 30,
      max_closed_pages: 2,
      max_detail_fetches: 30,
      max_review_fetches: 30,
      max_timeline_prs: 30,
      max_timeline_pages: 2,
      github_requests_used: 8,
      truncated: false,
      truncation_notes: [],
    },
    review_request_wait: {
      median_hours: 2,
      mean_hours: 2,
      primary_count: 1,
      fallback_count: 0,
      matched_request_count: 1,
      unmatched_review_count: 0,
      ambiguous_match_count: 0,
      cancelled_request_excluded_count: 0,
      meta: {
        sample_size: 1,
        excluded_count: 0,
        excluded_missing_data: 0,
        excluded_drafts: null,
        excluded_self_reviews: null,
        excluded_pending_reviews: null,
        size_unknown: null,
        basis: "review_requested",
        unit: "hours",
        as_of: asOf,
        available: true,
        unavailable_reason: null,
        sample_complete: true,
      },
    },
    reopen_summary: {
      prs_reopened: 1,
      total_reopen_events: 1,
      sample_size: 2,
      sample_complete: false,
      excluded_unavailable: 1,
      available: true,
      unavailable_reason: null,
      notes: [],
    },
    timeline_enrichment: {
      enabled: true,
      prs_attempted: 3,
      prs_succeeded: 2,
      prs_failed: 1,
      prs_with_events: 1,
      prs_without_relevant_events: 1,
      pages_fetched: 2,
      pages_capped: 1,
      timeline_requests_used: 2,
      complete: false,
      notes: [],
    },
    warnings: [],
    partial: false,
    sample_complete: true,
    ...overrides,
  };
}

function mockConnectedCatalogue(
  repositories: CatalogueRepository[] = [repo, betaRepo],
  analytics: UnifiedPrWorkflowAnalyticsResponse = analyticsResponse(),
) {
  vi.mocked(githubApi.getGitHubStatus).mockResolvedValue(connectedStatus);
  vi.mocked(repositoryApi.getRepositoryCatalogue).mockResolvedValue(
    catalogueResponse(repositories),
  );
  vi.mocked(analyticsApi.getUnifiedPrWorkflowAnalytics).mockResolvedValue(analytics);
}

function renderPage() {
  return render(
    <MemoryRouter>
      <AnalyticsPage />
    </MemoryRouter>,
  );
}

describe("formatDurationHours", () => {
  it("formats short durations in minutes instead of 0.0 h", () => {
    expect(formatDurationHours(0.008055555555555555)).toBe("0.5 m");
    expect(formatDurationHours(0.025833333333333333)).toBe("1.6 m");
    expect(formatDurationHours(0.081667)).toBe("4.9 m");
    expect(formatDurationHours(0.5)).toBe("30 m");
  });

  it("formats multi-hour and multi-day values with hours precision", () => {
    expect(formatDurationHours(6.155278)).toBe("6.16 h");
    expect(formatDurationHours(48)).toBe("2.0 d (48.0 h)");
    expect(formatDurationHours(null)).toBe("Unavailable");
  });
});

describe("AnalyticsPage", () => {
  beforeEach(() => {
    vi.resetAllMocks();
  });

  it("prompts to connect when GitHub is disconnected", async () => {
    vi.mocked(githubApi.getGitHubStatus).mockResolvedValue(disconnectedStatus);
    renderPage();
    expect(await screen.findByText(/Connect a GitHub organisation/i)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Go to connection" })).toBeInTheDocument();
  });

  it("defaults to all repositories and loads unified analytics", async () => {
    mockConnectedCatalogue();
    renderPage();

    expect(await screen.findByTestId("analytics-page")).toBeInTheDocument();
    expect(await screen.findByTestId("analytics-overview")).toBeInTheDocument();
    expect(screen.getByTestId("analytics-org-select")).toHaveValue("all");
    expect(screen.getByTestId("analytics-repo-select")).toHaveValue("all");
    expect(screen.getByTestId("analytics-from")).toHaveValue("2026-07-01");
    expect(screen.getByTestId("analytics-to")).toHaveValue("2026-11-30");
    await waitFor(() => {
      expect(analyticsApi.getUnifiedPrWorkflowAnalytics).toHaveBeenCalledWith(
        {
          from: "2026-07-01",
          to: "2026-12-01",
          organisation: undefined,
          repository: undefined,
        },
        expect.any(AbortSignal),
      );
    });
    expect(screen.getByTestId("analytics-scope-summary")).toHaveTextContent("Selected");
    expect(screen.getByTestId("analytics-scope-summary")).toHaveTextContent("1");
    expect(screen.getByTestId("analytics-scope-organisation")).toHaveTextContent(
      "All Organisations",
    );
    expect(screen.getByTestId("analytics-scope-repository")).toHaveTextContent(
      "All Repositories",
    );
    expect(screen.getByText("Merged PRs")).toBeInTheDocument();
    expect(screen.getByText("Median Cycle Time")).toBeInTheDocument();
    expect(screen.getByText("Time to First Review")).toBeInTheDocument();
    expect(screen.getByText("Open PRs")).toBeInTheDocument();
    expect(screen.getByText("Average PR Size")).toBeInTheDocument();
    expect(screen.getByTestId("throughput-trend-chart")).toBeInTheDocument();
    expect(screen.getByTestId("throughput-chart-scroll")).toBeInTheDocument();
    expect(screen.getByTestId("throughput-chart-canvas")).toBeInTheDocument();
    expect(screen.getByTestId("review-activity-section")).toBeInTheDocument();
    expect(screen.getByTestId("open-age-section")).toBeInTheDocument();
    expect(screen.getByTestId("analytics-warning-banner")).toBeInTheDocument();
  });

  it("switches throughput daily/weekly from already loaded data without extra API calls", async () => {
    mockConnectedCatalogue();
    const user = userEvent.setup();
    renderPage();

    await screen.findByTestId("throughput-trend-chart");
    const callsAfterLoad = vi.mocked(analyticsApi.getUnifiedPrWorkflowAnalytics).mock.calls.length;
    const dailyCanvas = screen.getByTestId("throughput-chart-canvas");
    // 7 daily buckets × 40px slot + axis padding = fixed content width (not card-fit).
    expect(Number.parseFloat(dailyCanvas.style.minWidth)).toBe(332);
    expect(dailyCanvas.style.width).toBe("332px");

    await user.click(screen.getByTestId("throughput-granularity-weekly"));
    expect(screen.getByTestId("throughput-granularity-weekly")).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    expect(screen.getByTestId("throughput-chart-scroll")).toBeInTheDocument();
    const weeklyCanvas = screen.getByTestId("throughput-chart-canvas");
    // Weekly uses fewer wider buckets; content width remains explicit, not stretched to card.
    expect(Number.parseFloat(weeklyCanvas.style.minWidth)).toBeGreaterThan(0);
    expect(weeklyCanvas.style.width).toMatch(/px$/);
    expect(vi.mocked(analyticsApi.getUnifiedPrWorkflowAnalytics).mock.calls.length).toBe(
      callsAfterLoad,
    );

    await user.click(screen.getByTestId("throughput-granularity-daily"));
    expect(screen.getByTestId("throughput-granularity-daily")).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    expect(vi.mocked(analyticsApi.getUnifiedPrWorkflowAnalytics).mock.calls.length).toBe(
      callsAfterLoad,
    );
  });

  it("filters by organisation and repository", async () => {
    mockConnectedCatalogue();
    const user = userEvent.setup();
    renderPage();
    await screen.findByTestId("analytics-overview");

    await user.selectOptions(screen.getByTestId("analytics-org-select"), "beta-org");
    await waitFor(() => {
      expect(analyticsApi.getUnifiedPrWorkflowAnalytics).toHaveBeenLastCalledWith(
        expect.objectContaining({ organisation: "beta-org", repository: undefined }),
        expect.any(AbortSignal),
      );
    });
    expect(await screen.findByTestId("analytics-scope-organisation")).toHaveTextContent(
      "beta-org",
    );
    expect(screen.getByTestId("analytics-scope-repository")).toHaveTextContent(
      "All Repositories",
    );

    await user.selectOptions(screen.getByTestId("analytics-repo-select"), "beta-org/beta");
    await waitFor(() => {
      expect(analyticsApi.getUnifiedPrWorkflowAnalytics).toHaveBeenLastCalledWith(
        expect.objectContaining({
          organisation: "beta-org",
          repository: "beta-org/beta",
        }),
        expect.any(AbortSignal),
      );
    });
    expect(await screen.findByTestId("analytics-scope-repository")).toHaveTextContent(
      "beta-org/beta",
    );
  });

  it("shows partial results and supporting repository identity in scope", async () => {
    mockConnectedCatalogue(
      [repo, betaRepo],
      analyticsResponse({
        partial: true,
        sample_complete: false,
        scope: {
          organisation: null,
          repository: null,
          selected_repository_count: 2,
          successful_repository_count: 1,
          failed_repository_count: 1,
          catalogue_repository_count: 2,
          catalogue_discovery_complete: true,
          catalogue_truncated: false,
        },
        warnings: ["beta-org/beta: denied"],
      }),
    );
    renderPage();
    expect(await screen.findByTestId("analytics-scope-summary")).toHaveTextContent(
      "Unavailable",
    );
    expect(screen.getByTestId("analytics-scope-summary")).toHaveTextContent("Partial");
    expect(screen.getByTestId("analytics-scope-organisation")).toHaveTextContent(
      "All Organisations",
    );
    expect(screen.getByTestId("analytics-scope-repository")).toHaveTextContent(
      "All Repositories",
    );
    expect(screen.getByTestId("analytics-warning-banner")).toHaveTextContent(
      "Analysed 1 of 2 selected repositories",
    );
  });

  it("does not show the unique-reviewer cross-repo informational banner", async () => {
    mockConnectedCatalogue(
      [repo],
      analyticsResponse({
        timeline_enrichment: {
          enabled: true,
          prs_attempted: 0,
          prs_succeeded: 0,
          prs_failed: 0,
          prs_with_events: 0,
          prs_without_relevant_events: 0,
          pages_fetched: 0,
          pages_capped: 0,
          timeline_requests_used: 0,
          complete: true,
          notes: [],
        },
        warnings: [
          "Unique reviewer counts are not combined across repositories to avoid incorrect totals when the same login appears in multiple organisations.",
        ],
      }),
    );
    renderPage();
    expect(await screen.findByTestId("analytics-overview")).toBeInTheDocument();
    expect(screen.queryByTestId("analytics-warning-banner")).not.toBeInTheDocument();
    expect(
      screen.queryByText(/Unique reviewer counts are not combined across repositories/i),
    ).not.toBeInTheDocument();
  });

  it("prefers API scope organisation and repository when present", async () => {
    mockConnectedCatalogue(
      [repo],
      analyticsResponse({
        scope: {
          organisation: "acme-org",
          repository: "acme-org/alpha",
          selected_repository_count: 1,
          successful_repository_count: 1,
          failed_repository_count: 0,
          catalogue_repository_count: 1,
          catalogue_discovery_complete: true,
          catalogue_truncated: false,
        },
      }),
    );
    const user = userEvent.setup();
    renderPage();
    await screen.findByTestId("analytics-overview");
    await user.selectOptions(screen.getByTestId("analytics-org-select"), "acme-org");
    await user.selectOptions(screen.getByTestId("analytics-repo-select"), "acme-org/alpha");
    expect(await screen.findByTestId("analytics-scope-organisation")).toHaveTextContent(
      "acme-org",
    );
    expect(screen.getByTestId("analytics-scope-repository")).toHaveTextContent(
      "acme-org/alpha",
    );
  });

  it("passes AbortSignal and aborts the previous request on filter change", async () => {
    const signals: AbortSignal[] = [];
    vi.mocked(githubApi.getGitHubStatus).mockResolvedValue(connectedStatus);
    vi.mocked(repositoryApi.getRepositoryCatalogue).mockResolvedValue(
      catalogueResponse([repo, betaRepo]),
    );
    vi.mocked(analyticsApi.getUnifiedPrWorkflowAnalytics).mockImplementation(
      (_query, signal) => {
        if (signal) {
          signals.push(signal);
        }
        return new Promise((resolve) => {
          window.setTimeout(() => resolve(analyticsResponse()), 50);
        });
      },
    );
    const user = userEvent.setup();
    renderPage();
    await waitFor(() => {
      expect(signals.length).toBeGreaterThanOrEqual(1);
    });
    const firstSignal = signals[0];
    await user.selectOptions(screen.getByTestId("analytics-org-select"), "acme-org");
    await waitFor(() => {
      expect(firstSignal.aborted).toBe(true);
      expect(signals.length).toBeGreaterThan(1);
    });
  });

  it("ignores a slower organisation response after a newer repository response", async () => {
    let resolveOrg: (value: UnifiedPrWorkflowAnalyticsResponse) => void = () => undefined;
    let call = 0;
    vi.mocked(githubApi.getGitHubStatus).mockResolvedValue(connectedStatus);
    vi.mocked(repositoryApi.getRepositoryCatalogue).mockResolvedValue(
      catalogueResponse([repo, betaRepo]),
    );
    vi.mocked(analyticsApi.getUnifiedPrWorkflowAnalytics).mockImplementation((query = {}) => {
      call += 1;
      if (query.organisation === "acme-org" && !query.repository) {
        return new Promise((resolve) => {
          resolveOrg = resolve;
        });
      }
      if (query.repository === "acme-org/alpha") {
        return Promise.resolve(
          analyticsResponse({
            scope: {
              organisation: "acme-org",
              repository: "acme-org/alpha",
              selected_repository_count: 1,
              successful_repository_count: 1,
              failed_repository_count: 0,
              catalogue_repository_count: 2,
              catalogue_discovery_complete: true,
              catalogue_truncated: false,
            },
            throughput: {
              count: 7,
              meta: analyticsResponse().throughput.meta,
            },
          }),
        );
      }
      return Promise.resolve(analyticsResponse());
    });

    const user = userEvent.setup();
    renderPage();
    await screen.findByTestId("analytics-overview");

    await user.selectOptions(screen.getByTestId("analytics-org-select"), "acme-org");
    await waitFor(() => {
      expect(call).toBeGreaterThanOrEqual(2);
    });
    await user.selectOptions(screen.getByTestId("analytics-repo-select"), "acme-org/alpha");
    await waitFor(() => {
      expect(screen.getByTestId("analytics-scope-repository")).toHaveTextContent(
        "acme-org/alpha",
      );
    });
    expect(document.querySelector(".insight-kpi-value")).toHaveTextContent("7");

    resolveOrg(
      analyticsResponse({
        scope: {
          organisation: "acme-org",
          repository: null,
          selected_repository_count: 25,
          successful_repository_count: 25,
          failed_repository_count: 0,
          catalogue_repository_count: 25,
          catalogue_discovery_complete: true,
          catalogue_truncated: false,
        },
        throughput: {
          count: 99,
          meta: analyticsResponse().throughput.meta,
        },
      }),
    );

    await waitFor(() => {
      expect(screen.getByTestId("analytics-scope-repository")).toHaveTextContent(
        "acme-org/alpha",
      );
    });
    expect(screen.getByTestId("analytics-scope-summary")).toHaveTextContent("Selected");
    expect(screen.getByTestId("analytics-scope-summary")).toHaveTextContent("1");
    expect(document.querySelector(".insight-kpi-value")).toHaveTextContent("7");
    expect(screen.queryByText("99")).not.toBeInTheDocument();
  });

  it("does not let a stale error overwrite the current request UI", async () => {
    const { ApiError } = await import("@/services/apiClient");
    let rejectOrg: (reason?: unknown) => void = () => undefined;
    let call = 0;
    vi.mocked(githubApi.getGitHubStatus).mockResolvedValue(connectedStatus);
    vi.mocked(repositoryApi.getRepositoryCatalogue).mockResolvedValue(
      catalogueResponse([repo, betaRepo]),
    );
    vi.mocked(analyticsApi.getUnifiedPrWorkflowAnalytics).mockImplementation((query = {}) => {
      call += 1;
      if (query.organisation === "acme-org" && !query.repository) {
        return new Promise((_resolve, reject) => {
          rejectOrg = reject;
        });
      }
      if (query.repository === "acme-org/alpha") {
        return Promise.resolve(
          analyticsResponse({
            scope: {
              organisation: "acme-org",
              repository: "acme-org/alpha",
              selected_repository_count: 1,
              successful_repository_count: 1,
              failed_repository_count: 0,
              catalogue_repository_count: 2,
              catalogue_discovery_complete: true,
              catalogue_truncated: false,
            },
          }),
        );
      }
      return Promise.resolve(analyticsResponse());
    });

    const user = userEvent.setup();
    renderPage();
    await screen.findByTestId("analytics-overview");
    await user.selectOptions(screen.getByTestId("analytics-org-select"), "acme-org");
    await waitFor(() => {
      expect(call).toBeGreaterThanOrEqual(2);
    });
    await user.selectOptions(screen.getByTestId("analytics-repo-select"), "acme-org/alpha");
    expect(await screen.findByTestId("analytics-overview")).toBeInTheDocument();

    rejectOrg(new ApiError("Stale organisation failure.", 500));
    await waitFor(() => {
      expect(screen.getByTestId("analytics-overview")).toBeInTheDocument();
    });
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.getByTestId("analytics-scope-repository")).toHaveTextContent(
      "acme-org/alpha",
    );
  });

  it("aborts the outstanding analytics request on unmount", async () => {
    const signals: AbortSignal[] = [];
    vi.mocked(githubApi.getGitHubStatus).mockResolvedValue(connectedStatus);
    vi.mocked(repositoryApi.getRepositoryCatalogue).mockResolvedValue(
      catalogueResponse([repo]),
    );
    vi.mocked(analyticsApi.getUnifiedPrWorkflowAnalytics).mockImplementation(
      (_query, signal) => {
        if (signal) {
          signals.push(signal);
        }
        return new Promise(() => undefined);
      },
    );
    const { unmount } = renderPage();
    await waitFor(() => {
      expect(signals.length).toBeGreaterThanOrEqual(1);
    });
    unmount();
    expect(signals[signals.length - 1]?.aborted).toBe(true);
  });

  it("does not show an error for intentional analytics cancellation", async () => {
    const { RequestAbortedError } = await import("@/services/apiClient");
    vi.mocked(githubApi.getGitHubStatus).mockResolvedValue(connectedStatus);
    vi.mocked(repositoryApi.getRepositoryCatalogue).mockResolvedValue(
      catalogueResponse([repo]),
    );
    vi.mocked(analyticsApi.getUnifiedPrWorkflowAnalytics).mockRejectedValue(
      new RequestAbortedError(),
    );
    renderPage();
    await waitFor(() => {
      expect(analyticsApi.getUnifiedPrWorkflowAnalytics).toHaveBeenCalled();
    });
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.queryByTestId("analytics-overview")).not.toBeInTheDocument();
  });

  it("shows a compact empty state when there are no open PRs", async () => {
    mockConnectedCatalogue(
      [repo],
      analyticsResponse({
        open_pr_age: {
          open_count: 0,
          draft_count: 0,
          ready_count: 0,
          median_age_hours: null,
          buckets: [
            { label: "<1d", min_hours: 0, max_hours: 24, count: 0, draft_count: 0, ready_count: 0 },
            { label: "1–3d", min_hours: 24, max_hours: 72, count: 0, draft_count: 0, ready_count: 0 },
            { label: "3–7d", min_hours: 72, max_hours: 168, count: 0, draft_count: 0, ready_count: 0 },
            { label: ">7d", min_hours: 168, max_hours: null, count: 0, draft_count: 0, ready_count: 0 },
          ],
          meta: {
            sample_size: 0,
            excluded_count: 0,
            excluded_missing_data: 0,
            excluded_drafts: null,
            excluded_self_reviews: null,
            excluded_pending_reviews: null,
            size_unknown: null,
            basis: "created_at",
            unit: "hours",
            as_of: "2024-06-08T00:00:00+00:00",
            available: true,
            unavailable_reason: null,
            sample_complete: true,
          },
        },
        timeline_enrichment: {
          enabled: true,
          prs_attempted: 1,
          prs_succeeded: 1,
          prs_failed: 0,
          prs_with_events: 1,
          prs_without_relevant_events: 0,
          pages_fetched: 1,
          pages_capped: 0,
          timeline_requests_used: 1,
          complete: true,
          notes: [],
        },
      }),
    );

    renderPage();

    expect(await screen.findByTestId("open-age-section")).toHaveTextContent(
      "No open pull requests currently.",
    );
  });

  it("shows loading error with retry", async () => {
    const { ApiError } = await import("@/services/apiClient");
    vi.mocked(githubApi.getGitHubStatus).mockResolvedValue(connectedStatus);
    vi.mocked(repositoryApi.getRepositoryCatalogue).mockResolvedValue(catalogueResponse([repo]));
    vi.mocked(analyticsApi.getUnifiedPrWorkflowAnalytics)
      .mockRejectedValueOnce(new ApiError("GitHub API rate limit exceeded.", 429))
      .mockResolvedValueOnce(analyticsResponse());

    const user = userEvent.setup();
    renderPage();

    expect(await screen.findByRole("alert")).toHaveTextContent("rate limit");
    await user.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByTestId("analytics-overview")).toBeInTheDocument();
  });

  it("reloads analytics when the date range changes", async () => {
    mockConnectedCatalogue();
    renderPage();
    await screen.findByTestId("analytics-overview");

    const from = screen.getByTestId("analytics-from");
    const { fireEvent } = await import("@testing-library/react");
    fireEvent.change(from, { target: { value: "2024-05-01" } });

    await waitFor(() => {
      expect(analyticsApi.getUnifiedPrWorkflowAnalytics).toHaveBeenCalledTimes(2);
    });
  });

  it("ignores a slower date-range response after a newer date-range response", async () => {
    let resolveFirst: (value: UnifiedPrWorkflowAnalyticsResponse) => void = () => undefined;
    let call = 0;
    vi.mocked(githubApi.getGitHubStatus).mockResolvedValue(connectedStatus);
    vi.mocked(repositoryApi.getRepositoryCatalogue).mockResolvedValue(
      catalogueResponse([repo]),
    );
    vi.mocked(analyticsApi.getUnifiedPrWorkflowAnalytics).mockImplementation(() => {
      call += 1;
      if (call === 1) {
        return new Promise((resolve) => {
          resolveFirst = resolve;
        });
      }
      return Promise.resolve(
        analyticsResponse({
          throughput: {
            count: 11,
            meta: analyticsResponse().throughput.meta,
          },
        }),
      );
    });

    renderPage();
    await waitFor(() => {
      expect(call).toBeGreaterThanOrEqual(1);
    });

    const { fireEvent } = await import("@testing-library/react");
    fireEvent.change(screen.getByTestId("analytics-from"), {
      target: { value: "2024-05-01" },
    });
    await waitFor(() => {
      expect(document.querySelector(".insight-kpi-value")).toHaveTextContent("11");
    });

    resolveFirst(
      analyticsResponse({
        throughput: {
          count: 44,
          meta: analyticsResponse().throughput.meta,
        },
      }),
    );

    await waitFor(() => {
      expect(document.querySelector(".insight-kpi-value")).toHaveTextContent("11");
    });
    expect(screen.queryByText("44")).not.toBeInTheDocument();
  });
});

describe("buildThroughputTrend", () => {
  const prs = [
    {
      number: 1,
      title: "One",
      state: "closed",
      draft: false,
      user_login: "a",
      html_url: null,
      created_at: "2024-06-01T00:00:00Z",
      merged_at: "2024-06-02T12:00:00Z",
      closed_at: "2024-06-02T12:00:00Z",
      additions: 1,
      deletions: 0,
      changed_files: 1,
      lines_touched: 1,
      open_age_hours: null,
      cycle_time_hours: 12,
      time_to_first_review_hours: null,
      submitted_review_count: 0,
      first_review_at: null,
      included_in: ["throughput"],
    },
    {
      number: 2,
      title: "Two",
      state: "closed",
      draft: false,
      user_login: "b",
      html_url: null,
      created_at: "2024-06-01T00:00:00Z",
      merged_at: "2024-06-02T18:00:00Z",
      closed_at: "2024-06-02T18:00:00Z",
      additions: 1,
      deletions: 0,
      changed_files: 1,
      lines_touched: 1,
      open_age_hours: null,
      cycle_time_hours: 18,
      time_to_first_review_hours: null,
      submitted_review_count: 0,
      first_review_at: null,
      included_in: ["throughput"],
    },
  ];

  it("fills zero-activity days across the reporting window", () => {
    const points = buildThroughputTrend(
      prs as never,
      "2024-06-01T00:00:00+00:00",
      "2024-06-05T00:00:00+00:00",
      "daily",
    );
    expect(points.map((point) => point.key)).toEqual([
      "2024-06-01",
      "2024-06-02",
      "2024-06-03",
      "2024-06-04",
    ]);
    expect(points.map((point) => point.count)).toEqual([0, 2, 0, 0]);
  });

  it("aggregates daily counts into weekly buckets without fabricating merges", () => {
    const points = buildThroughputTrend(
      prs as never,
      "2024-06-01T00:00:00+00:00",
      "2024-06-10T00:00:00+00:00",
      "weekly",
    );
    expect(points.length).toBeGreaterThan(0);
    expect(points.reduce((sum, point) => sum + point.count, 0)).toBe(2);
    expect(points.every((point) => /–|-/.test(point.label))).toBe(true);
  });
});

import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AnalyticsPage, formatDurationHours } from "@/features/analytics/AnalyticsPage";
import * as analyticsApi from "@/services/analyticsApi";
import * as githubApi from "@/services/githubIntegrationApi";
import * as repositoryApi from "@/services/repositoryApi";
import type { PrWorkflowAnalyticsResponse } from "@/types/analytics";
import type { GitHubStatus, RepositorySummary } from "@/types/github";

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

const repo: RepositorySummary = {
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
};

function analyticsResponse(
  overrides: Partial<PrWorkflowAnalyticsResponse> = {},
): PrWorkflowAnalyticsResponse {
  const asOf = "2024-06-08T00:00:00+00:00";
  return {
    owner: "acme-org",
    repo: "alpha",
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
    ...overrides,
  };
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

  it("renders overview metrics and unavailable first-review state", async () => {
    vi.mocked(githubApi.getGitHubStatus).mockResolvedValue(connectedStatus);
    vi.mocked(repositoryApi.listRepositories).mockResolvedValue({
      items: [repo],
      page: 1,
      per_page: 100,
      has_next: false,
    });
    vi.mocked(analyticsApi.getPrWorkflowAnalytics).mockResolvedValue(analyticsResponse());

    renderPage();

    expect(await screen.findByTestId("analytics-page")).toBeInTheDocument();
    expect(await screen.findByTestId("analytics-overview")).toBeInTheDocument();
    expect(screen.getByText("Median cycle time")).toBeInTheDocument();
    expect(screen.getByText(/Ready for review: 0 · Created at fallback: 1/)).toBeInTheDocument();
    expect(screen.getAllByText("Unavailable").length).toBeGreaterThan(0);
    expect(screen.getByText(/No qualifying submitted reviews/i)).toBeInTheDocument();
    expect(screen.getByText(/#3 Ship analytics/)).toBeInTheDocument();
    expect(screen.getByText(/created at \(fallback\)/i)).toBeInTheDocument();
    expect(screen.getByTestId("review-request-wait-section")).toBeInTheDocument();
    expect(screen.getByText("Review request waiting time")).toBeInTheDocument();
    expect(screen.getByTestId("reopen-summary-section")).toBeInTheDocument();
    expect(screen.getByText("PRs reopened")).toBeInTheDocument();
    expect(screen.getByText("Reopens")).toBeInTheDocument();
    expect(screen.getByTestId("timeline-enrichment-status")).toHaveTextContent("2/3");
    expect(screen.getByText("Timeline failures")).toBeInTheDocument();
    expect(screen.getByText("Yes (1)")).toBeInTheDocument();
    expect(analyticsApi.getPrWorkflowAnalytics).toHaveBeenCalled();
  });

  it("shows loading error with retry", async () => {
    const { ApiError } = await import("@/services/apiClient");
    vi.mocked(githubApi.getGitHubStatus).mockResolvedValue(connectedStatus);
    vi.mocked(repositoryApi.listRepositories).mockResolvedValue({
      items: [repo],
      page: 1,
      per_page: 100,
      has_next: false,
    });
    vi.mocked(analyticsApi.getPrWorkflowAnalytics)
      .mockRejectedValueOnce(new ApiError("GitHub API rate limit exceeded.", 429))
      .mockResolvedValueOnce(analyticsResponse());

    const user = userEvent.setup();
    renderPage();

    expect(await screen.findByRole("alert")).toHaveTextContent("rate limit");
    await user.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByTestId("analytics-overview")).toBeInTheDocument();
  });

  it("reloads analytics when the date range changes", async () => {
    vi.mocked(githubApi.getGitHubStatus).mockResolvedValue(connectedStatus);
    vi.mocked(repositoryApi.listRepositories).mockResolvedValue({
      items: [repo],
      page: 1,
      per_page: 100,
      has_next: false,
    });
    vi.mocked(analyticsApi.getPrWorkflowAnalytics).mockResolvedValue(analyticsResponse());

    renderPage();
    await screen.findByTestId("analytics-overview");

    const from = screen.getByTestId("analytics-from");
    await userEvent.setup().click(from);
    from.focus();
    // jsdom date inputs: set value via change event for reliability
    const { fireEvent } = await import("@testing-library/react");
    fireEvent.change(from, { target: { value: "2024-05-01" } });

    await waitFor(() => {
      expect(analyticsApi.getPrWorkflowAnalytics).toHaveBeenCalledTimes(2);
    });
  });
});

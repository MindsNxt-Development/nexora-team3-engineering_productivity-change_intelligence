import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { StrictMode } from "react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import {
  EngineeringMetricsPage,
  formatLeadTimeHours,
} from "@/features/engineering-metrics/EngineeringMetricsPage";
import * as analyticsApi from "@/services/analyticsApi";
import { ApiError } from "@/services/apiClient";
import * as githubApi from "@/services/githubIntegrationApi";
import * as repositoryApi from "@/services/repositoryApi";
import * as workflowRegistryApi from "@/services/workflowRegistryApi";
import type { DeploymentHistoryResponse } from "@/types/deployments";
import type { EngineeringMetricsResponse, FileRevisitRateMetric } from "@/types/engineeringMetrics";
import type {
  CatalogueRepository,
  GitHubStatus,
  UnifiedRepositoryCatalogue,
} from "@/types/github";
import type { OrganisationDeploymentHistoryResponse } from "@/types/organisationMetrics";
import type { UnifiedEngineeringMetricsResponse } from "@/types/unifiedEngineeringMetrics";
import type { WorkflowRegistryListResponse } from "@/types/workflowRegistry";

vi.mock("@/services/githubIntegrationApi");
vi.mock("@/services/repositoryApi");
vi.mock("@/services/analyticsApi");
vi.mock("@/services/workflowRegistryApi");

function discoveryResponse(
  overrides: Partial<WorkflowRegistryListResponse> = {},
): WorkflowRegistryListResponse {
  return {
    discovery_ran: true,
    discovery_complete: true,
    discovery_truncated: false,
    discovery_rate_limited: false,
    discovery_status: "complete",
    catalogue_total: 2,
    repositories_inspected: 2,
    repositories_skipped: 0,
    repositories_failed: 0,
    workflows_discovered: 2,
    yaml_files_inspected: 4,
    skip_reasons: [],
    failure_reasons: [],
    stale_reconciliation_performed: true,
    dora_uses_registry: true,
    warnings: [],
    ...overrides,
  };
}

const connectedStatus: GitHubStatus = {
  connected: true,
  connection_status: "connected",
  organisation: "indiacollab",
  organisation_name: "India Collab",
  account_login: "octocat",
  membership_verified: true,
  last_validated_at: "2026-11-08T12:00:00+00:00",
  message: "GitHub organisation is connected.",
};

const frontendRepo: CatalogueRepository = {
  id: 1,
  name: "India-collaboration-frontend",
  full_name: "indiacollab/India-collaboration-frontend",
  owner_login: "indiacollab",
  description: "Frontend",
  html_url: "https://github.com/indiacollab/India-collaboration-frontend",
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
  accessible_via: ["c1"],
  organisations: ["indiacollab"],
};

const backendRepo: CatalogueRepository = {
  ...frontendRepo,
  id: 2,
  name: "india-collaboration-backend",
  full_name: "indiacollab/india-collaboration-backend",
  description: "Backend",
  html_url: "https://github.com/indiacollab/india-collaboration-backend",
  language: "Python",
};

function catalogueResponse(
  repositories: CatalogueRepository[] = [frontendRepo, backendRepo],
): UnifiedRepositoryCatalogue {
  return {
    repositories,
    total_repositories: repositories.length,
    connection_results: [
      {
        connection_id: "c1",
        organisation: "indiacollab",
        account_login: "octocat",
        status: "connected",
        organisations_discovered: ["indiacollab"],
        repositories_discovered: repositories.length,
        pages_fetched: 1,
        discovery_complete: true,
        truncated: false,
        message: null,
        warnings: [],
      },
    ],
    discovery_complete: true,
    truncated: false,
    warnings: [],
    message: "ok",
  };
}

function historyResponse(
  overrides: Partial<DeploymentHistoryResponse> = {},
): DeploymentHistoryResponse {
  const asOf = "2024-06-08T00:00:00+00:00";
  return {
    owner: "indiacollab",
    repo: "India-collaboration-frontend",
    repository_full_name: "indiacollab/India-collaboration-frontend",
    configured: true,
    configuration_message: null,
    range_from: "2024-06-01T00:00:00+00:00",
    range_to: "2024-06-08T00:00:00+00:00",
    as_of: asOf,
    data_freshness: "live_github_actions",
    event_source: "github_actions",
    items: [
      {
        deployment_id: "indiacollab/India-collaboration-frontend/actions/11",
        repository_full_name: "indiacollab/India-collaboration-frontend",
        repository_owner: "indiacollab",
        repository_name: "India-collaboration-frontend",
        workflow_id: 100,
        workflow_name: "Deploy Frontend (Production)",
        workflow_path: ".github/workflows/production-frontend.yml",
        run_id: 11,
        run_number: 1,
        run_attempt: 1,
        head_sha: "abcdef0123456789abcdef0123456789abcdef01",
        head_branch: "main",
        environment: "production",
        component: "frontend",
        status: "success",
        conclusion: "success",
        created_at: "2024-06-05T10:00:00+00:00",
        run_started_at: "2024-06-05T10:01:00+00:00",
        updated_at: "2024-06-05T10:15:00+00:00",
        completed_at: null,
        html_url: "https://github.com/indiacollab/India-collaboration-frontend/actions/runs/11",
        event_source: "github_actions",
      },
      {
        deployment_id: "indiacollab/India-collaboration-frontend/actions/12",
        repository_full_name: "indiacollab/India-collaboration-frontend",
        repository_owner: "indiacollab",
        repository_name: "India-collaboration-frontend",
        workflow_id: 101,
        workflow_name: "Deploy Frontend (dev)",
        workflow_path: ".github/workflows/deploy-frontend.yml",
        run_id: 12,
        run_number: 2,
        run_attempt: 1,
        head_sha: "1234567890abcdef1234567890abcdef12345678",
        head_branch: "ICP-dev",
        environment: "development",
        component: "frontend",
        status: "success",
        conclusion: "success",
        created_at: "2024-06-04T10:00:00+00:00",
        run_started_at: "2024-06-04T10:01:00+00:00",
        updated_at: "2024-06-04T10:12:00+00:00",
        completed_at: null,
        html_url: "https://github.com/indiacollab/India-collaboration-frontend/actions/runs/12",
        event_source: "github_actions",
      },
    ],
    page: 1,
    per_page: 30,
    has_next: false,
    total_matched: 2,
    limits: {
      max_pages_per_workflow: 3,
      max_runs_per_workflow: 150,
      github_per_page: 50,
      github_requests_used: 3,
      truncated: false,
      truncation_notes: [],
    },
    completeness: {
      sample_complete: true,
      workflows_attempted: 2,
      workflows_succeeded: 2,
      workflows_failed: 0,
      workflows_not_found: 0,
      notes: [],
    },
    metrics: {
      deployment_frequency: {
        available: true,
        value: null,
        unit: "deployments",
        basis: "github_actions_production_runs",
        reason: "Phase 3a readiness",
        warnings: [],
        sample_complete: true,
      },
      lead_time_for_changes: {
        available: false,
        value: null,
        unit: "hours",
        basis: null,
        reason: "Phase 3a",
        warnings: [],
        sample_complete: false,
      },
      change_failure_rate: {
        available: false,
        value: null,
        unit: null,
        basis: null,
        reason: "Later",
        warnings: [],
        sample_complete: false,
      },
      failed_deployment_recovery_time: {
        available: false,
        value: null,
        unit: null,
        basis: null,
        reason: "Later",
        warnings: [],
        sample_complete: false,
      },
    },
    warnings: [],
    ...overrides,
  };
}

function metricsResponse(
  overrides: Partial<EngineeringMetricsResponse> = {},
): EngineeringMetricsResponse {
  return {
    owner: "indiacollab",
    repo: "India-collaboration-frontend",
    repository_full_name: "indiacollab/India-collaboration-frontend",
    configured: true,
    configuration_message: null,
    range_from: "2024-06-01T00:00:00+00:00",
    range_to: "2024-06-08T00:00:00+00:00",
    as_of: "2024-06-08T00:00:00+00:00",
    data_freshness: "live_github_actions",
    event_source: "github_actions",
    deployment_frequency: {
      available: true,
      value: 2,
      unit: "deployments",
      basis: "github_actions_production_success_runs",
      period_from: "2024-06-01T00:00:00+00:00",
      period_to: "2024-06-08T00:00:00+00:00",
      period_days: 7,
      frequency_per_day: 2 / 7,
      by_component: { frontend: 2, backend: 0, total: 2 },
      deployment_ids: ["a", "b"],
      warnings: [],
      sample_complete: true,
      reason: null,
      note: "Combined totals count frontend and backend component deployments separately.",
    },
    lead_time_for_changes: {
      available: true,
      value: 24,
      median: 24,
      mean: 30,
      unit: "hours",
      basis: "commit_authored_at_to_production_deploy",
      sample_count: 3,
      warnings: [],
      sample_complete: true,
      reason: null,
      deployments_evaluated: 2,
      deployments_with_baseline: 1,
      deployments_without_baseline: 1,
      supporting_commits: [
        {
          sha: "1".repeat(40),
          short_sha: "1111111",
          committed_at: "2024-06-04T12:00:00+00:00",
          message: "feat",
          is_merge_commit: false,
          lead_time_hours: 24,
          excluded: false,
          exclusion_reason: null,
          associated_pr_numbers: [7],
          deployment_id: "indiacollab/India-collaboration-frontend/actions/11",
        },
      ],
      supporting_deployments: [],
    },
    production_deployment_failure_rate: {
      available: true,
      value: 33.3,
      unit: "percentage",
      basis: "failed_prod_runs_over_success_or_failure_runs",
      metric_kind: "operational_proxy",
      label: "Production Deployment Failure Rate (Operational Proxy)",
      dora_disclaimer: "Operational proxy — not incident-based DORA CFR.",
      failed_deployments: 1,
      successful_deployments: 2,
      completed_deployments: 3,
      by_component: {
        frontend: {
          available: true,
          value: 33.3,
          failed_deployments: 1,
          successful_deployments: 2,
          completed_deployments: 3,
          sample_complete: true,
          reason: null,
        },
        backend: {
          available: false,
          value: null,
          failed_deployments: 0,
          successful_deployments: 0,
          completed_deployments: 0,
          sample_complete: true,
          reason: "No completed runs",
        },
      },
      failed_deployment_ids: ["indiacollab/India-collaboration-frontend/actions/12"],
      successful_deployment_ids: ["a", "b"],
      warnings: [],
      sample_complete: true,
      reason: null,
    },
    deployment_recovery_time: {
      available: true,
      value: 4,
      median: 4,
      mean: 4,
      unit: "hours",
      basis: "next_successful_prod_deploy_after_failed_prod_deploy",
      metric_kind: "operational_proxy",
      label: "Deployment Recovery Time (Operational Proxy)",
      dora_disclaimer: "Operational proxy — not incident MTTR.",
      matching_methodology: "next_success_forward_match",
      sample_count: 1,
      matched_failures: 1,
      unmatched_failures: 0,
      by_component: {
        frontend: { matched: 1, unmatched: 0, failures: 1 },
        backend: { matched: 0, unmatched: 0, failures: 0 },
      },
      matches: [
        {
          failure_deployment_id: "indiacollab/India-collaboration-frontend/actions/12",
          recovery_deployment_id: "indiacollab/India-collaboration-frontend/actions/13",
          component: "frontend",
          failed_at: "2024-06-05T10:00:00+00:00",
          recovered_at: "2024-06-05T14:00:00+00:00",
          failure_timestamp_source: "completed_at",
          recovery_timestamp_source: "completed_at",
          recovery_hours: 4,
          matched: true,
          shared_recovery_success: false,
          unmatched_reason: null,
          warnings: [],
        },
      ],
      warnings: [],
      sample_complete: true,
      reason: null,
    },
    change_failure_rate: undefined,
    failed_deployment_recovery_time: undefined,
    code_churn: {
      available: true,
      value: 42,
      total_churn: 42,
      total_additions: 30,
      total_deletions: 12,
      average_churn_per_pr: 21,
      median_churn_per_pr: 21,
      eligible_pr_count: 2,
      measured_pr_count: 2,
      missing_size_pr_count: 0,
      unit: "lines",
      basis: "merged_pr_additions_plus_deletions",
      warnings: [],
      sample_complete: true,
      reason: null,
      pull_requests: [
        {
          number: 10,
          title: "Auth",
          html_url: "https://github.com/indiacollab/India-collaboration-frontend/pull/10",
          user_login: "alice",
          merged_at: "2024-06-02T12:00:00+00:00",
          additions: 20,
          deletions: 5,
          changed_files: 2,
          churn: 25,
          size_available: true,
          warnings: [],
        },
        {
          number: 15,
          title: "Fix",
          html_url: "https://github.com/indiacollab/India-collaboration-frontend/pull/15",
          user_login: "bob",
          merged_at: "2024-06-05T12:00:00+00:00",
          additions: 10,
          deletions: 7,
          changed_files: 1,
          churn: 17,
          size_available: true,
          warnings: [],
        },
      ],
    },
    file_revisit_rate: {
      available: true,
      value: 50,
      unit: "percentage",
      basis: "unique_files_revisited_within_window_over_unique_files_touched",
      unique_files_touched: 2,
      unique_files_revisited: 1,
      revisit_window_days: 30,
      eligible_pr_count: 2,
      lookback_pr_count: 0,
      disclaimer:
        "File revisits indicate repeated path modification across merged PRs. They are NOT automatically bug fixes, failed changes, or confirmed rework.",
      warnings: [],
      sample_complete: true,
      reason: null,
      files: [
        {
          path: "src/auth.py",
          canonical_path: "src/auth.py",
          revisited: true,
          touch_count: 2,
          pr_numbers: [10, 15],
          first_merged_at: "2024-06-02T12:00:00+00:00",
          revisit_merged_at: "2024-06-05T12:00:00+00:00",
          days_between: 3,
          rename_aliases: [],
        },
        {
          path: "src/util.py",
          canonical_path: "src/util.py",
          revisited: false,
          touch_count: 1,
          pr_numbers: [10],
          first_merged_at: "2024-06-02T12:00:00+00:00",
          revisit_merged_at: null,
          days_between: null,
          rename_aliases: [],
        },
      ],
    },
    production_deployments: [],
    deployment_limits: null,
    deployment_completeness: null,
    limits: {
      baseline_lookback_days: 90,
      max_compares_per_request: 20,
      max_supporting_commits: 50,
      max_commit_pr_lookups: 10,
      recovery_lookahead_days: 90,
      revisit_window_days: 30,
      churn_max_prs: 50,
      revisit_max_file_prs: 40,
      github_requests_used: 5,
      compares_used: 1,
      churn_requests_used: 4,
      truncated: false,
      truncation_notes: [],
    },
    warnings: [],
    ...overrides,
  };
}

function unifiedMetricsResponse(
  overrides: Partial<UnifiedEngineeringMetricsResponse> = {},
): UnifiedEngineeringMetricsResponse {
  const base = metricsResponse();
  return {
    scope: {
      organisation: null,
      repository: null,
      selected_repository_count: 2,
      successful_repository_count: 2,
      partial_repository_count: 0,
      failed_repository_count: 0,
      unconfigured_repository_count: 0,
      deployment_configured_count: 2,
      catalogue_repository_count: 2,
      catalogue_discovery_complete: true,
      catalogue_truncated: false,
    },
    range_from: base.range_from,
    range_to: base.range_to,
    as_of: base.as_of,
    data_freshness: "live_github_actions",
    event_source: "github_actions",
    deployment_frequency: base.deployment_frequency,
    lead_time_for_changes: base.lead_time_for_changes,
    production_deployment_failure_rate: base.production_deployment_failure_rate,
    deployment_recovery_time: base.deployment_recovery_time,
    code_churn: base.code_churn,
    file_revisit_rate: base.file_revisit_rate,
    repositories: [
      {
        full_name: frontendRepo.full_name,
        owner_login: frontendRepo.owner_login,
        name: frontendRepo.name,
        configured: true,
        status: "success",
        connection_id: "c1",
        metrics: base,
        error_code: null,
        error_message: null,
        warnings: [],
        dora_unavailable_reason: null,
      },
      {
        full_name: backendRepo.full_name,
        owner_login: backendRepo.owner_login,
        name: backendRepo.name,
        configured: true,
        status: "success",
        connection_id: "c1",
        metrics: base,
        error_code: null,
        error_message: null,
        warnings: [],
        dora_unavailable_reason: null,
      },
    ],
    eligible_repositories: [frontendRepo, backendRepo],
    limits: base.limits,
    partial: false,
    sample_complete: true,
    warnings: [],
    rate_limited: false,
    total_duration_ms: 120,
    ...overrides,
  };
}

/** Wrap a repository metrics payload into the unified response shape for tests. */
function unifiedMetricsResponseFromMetrics(
  metrics: EngineeringMetricsResponse,
  overrides: Partial<UnifiedEngineeringMetricsResponse> = {},
): UnifiedEngineeringMetricsResponse {
  return unifiedMetricsResponse({
    deployment_frequency: metrics.deployment_frequency,
    lead_time_for_changes: metrics.lead_time_for_changes,
    production_deployment_failure_rate: metrics.production_deployment_failure_rate,
    deployment_recovery_time: metrics.deployment_recovery_time,
    code_churn: metrics.code_churn,
    file_revisit_rate: metrics.file_revisit_rate,
    limits: metrics.limits,
    warnings: metrics.warnings,
    repositories: [
      {
        full_name: metrics.repository_full_name,
        owner_login: metrics.owner,
        name: metrics.repo,
        configured: metrics.configured,
        status: "success",
        connection_id: "c1",
        metrics,
        error_code: null,
        error_message: null,
        warnings: [],
        dora_unavailable_reason: metrics.configured
          ? null
          : metrics.configuration_message,
      },
    ],
    eligible_repositories: [
      {
        ...frontendRepo,
        name: metrics.repo,
        full_name: metrics.repository_full_name,
        owner_login: metrics.owner,
      },
    ],
    scope: {
      organisation: null,
      repository: metrics.repository_full_name,
      selected_repository_count: 1,
      successful_repository_count: 1,
      partial_repository_count: 0,
      failed_repository_count: 0,
      unconfigured_repository_count: metrics.configured ? 0 : 1,
      deployment_configured_count: metrics.configured ? 1 : 0,
      catalogue_repository_count: 2,
      catalogue_discovery_complete: true,
      catalogue_truncated: false,
    },
    ...overrides,
  });
}

type LegacyUnifiedScope = Partial<UnifiedEngineeringMetricsResponse["scope"]> & {
  eligible_count?: number;
  repos_succeeded?: number;
  repos_failed?: number;
  repos_partial?: number;
  repo_list_complete?: boolean;
};

/** @deprecated alias accepting legacy organisation scope field names in tests. */
function organisationMetricsResponse(
  overrides: Partial<UnifiedEngineeringMetricsResponse> & {
    organisation?: string;
    scope?: LegacyUnifiedScope;
  } = {},
): UnifiedEngineeringMetricsResponse {
  const { organisation: _org, scope: scopeOverride, ...rest } = overrides;
  const legacy: LegacyUnifiedScope = scopeOverride ?? {};
  const scope = {
    ...unifiedMetricsResponse().scope,
    selected_repository_count:
      legacy.selected_repository_count ??
      legacy.eligible_count ??
      unifiedMetricsResponse().scope.selected_repository_count,
    successful_repository_count:
      legacy.successful_repository_count ??
      legacy.repos_succeeded ??
      unifiedMetricsResponse().scope.successful_repository_count,
    failed_repository_count:
      legacy.failed_repository_count ?? legacy.repos_failed ?? 0,
    partial_repository_count:
      legacy.partial_repository_count ?? legacy.repos_partial ?? 0,
    deployment_configured_count:
      legacy.deployment_configured_count ??
      unifiedMetricsResponse().scope.deployment_configured_count,
    catalogue_discovery_complete:
      legacy.catalogue_discovery_complete ?? legacy.repo_list_complete ?? true,
    catalogue_truncated:
      legacy.catalogue_truncated ?? legacy.repo_list_complete === false,
    organisation: legacy.organisation ?? null,
    repository: legacy.repository ?? null,
  };
  return unifiedMetricsResponse({
    ...rest,
    scope,
  });
}

function organisationHistoryResponse(
  overrides: Partial<OrganisationDeploymentHistoryResponse> = {},
): OrganisationDeploymentHistoryResponse {
  const base = historyResponse();
  return {
    organisation: "indiacollab",
    range_from: base.range_from,
    range_to: base.range_to,
    as_of: base.as_of,
    data_freshness: "live_github_actions",
    event_source: "github_actions",
    items: base.items,
    page: 1,
    per_page: 30,
    has_next: false,
    total_matched: base.items.length,
    limits: base.limits,
    completeness: base.completeness,
    repositories: [
      {
        full_name: frontendRepo.full_name,
        configured: true,
        status: "success",
        event_count: base.items.length,
        error_code: null,
        error_message: null,
      },
    ],
    scope: {
      organisation: "indiacollab",
      total_discovered: 1,
      eligible_count: 1,
      deployment_configured_count: 1,
      repos_considered: 1,
      repos_succeeded: 1,
      repos_partial: 0,
      repos_failed: 0,
      repos_unconfigured: 0,
      repo_list_complete: true,
      discovery: null,
    },
    warnings: [],
    rate_limited: false,
    discovery_complete: true,
    ...overrides,
  };
}

function mockDefaultApis() {
  vi.clearAllMocks();
  vi.mocked(githubApi.getGitHubStatus).mockResolvedValue(connectedStatus);
  vi.mocked(repositoryApi.getRepositoryCatalogue).mockResolvedValue(catalogueResponse());
  vi.mocked(analyticsApi.getDeploymentHistory).mockResolvedValue(historyResponse());
  vi.mocked(analyticsApi.getUnifiedEngineeringMetrics).mockResolvedValue(
    unifiedMetricsResponse(),
  );
  vi.mocked(analyticsApi.getOrganisationDeploymentHistory).mockResolvedValue(
    organisationHistoryResponse(),
  );
  vi.mocked(workflowRegistryApi.refreshDeploymentWorkflows).mockResolvedValue(
    discoveryResponse(),
  );
  vi.mocked(repositoryApi.listPullRequestFiles).mockResolvedValue({
    items: [],
    page: 1,
    per_page: 30,
    has_next: false,
  });
}

async function renderPage(
  options: { repository?: string | "all" } = {},
) {
  render(
    <MemoryRouter>
      <EngineeringMetricsPage />
    </MemoryRouter>,
  );
  await waitFor(() => {
    expect(screen.getByTestId("engineering-metrics-page")).toBeInTheDocument();
  });
  if (options.repository && options.repository !== "all") {
    await waitFor(() => {
      expect(screen.getByTestId("metrics-repo-select")).toBeInTheDocument();
    });
    fireEvent.change(screen.getByTestId("metrics-repo-select"), {
      target: { value: options.repository },
    });
    await waitFor(() => {
      expect(screen.getByTestId("metrics-repo-select")).toHaveValue(options.repository);
    });
  }
}

async function openDeploymentDetail() {
  await waitFor(() => {
    expect(screen.getByTestId("df-card")).toBeInTheDocument();
  });
  fireEvent.click(screen.getByTestId("df-card"));
  await waitFor(() => {
    expect(screen.getByTestId("deployment-frequency-detail")).toBeInTheDocument();
  });
}

describe("formatLeadTimeHours", () => {
  it("does not display null as zero", () => {
    expect(formatLeadTimeHours(null)).toBe("Unavailable");
    expect(formatLeadTimeHours(undefined)).toBe("Unavailable");
  });
});

describe("EngineeringMetricsPage Phase 3b", () => {
  beforeEach(() => {
    mockDefaultApis();
  });

  it("defaults the reporting period to July 1 – November 30 2026 inclusive", async () => {
    await renderPage();
    expect(screen.getByLabelText("From (UTC, inclusive)")).toHaveValue("2026-07-01");
    expect(screen.getByLabelText("To (UTC, inclusive)")).toHaveValue("2026-11-30");
    await waitFor(() => {
      expect(analyticsApi.getUnifiedEngineeringMetrics).toHaveBeenCalledWith(
        expect.objectContaining({ from: "2026-07-01", to: "2026-12-01" }),
        expect.any(AbortSignal),
      );
    });
    expect(screen.getByTestId("metrics-org-select")).toHaveValue("all");
    expect(screen.getByTestId("metrics-repo-select")).toHaveValue("all");
  });

  it("renders deployment frequency card with component breakdown", async () => {
    await renderPage({ repository: "indiacollab/India-collaboration-frontend" });
    await waitFor(() => {
      expect(screen.getByTestId("df-card")).toBeInTheDocument();
    });
    expect(screen.getByTestId("df-value")).toHaveTextContent("2");
    expect(screen.queryByTestId("df-view-details")).not.toBeInTheDocument();
    fireEvent.click(screen.getByTestId("df-card"));
    await waitFor(() => {
      expect(screen.getByTestId("df-component-breakdown")).toHaveTextContent("Frontend: 2");
    });
    expect(screen.getByTestId("df-component-breakdown")).toHaveTextContent("Backend: 0");
    expect(screen.getByTestId("df-component-breakdown")).toHaveTextContent(
      "Total component events: 2",
    );
  });

  it("renders lead time median and mean", async () => {
    await renderPage({ repository: "indiacollab/India-collaboration-frontend" });
    await waitFor(() => {
      expect(screen.getByTestId("lt-card")).toBeInTheDocument();
    });
    expect(screen.getByTestId("lt-median")).toHaveTextContent("1.0 d");
    expect(screen.queryByTestId("lt-view-details")).not.toBeInTheDocument();
    fireEvent.click(screen.getByTestId("lt-card"));
    await waitFor(() => {
      expect(screen.getByTestId("lt-mean")).toHaveTextContent("Mean:");
    });
    expect(screen.getByTestId("lt-mean")).toHaveTextContent("1.3 d");
  });

  it("shows unavailable state without fabricating zero", async () => {
    vi.mocked(analyticsApi.getUnifiedEngineeringMetrics).mockResolvedValue(
      unifiedMetricsResponseFromMetrics(metricsResponse({
        deployment_frequency: {
          ...metricsResponse().deployment_frequency,
          available: false,
          value: null,
          sample_complete: false,
          reason: "Incomplete history",
        },
        lead_time_for_changes: {
          ...metricsResponse().lead_time_for_changes,
          available: false,
          value: null,
          median: null,
          mean: null,
          sample_count: 0,
          reason: "No baseline",
        },
      })),
    );
    await renderPage({ repository: "indiacollab/India-collaboration-frontend" });
    await waitFor(() => {
      expect(screen.getByTestId("df-value")).toHaveTextContent("Unavailable");
    });
    expect(screen.getByTestId("lt-median")).toHaveTextContent("Unavailable");
    expect(screen.getByTestId("df-value").textContent).not.toBe("0");
  });

  it("shows incomplete data warning", async () => {
    vi.mocked(analyticsApi.getUnifiedEngineeringMetrics).mockResolvedValue(
      unifiedMetricsResponseFromMetrics(metricsResponse({
        deployment_frequency: {
          ...metricsResponse().deployment_frequency,
          sample_complete: false,
        },
        lead_time_for_changes: {
          ...metricsResponse().lead_time_for_changes,
          sample_complete: false,
          warnings: ["Truncated commit comparison"],
        },
        warnings: ["Deployment history may be incomplete"],
      })),
    );
    await renderPage({ repository: "indiacollab/India-collaboration-frontend" });
    await waitFor(() => {
      expect(screen.getByTestId("df-incomplete")).toBeInTheDocument();
    });
    expect(screen.getByTestId("lt-incomplete")).toBeInTheDocument();
    expect(screen.queryByTestId("metrics-warnings")).not.toBeInTheDocument();
    expect(screen.queryByText(/Warnings and completeness/i)).not.toBeInTheDocument();
    fireEvent.click(screen.getByTestId("lt-card"));
    await waitFor(() => {
      expect(screen.getByTestId("lt-warnings")).toHaveTextContent("Truncated");
    });
  });

  it("keeps metric warnings inside detail views instead of the main dashboard", async () => {
    vi.mocked(analyticsApi.getUnifiedEngineeringMetrics).mockResolvedValue(
      unifiedMetricsResponseFromMetrics(metricsResponse({
        production_deployment_failure_rate: {
          ...metricsResponse().production_deployment_failure_rate,
          warnings: [
            "Operational proxy only — not incident-based DORA Change Failure Rate.",
            "Deployment x uses fallback timestamp source=updated_at (not exact completed_at).",
          ],
        },
        code_churn: {
          ...metricsResponse().code_churn,
          warnings: ["Historical lookback for merged PRs was incomplete"],
        },
        file_revisit_rate: {
          ...metricsResponse().file_revisit_rate,
          available: false,
          value: null,
          sample_complete: false,
          reason: "Incomplete file history",
          warnings: ["File Revisit sample is incomplete due to lookback"],
        },
        warnings: [
          "Production deployment fetch window: lookback=90d, lookahead=90d (development workflows excluded from this request).",
        ],
      })),
    );
    await renderPage({ repository: "indiacollab/India-collaboration-frontend" });
    await waitFor(() => {
      expect(screen.getByTestId("failure-rate-card")).toBeInTheDocument();
    });
    expect(screen.queryByTestId("metrics-warnings")).not.toBeInTheDocument();
    expect(screen.queryByTestId("repository-warnings")).not.toBeInTheDocument();
    expect(screen.queryByText(/Warnings and completeness/i)).not.toBeInTheDocument();

    fireEvent.click(screen.getByTestId("failure-rate-card"));
    await waitFor(() => {
      expect(screen.getByTestId("failure-rate-warnings")).toHaveTextContent("updated_at");
    });
    fireEvent.click(screen.getByTestId("metrics-detail-back"));

    fireEvent.click(screen.getByTestId("code-churn-card"));
    await waitFor(() => {
      expect(screen.getByTestId("code-churn-warnings")).toHaveTextContent("lookback");
    });
    fireEvent.click(screen.getByTestId("metrics-detail-back"));

    fireEvent.click(screen.getByTestId("file-revisit-card"));
    await waitFor(() => {
      expect(screen.getByTestId("file-revisit-warnings")).toHaveTextContent("File Revisit");
    });
  });

  it("shows empty reporting period note for genuine zero", async () => {
    vi.mocked(analyticsApi.getUnifiedEngineeringMetrics).mockResolvedValue(
      unifiedMetricsResponseFromMetrics(metricsResponse({
        deployment_frequency: {
          ...metricsResponse().deployment_frequency,
          value: 0,
          by_component: { frontend: 0, backend: 0, total: 0 },
          deployment_ids: [],
        },
        lead_time_for_changes: {
          ...metricsResponse().lead_time_for_changes,
          available: false,
          value: null,
          median: null,
          mean: null,
          sample_count: 0,
          reason: "No successful production deployments",
          supporting_commits: [],
        },
      })),
    );
    vi.mocked(analyticsApi.getDeploymentHistory).mockResolvedValue(
      historyResponse({ items: [], total_matched: 0 }),
    );
    await renderPage({ repository: "indiacollab/India-collaboration-frontend" });
    await waitFor(() => {
      expect(screen.getByTestId("empty-reporting-period")).toBeInTheDocument();
    });
    expect(screen.getByTestId("df-value")).toHaveTextContent("0");
  });

  it("shows independent loading states", async () => {
    let resolveMetrics: (value: UnifiedEngineeringMetricsResponse) => void = () => undefined;
    let resolveHistory: (value: DeploymentHistoryResponse) => void = () => undefined;
    vi.mocked(analyticsApi.getUnifiedEngineeringMetrics).mockImplementation(
      () =>
        new Promise((resolve) => {
          resolveMetrics = resolve;
        }),
    );
    vi.mocked(analyticsApi.getDeploymentHistory).mockImplementation(
      () =>
        new Promise((resolve) => {
          resolveHistory = resolve;
        }),
    );
    await renderPage({ repository: "indiacollab/India-collaboration-frontend" });
    await waitFor(() => {
      expect(screen.getByTestId("history-loading")).toBeInTheDocument();
      expect(screen.getByTestId("metrics-loading")).toBeInTheDocument();
    });
    resolveHistory(historyResponse());
    await waitFor(() => {
      expect(screen.getByTestId("deployments-table")).toBeInTheDocument();
    });
    expect(screen.getByTestId("metrics-loading")).toBeInTheDocument();
    resolveMetrics(unifiedMetricsResponseFromMetrics(metricsResponse()) as never);
    await waitFor(() => {
      expect(screen.getByTestId("df-card")).toBeInTheDocument();
    });
  });

  it("shows API error state for metrics without clearing history", async () => {
    vi.mocked(analyticsApi.getUnifiedEngineeringMetrics).mockRejectedValue(
      new ApiError("Boom", 500, { code: "github_api_error", message: "Boom" }),
    );
    vi.mocked(analyticsApi.getDeploymentHistory).mockResolvedValue(historyResponse());
    await renderPage({ repository: "indiacollab/India-collaboration-frontend" });
    await waitFor(() => {
      expect(screen.getByTestId("metrics-error")).toBeInTheDocument();
    });
    expect(screen.getByTestId("deployments-table")).toBeInTheDocument();
  });

  it("keeps development vs production labels in history", async () => {
    await renderPage({ repository: "indiacollab/India-collaboration-frontend" });
    await openDeploymentDetail();
    await waitFor(() => {
      expect(screen.getByTestId("deployments-table")).toBeInTheDocument();
    });
    const labels = screen.getAllByTestId("environment-badge").map((el) => el.textContent);
    expect(labels).toContain("Production");
    expect(labels).toContain("Development");
  });
});

describe("EngineeringMetricsPage Phase 3c", () => {
  beforeEach(() => {
    mockDefaultApis();
  });

  it("renders failure rate card with counts and component breakdown", async () => {
    await renderPage({ repository: "indiacollab/India-collaboration-frontend" });
    await waitFor(() => {
      expect(screen.getByTestId("failure-rate-card")).toBeInTheDocument();
    });
    expect(screen.getByTestId("failure-rate-value")).toHaveTextContent("33.3%");
    expect(screen.queryByTestId("failure-rate-view-details")).not.toBeInTheDocument();
    expect(screen.getByTestId("proxy-disclaimer")).toBeInTheDocument();
    fireEvent.click(screen.getByTestId("failure-rate-card"));
    await waitFor(() => {
      expect(screen.getByTestId("failure-rate-counts")).toHaveTextContent("Failed: 1");
    });
    expect(screen.getByTestId("failure-rate-counts")).toHaveTextContent("Successful: 2");
    expect(screen.getByTestId("failure-rate-components")).toHaveTextContent("Frontend:");
  });

  it("renders recovery time median/mean and matches", async () => {
    await renderPage({ repository: "indiacollab/India-collaboration-frontend" });
    await waitFor(() => {
      expect(screen.getByTestId("recovery-card")).toBeInTheDocument();
    });
    expect(screen.getByTestId("recovery-median")).toHaveTextContent("4.00 h");
    expect(screen.queryByTestId("recovery-view-details")).not.toBeInTheDocument();
    expect(screen.queryByTestId("recovery-matches-table")).not.toBeInTheDocument();
    fireEvent.click(screen.getByTestId("recovery-card"));
    expect(screen.getByTestId("recovery-detail")).toBeInTheDocument();
    expect(screen.getByTestId("recovery-mean")).toHaveTextContent("Matched: 1");
    expect(screen.getByTestId("recovery-matches-table")).toBeInTheDocument();
    expect(screen.getByTestId("recovery-match-row")).toBeInTheDocument();
    fireEvent.click(screen.getByTestId("metrics-detail-back"));
    expect(screen.getByTestId("recovery-card")).toBeInTheDocument();
    expect(screen.queryByTestId("recovery-detail")).not.toBeInTheDocument();
  });

  it("shows unmatched failures", async () => {
    vi.mocked(analyticsApi.getUnifiedEngineeringMetrics).mockResolvedValue(
      unifiedMetricsResponseFromMetrics(metricsResponse({
        deployment_recovery_time: {
          ...metricsResponse().deployment_recovery_time,
          available: false,
          value: null,
          median: null,
          mean: null,
          sample_count: 0,
          matched_failures: 0,
          unmatched_failures: 1,
          sample_complete: false,
          reason: "No matched pairs",
          matches: [
            {
              failure_deployment_id: "indiacollab/India-collaboration-frontend/actions/99",
              recovery_deployment_id: null,
              component: "frontend",
              failed_at: "2024-06-05T10:00:00+00:00",
              recovered_at: null,
              failure_timestamp_source: "completed_at",
              recovery_timestamp_source: null,
              recovery_hours: null,
              matched: false,
              shared_recovery_success: false,
              unmatched_reason: "No subsequent successful production deployment",
              warnings: [],
            },
          ],
        },
      })),
    );
    await renderPage({ repository: "indiacollab/India-collaboration-frontend" });
    await waitFor(() => {
      expect(screen.getByTestId("recovery-card")).toBeInTheDocument();
    });
    expect(screen.getByTestId("recovery-median")).toHaveTextContent("Unavailable");
    fireEvent.click(screen.getByTestId("recovery-card"));
    expect(screen.getByTestId("unmatched-failure-row")).toBeInTheDocument();
  });

  it("shows unavailable failure/recovery without fabricating zero", async () => {
    vi.mocked(analyticsApi.getUnifiedEngineeringMetrics).mockResolvedValue(
      unifiedMetricsResponseFromMetrics(metricsResponse({
        production_deployment_failure_rate: {
          ...metricsResponse().production_deployment_failure_rate,
          available: false,
          value: null,
          sample_complete: false,
          reason: "Incomplete history",
          warnings: ["Incomplete history"],
        },
        deployment_recovery_time: {
          ...metricsResponse().deployment_recovery_time,
          available: false,
          value: null,
          median: null,
          mean: null,
          sample_count: 0,
          matches: [],
          sample_complete: false,
          reason: "Incomplete history",
        },
      })),
    );
    await renderPage({ repository: "indiacollab/India-collaboration-frontend" });
    await waitFor(() => {
      expect(screen.getByTestId("failure-rate-value")).toHaveTextContent("Unavailable");
    });
    expect(screen.getByTestId("failure-rate-value").textContent).not.toBe("0%");
    expect(screen.getByTestId("recovery-median")).toHaveTextContent("Unavailable");
    expect(screen.queryByTestId("failure-rate-incomplete")).not.toBeInTheDocument();
  });

  it("surfaces timestamp fallback warnings", async () => {
    vi.mocked(analyticsApi.getUnifiedEngineeringMetrics).mockResolvedValue(
      unifiedMetricsResponseFromMetrics(metricsResponse({
        production_deployment_failure_rate: {
          ...metricsResponse().production_deployment_failure_rate,
          warnings: [
            "Deployment x uses fallback timestamp source=updated_at (not exact completed_at).",
          ],
        },
      })),
    );
    await renderPage({ repository: "indiacollab/India-collaboration-frontend" });
    await waitFor(() => {
      expect(screen.getByTestId("failure-rate-card")).toBeInTheDocument();
    });
    expect(screen.queryByTestId("metrics-warnings")).not.toBeInTheDocument();
    fireEvent.click(screen.getByTestId("failure-rate-card"));
    await waitFor(() => {
      expect(screen.getByTestId("failure-rate-warnings")).toHaveTextContent("updated_at");
    });
  });
});

describe("EngineeringMetricsPage Phase 3d", () => {
  beforeEach(() => {
    mockDefaultApis();
  });

  it("renders code churn totals, additions/deletions, and averages", async () => {
    await renderPage({ repository: "indiacollab/India-collaboration-frontend" });
    await waitFor(() => {
      expect(screen.getByTestId("code-churn-card")).toBeInTheDocument();
    });
    expect(screen.getByTestId("code-churn-value")).toHaveTextContent("42");
    expect(screen.getByTestId("code-churn-view-details")).toBeInTheDocument();
    fireEvent.click(screen.getByTestId("code-churn-view-details"));
    await waitFor(() => {
      expect(screen.getByTestId("code-churn-additions-deletions")).toHaveTextContent(
        "Additions: 30",
      );
    });
    expect(screen.getByTestId("code-churn-additions-deletions")).toHaveTextContent(
      "Deletions: 12",
    );
    expect(screen.getByTestId("code-churn-averages")).toHaveTextContent("Avg / PR: 21.0");
    expect(screen.getByTestId("code-churn-averages")).toHaveTextContent("Median / PR: 21.0");
    expect(screen.getByTestId("code-churn-counts")).toHaveTextContent("Eligible PRs: 2");
    expect(screen.getByTestId("code-churn-counts")).toHaveTextContent("Measured: 2");
  });

  it("renders PR-level churn breakdown", async () => {
    await renderPage({ repository: "indiacollab/India-collaboration-frontend" });
    await waitFor(() => {
      expect(screen.getByTestId("code-churn-card")).toBeInTheDocument();
    });
    fireEvent.click(screen.getByTestId("code-churn-card"));
    expect(screen.getByTestId("code-churn-detail")).toBeInTheDocument();
    expect(screen.getByTestId("code-churn-pr-table")).toBeInTheDocument();
    const rows = screen.getAllByTestId("code-churn-pr-row");
    expect(rows).toHaveLength(2);
    expect(rows[0]).toHaveTextContent("#10");
    expect(rows[0]).toHaveTextContent("25");
  });

  it("opens additions drill-down, loads PR files on demand, and renders a line diff", async () => {
    vi.mocked(repositoryApi.listPullRequestFiles).mockResolvedValue({
      items: [
        {
          filename: "src/auth.py",
          status: "modified",
          additions: 2,
          deletions: 1,
          changes: 3,
          previous_filename: null,
          patch: ["@@ -1,2 +1,3 @@", " keep", "-old", "+new", "+also"].join("\n"),
          blob_url: null,
          raw_url: null,
          contents_url: null,
        },
        {
          filename: "README.md",
          status: "modified",
          additions: 1,
          deletions: 0,
          changes: 1,
          previous_filename: null,
          patch: null,
          blob_url: null,
          raw_url: null,
          contents_url: null,
        },
      ],
      page: 1,
      per_page: 30,
      has_next: false,
    });

    await renderPage({ repository: "indiacollab/India-collaboration-frontend" });
    await waitFor(() => {
      expect(screen.getByTestId("code-churn-card")).toBeInTheDocument();
    });
    fireEvent.click(screen.getByTestId("code-churn-view-details"));
    await waitFor(() => {
      expect(screen.getByTestId("code-churn-additions-link")).toBeInTheDocument();
    });

    fireEvent.click(screen.getByTestId("code-churn-additions-link"));
    expect(screen.getByTestId("code-churn-metric-drilldown")).toBeInTheDocument();
    const prItems = screen.getAllByTestId("cc-diff-pr-item");
    expect(prItems.length).toBeGreaterThanOrEqual(1);
    expect(prItems[0]).toHaveTextContent("#10");
    expect(prItems[0]).toHaveTextContent("Auth");
    expect(prItems[0]).toHaveTextContent("alice");

    fireEvent.click(prItems[0]);
    await waitFor(() => {
      expect(repositoryApi.listPullRequestFiles).toHaveBeenCalledWith(
        "indiacollab",
        "India-collaboration-frontend",
        10,
        1,
        30,
      );
    });
    await waitFor(() => {
      expect(screen.getByTestId("cc-diff-viewer")).toBeInTheDocument();
    });
    expect(screen.getByTestId("cc-diff-filepath")).toHaveTextContent("src/auth.py");
    expect(screen.getByTestId("cc-diff-filestats")).toHaveTextContent("+2");
    expect(screen.getAllByTestId("cc-diff-line").length).toBeGreaterThan(2);

    fireEvent.click(screen.getByText("README.md"));
    await waitFor(() => {
      expect(screen.getByTestId("cc-diff-unavailable")).toBeInTheDocument();
    });
    expect(screen.queryByTestId("cc-diff-viewer")).not.toBeInTheDocument();
  });

  it("shows an error state when PR file fetch fails", async () => {
    vi.mocked(repositoryApi.listPullRequestFiles).mockRejectedValue(
      new Error("GitHub rate limit exceeded"),
    );
    await renderPage({ repository: "indiacollab/India-collaboration-frontend" });
    await waitFor(() => {
      expect(screen.getByTestId("code-churn-card")).toBeInTheDocument();
    });
    fireEvent.click(screen.getByTestId("code-churn-card"));
    fireEvent.click(screen.getByTestId("code-churn-deletions-link"));
    fireEvent.click(screen.getAllByTestId("cc-diff-pr-item")[0]);
    await waitFor(() => {
      expect(screen.getByTestId("cc-diff-files-error")).toHaveTextContent(
        "GitHub rate limit exceeded",
      );
    });
  });

  it("renders file revisit rate, window, and samples", async () => {
    await renderPage({ repository: "indiacollab/India-collaboration-frontend" });
    await waitFor(() => {
      expect(screen.getByTestId("file-revisit-card")).toBeInTheDocument();
    });
    expect(screen.getByTestId("file-revisit-value")).toHaveTextContent("50.0%");
    expect(screen.getByTestId("file-revisit-view-details")).toBeInTheDocument();
    expect(screen.queryByTestId("file-revisit-table")).not.toBeInTheDocument();
    fireEvent.click(screen.getByTestId("file-revisit-view-details"));
    expect(screen.getByTestId("file-revisit-detail")).toBeInTheDocument();
    expect(screen.getByTestId("file-revisit-counts")).toHaveTextContent("Touched: 2");
    expect(screen.getByTestId("file-revisit-counts")).toHaveTextContent("Revisited: 1");
    expect(screen.getByTestId("file-revisit-window")).toHaveTextContent("30 days");
    expect(screen.getByTestId("file-revisit-disclaimer")).toHaveTextContent("NOT automatically");
    expect(screen.getByTestId("file-revisit-table")).toBeInTheDocument();
    expect(screen.getByText("src/auth.py")).toBeInTheDocument();
  });

  it("shows missing-size warnings without fabricating zero churn", async () => {
    vi.mocked(analyticsApi.getUnifiedEngineeringMetrics).mockResolvedValue(
      unifiedMetricsResponseFromMetrics(metricsResponse({
        code_churn: {
          ...metricsResponse().code_churn,
          available: false,
          value: null,
          total_churn: null,
          total_additions: null,
          total_deletions: null,
          average_churn_per_pr: null,
          median_churn_per_pr: null,
          measured_pr_count: 1,
          missing_size_pr_count: 1,
          sample_complete: false,
          reason: "PR size data incomplete",
          warnings: ["PR #10 missing additions/deletions"],
          pull_requests: [
            {
              number: 10,
              title: "Auth",
              html_url: "https://github.com/indiacollab/India-collaboration-frontend/pull/10",
              user_login: "alice",
              merged_at: "2024-06-02T12:00:00+00:00",
              additions: null,
              deletions: null,
              changed_files: null,
              churn: null,
              size_available: false,
              warnings: ["missing size"],
            },
          ],
        },
      })),
    );
    await renderPage({ repository: "indiacollab/India-collaboration-frontend" });
    await waitFor(() => {
      expect(screen.getByTestId("code-churn-value")).toHaveTextContent("Unavailable");
    });
    expect(screen.getByTestId("code-churn-value").textContent).not.toBe("0");
    expect(screen.queryByTestId("code-churn-incomplete")).not.toBeInTheDocument();
    expect(screen.queryByTestId("metrics-warnings")).not.toBeInTheDocument();
    fireEvent.click(screen.getByTestId("code-churn-card"));
    await waitFor(() => {
      expect(screen.getByTestId("code-churn-warnings")).toHaveTextContent("missing additions");
    });
  });

  it("shows incomplete history for file revisit without false zero", async () => {
    vi.mocked(analyticsApi.getUnifiedEngineeringMetrics).mockResolvedValue(
      unifiedMetricsResponseFromMetrics(metricsResponse({
        file_revisit_rate: {
          ...metricsResponse().file_revisit_rate,
          available: false,
          value: null,
          sample_complete: false,
          reason: "Incomplete file history",
          warnings: ["Historical lookback truncated; revisit rate unavailable"],
          files: [],
        },
      })),
    );
    await renderPage({ repository: "indiacollab/India-collaboration-frontend" });
    await waitFor(() => {
      expect(screen.getByTestId("file-revisit-value")).toHaveTextContent("Unavailable");
    });
    expect(screen.getByTestId("file-revisit-value").textContent).not.toBe("0%");
    expect(screen.queryByTestId("file-revisit-incomplete")).not.toBeInTheDocument();
    expect(screen.queryByTestId("metrics-warnings")).not.toBeInTheDocument();
    fireEvent.click(screen.getByTestId("file-revisit-card"));
    await waitFor(() => {
      expect(screen.getByTestId("file-revisit-warnings")).toHaveTextContent("lookback");
    });
  });

  it("shows empty state for zero churn with complete sample", async () => {
    vi.mocked(analyticsApi.getUnifiedEngineeringMetrics).mockResolvedValue(
      unifiedMetricsResponseFromMetrics(metricsResponse({
        code_churn: {
          ...metricsResponse().code_churn,
          available: true,
          value: 0,
          total_churn: 0,
          total_additions: 0,
          total_deletions: 0,
          average_churn_per_pr: null,
          median_churn_per_pr: null,
          eligible_pr_count: 0,
          measured_pr_count: 0,
          sample_complete: true,
          pull_requests: [],
        },
      })),
    );
    await renderPage({ repository: "indiacollab/India-collaboration-frontend" });
    await waitFor(() => {
      expect(screen.getByTestId("code-churn-empty")).toBeInTheDocument();
    });
    expect(screen.getByTestId("code-churn-value")).toHaveTextContent("0");
  });

  it("shows loading and error states for churn section data path", async () => {
    let resolveMetrics: (value: UnifiedEngineeringMetricsResponse) => void = () => undefined;
    vi.mocked(analyticsApi.getUnifiedEngineeringMetrics).mockImplementation(
      () =>
        new Promise((resolve) => {
          resolveMetrics = resolve;
        }),
    );
    vi.mocked(analyticsApi.getDeploymentHistory).mockResolvedValue(historyResponse());
    await renderPage({ repository: "indiacollab/India-collaboration-frontend" });
    await waitFor(() => {
      expect(screen.getByTestId("metrics-loading")).toBeInTheDocument();
      expect(screen.getByTestId("deployments-table")).toBeInTheDocument();
    });
    resolveMetrics(unifiedMetricsResponseFromMetrics(metricsResponse()) as never);
    await waitFor(() => {
      expect(screen.getByTestId("code-churn-card")).toBeInTheDocument();
    });
  });
});

describe("EngineeringMetricsPage loading UX", () => {
  beforeEach(() => {
    mockDefaultApis();
  });

  it("shows deployment history before metrics finish", async () => {
    let resolveMetrics: (value: UnifiedEngineeringMetricsResponse) => void = () => undefined;
    vi.mocked(analyticsApi.getDeploymentHistory).mockResolvedValue(historyResponse());
    vi.mocked(analyticsApi.getUnifiedEngineeringMetrics).mockImplementation(
      () =>
        new Promise((resolve) => {
          resolveMetrics = resolve;
        }),
    );
    await renderPage({ repository: "indiacollab/India-collaboration-frontend" });
    await waitFor(() => {
      expect(screen.getByTestId("deployments-table")).toBeInTheDocument();
    });
    expect(screen.getByTestId("metrics-loading")).toBeInTheDocument();
    expect(screen.queryByTestId("df-card")).not.toBeInTheDocument();
    resolveMetrics(unifiedMetricsResponseFromMetrics(metricsResponse()) as never);
    await waitFor(() => {
      expect(screen.getByTestId("df-card")).toBeInTheDocument();
    });
  });

  it("keeps history when metrics fail", async () => {
    vi.mocked(analyticsApi.getDeploymentHistory).mockResolvedValue(historyResponse());
    vi.mocked(analyticsApi.getUnifiedEngineeringMetrics).mockRejectedValue(
      new ApiError("Metrics boom", 500, { code: "github_api_error", message: "Metrics boom" }),
    );
    await renderPage({ repository: "indiacollab/India-collaboration-frontend" });
    await waitFor(() => {
      expect(screen.getByTestId("metrics-error")).toBeInTheDocument();
    });
    expect(screen.getByTestId("deployments-table")).toBeInTheDocument();
    expect(screen.getByTestId("load-status")).toHaveTextContent("Deployment history: Loaded");
  });

  it("keeps metrics when history fails", async () => {
    vi.mocked(analyticsApi.getDeploymentHistory).mockRejectedValue(
      new ApiError("History boom", 500, { code: "github_api_error", message: "History boom" }),
    );
    vi.mocked(analyticsApi.getUnifiedEngineeringMetrics).mockResolvedValue(unifiedMetricsResponseFromMetrics(metricsResponse()));
    await renderPage({ repository: "indiacollab/India-collaboration-frontend" });
    await waitFor(() => {
      expect(screen.getByTestId("history-error")).toBeInTheDocument();
    });
    expect(screen.getByTestId("df-card")).toBeInTheDocument();
    expect(screen.queryByTestId("deployments-table")).not.toBeInTheDocument();
  });

  it("passes AbortSignal and cancels on date-range change", async () => {
    const metricsSignals: AbortSignal[] = [];
    const historySignals: AbortSignal[] = [];
    vi.mocked(analyticsApi.getDeploymentHistory).mockImplementation(
      (_o, _r, _q, signal) => {
        if (signal) {
          historySignals.push(signal);
        }
        return Promise.resolve(historyResponse());
      },
    );
    vi.mocked(analyticsApi.getUnifiedEngineeringMetrics).mockImplementation(
      (_query, signal) => {
        if (signal) {
          metricsSignals.push(signal);
        }
        return new Promise((resolve) => {
          window.setTimeout(
            () => resolve(unifiedMetricsResponseFromMetrics(metricsResponse())),
            50,
          );
        });
      },
    );
    await renderPage({ repository: "indiacollab/India-collaboration-frontend" });
    await waitFor(() => {
      expect(metricsSignals.length).toBeGreaterThanOrEqual(1);
    });
    const firstMetricsSignal = metricsSignals[0];
    const fromInput = screen.getByLabelText("From (UTC, inclusive)");
    fireEvent.change(fromInput, { target: { value: "2024-05-01" } });
    await waitFor(() => {
      expect(firstMetricsSignal.aborted).toBe(true);
      expect(metricsSignals.length).toBeGreaterThan(1);
    });
  });

  it("does not show an error for intentional cancellation", async () => {
    const { RequestAbortedError } = await import("@/services/apiClient");
    vi.mocked(analyticsApi.getDeploymentHistory).mockResolvedValue(historyResponse());
    vi.mocked(analyticsApi.getUnifiedEngineeringMetrics).mockRejectedValue(new RequestAbortedError());
    await renderPage({ repository: "indiacollab/India-collaboration-frontend" });
    await waitFor(() => {
      expect(screen.getByTestId("deployments-table")).toBeInTheDocument();
    });
    expect(screen.queryByTestId("metrics-error")).not.toBeInTheDocument();
  });

  it("ignores stale metrics responses after a newer request", async () => {
    let resolveFirst: (value: UnifiedEngineeringMetricsResponse) => void = () => undefined;
    let call = 0;
    vi.mocked(analyticsApi.getDeploymentHistory).mockResolvedValue(historyResponse());
    vi.mocked(analyticsApi.getUnifiedEngineeringMetrics).mockImplementation(() => {
      call += 1;
      if (call === 1) {
        return new Promise((resolve) => {
          resolveFirst = resolve;
        });
      }
      return Promise.resolve(
        unifiedMetricsResponseFromMetrics(
          metricsResponse({
            deployment_frequency: {
              ...metricsResponse().deployment_frequency,
              value: 9,
            },
          }),
        ),
      );
    });
    await renderPage({ repository: "indiacollab/India-collaboration-frontend" });
    await waitFor(() => {
      expect(call).toBeGreaterThanOrEqual(1);
    });
    const fromInput = screen.getByLabelText("From (UTC, inclusive)");
    fireEvent.change(fromInput, { target: { value: "2024-05-01" } });
    await waitFor(() => {
      expect(call).toBeGreaterThanOrEqual(2);
    });
    resolveFirst(
      unifiedMetricsResponseFromMetrics(
        metricsResponse({
          deployment_frequency: {
            ...metricsResponse().deployment_frequency,
            value: 1,
          },
        }),
      ),
    );
    await waitFor(() => {
      expect(screen.getByTestId("df-value")).toHaveTextContent("9");
    });
    expect(screen.getByTestId("df-value").textContent).not.toBe("1");
  });

  it("supports independent metrics retry", async () => {
    vi.mocked(analyticsApi.getDeploymentHistory).mockResolvedValue(historyResponse());
    vi.mocked(analyticsApi.getUnifiedEngineeringMetrics).mockReset();
    vi.mocked(analyticsApi.getUnifiedEngineeringMetrics).mockRejectedValue(
      new ApiError("Boom", 500, { code: "github_api_error", message: "Boom" }),
    );
    await renderPage({ repository: "indiacollab/India-collaboration-frontend" });
    await waitFor(() => {
      expect(screen.getByTestId("metrics-error")).toBeInTheDocument();
    });
    expect(screen.getByTestId("deployments-table")).toBeInTheDocument();
    vi.mocked(analyticsApi.getUnifiedEngineeringMetrics).mockResolvedValue(
      unifiedMetricsResponseFromMetrics(metricsResponse()),
    );
    fireEvent.click(screen.getByRole("button", { name: "Retry metrics" }));
    await waitFor(() => {
      expect(screen.getByTestId("df-card")).toBeInTheDocument();
    });
  });

  it("keeps history filters functional", async () => {
    vi.mocked(analyticsApi.getDeploymentHistory).mockResolvedValue(historyResponse());
    vi.mocked(analyticsApi.getUnifiedEngineeringMetrics).mockResolvedValue(unifiedMetricsResponseFromMetrics(metricsResponse()));
    await renderPage({ repository: "indiacollab/India-collaboration-frontend" });
    await openDeploymentDetail();
    await waitFor(() => {
      expect(screen.getByTestId("deployments-table")).toBeInTheDocument();
    });
    const envSelect = screen.getByLabelText("History environment");
    fireEvent.change(envSelect, { target: { value: "production" } });
    await waitFor(() => {
      expect(analyticsApi.getDeploymentHistory).toHaveBeenCalledWith(
        "indiacollab",
        "India-collaboration-frontend",
        expect.objectContaining({ environment: "production" }),
        expect.any(AbortSignal),
      );
    });
  });

  it("handles React StrictMode remount without error UI", async () => {
    vi.mocked(analyticsApi.getDeploymentHistory).mockResolvedValue(historyResponse());
    vi.mocked(analyticsApi.getUnifiedEngineeringMetrics).mockResolvedValue(
      unifiedMetricsResponseFromMetrics(metricsResponse()),
    );
    render(
      <StrictMode>
        <MemoryRouter>
          <EngineeringMetricsPage />
        </MemoryRouter>
      </StrictMode>,
    );
    await waitFor(() => {
      expect(screen.getByTestId("engineering-metrics-page")).toBeInTheDocument();
      expect(screen.getByTestId("df-card")).toBeInTheDocument();
    });
    expect(screen.queryByTestId("metrics-error")).not.toBeInTheDocument();
    expect(screen.queryByTestId("history-error")).not.toBeInTheDocument();
  });
});

describe("EngineeringMetricsPage unified catalogue scope", () => {
  beforeEach(() => {
    mockDefaultApis();
  });

  it("defaults to All Organisations and All Repositories using the unified API", async () => {
    await renderPage();
    await waitFor(() => {
      expect(screen.getByTestId("df-card")).toBeInTheDocument();
    });
    expect(screen.getByTestId("metrics-org-select")).toHaveValue("all");
    expect(screen.getByTestId("metrics-repo-select")).toHaveValue("all");
    expect(repositoryApi.getRepositoryCatalogue).toHaveBeenCalled();
    expect(analyticsApi.getUnifiedEngineeringMetrics).toHaveBeenCalledWith(
      expect.objectContaining({
        organisation: undefined,
        repository: undefined,
      }),
      expect.any(AbortSignal),
    );
    for (const testId of [
      "df-card",
      "lt-card",
      "failure-rate-card",
      "recovery-card",
      "code-churn-card",
      "file-revisit-card",
    ]) {
      expect(screen.getByTestId(testId)).toBeInTheDocument();
    }
    expect(screen.getByTestId("delivery-performance-section")).toBeInTheDocument();
    expect(screen.getByTestId("dora-metric-grid")).toBeInTheDocument();
    expect(screen.getByTestId("churn-revisit-section")).toBeInTheDocument();
    expect(screen.getByTestId("churn-revisit-grid")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Engineering Intelligence" })).toBeInTheDocument();
    expect(screen.queryByTestId("organisation-summary-grid")).not.toBeInTheDocument();
    expect(screen.queryByTestId("org-repo-table")).not.toBeInTheDocument();
    expect(screen.queryByTestId("organisation-repo-breakdown")).not.toBeInTheDocument();
    expect(screen.queryByTestId("deployments-table")).not.toBeInTheDocument();
    expect(screen.queryByTestId("deployment-history-panel")).not.toBeInTheDocument();
  });

  it("keeps history filters inside collapsible Advanced Filters", async () => {
    await renderPage();
    const advanced = screen.getByTestId("metrics-advanced-filters");
    expect(advanced.tagName).toBe("DETAILS");
    expect(advanced).toHaveTextContent("Advanced Filters");
    expect(advanced).toContainElement(screen.getByLabelText("History environment"));
    expect(advanced).toContainElement(screen.getByLabelText("History component"));
    expect(advanced).not.toContainElement(screen.getByTestId("metrics-org-select"));
  });

  it("opens deployment frequency detail with history and navigates back", async () => {
    await renderPage({ repository: frontendRepo.full_name });
    await openDeploymentDetail();
    expect(screen.queryByTestId("dora-metric-grid")).not.toBeInTheDocument();
    expect(screen.getByTestId("df-detail-value")).toHaveTextContent("2");
    expect(screen.getByTestId("df-component-breakdown")).toHaveTextContent("Frontend: 2");
    await waitFor(() => {
      expect(screen.getByTestId("deployments-table")).toBeInTheDocument();
    });
    expect(screen.getByTestId("history-pagination")).toBeInTheDocument();
    expect(screen.getByTestId("metrics-scope-selector")).toBeInTheDocument();
    fireEvent.click(screen.getByTestId("metrics-detail-back"));
    expect(screen.queryByTestId("deployment-frequency-detail")).not.toBeInTheDocument();
    expect(screen.getByTestId("dora-metric-grid")).toBeInTheDocument();
    expect(screen.getByTestId("df-card")).toBeInTheDocument();
  });

  it("shows a compact empty state inside deployment frequency detail", async () => {
    vi.mocked(analyticsApi.getDeploymentHistory).mockResolvedValue(
      historyResponse({ items: [], total_matched: 0 }),
    );
    await renderPage({ repository: frontendRepo.full_name });
    await openDeploymentDetail();
    await waitFor(() => {
      expect(screen.getByTestId("deployments-empty")).toBeInTheDocument();
    });
  });

  it("opens failure rate detail with counts, proxy disclaimer, and back navigation", async () => {
    await renderPage({ repository: frontendRepo.full_name });
    await waitFor(() => {
      expect(screen.getByTestId("failure-rate-card")).toBeInTheDocument();
    });
    fireEvent.click(screen.getByTestId("failure-rate-card"));
    expect(screen.getByTestId("failure-rate-detail")).toBeInTheDocument();
    expect(screen.queryByTestId("dora-metric-grid")).not.toBeInTheDocument();
    expect(screen.getByTestId("failure-rate-detail-value")).toHaveTextContent("33.3%");
    expect(screen.getByTestId("failure-rate-counts")).toHaveTextContent("Failed: 1");
    expect(screen.getByTestId("failure-rate-counts")).toHaveTextContent("Successful: 2");
    expect(screen.getByTestId("failure-rate-components")).toHaveTextContent("Frontend:");
    expect(screen.getByTestId("failure-rate-detail-disclaimer")).toHaveTextContent(
      "not incident-based",
    );
    fireEvent.click(screen.getByTestId("metrics-detail-back"));
    expect(screen.queryByTestId("failure-rate-detail")).not.toBeInTheDocument();
    expect(screen.getByTestId("failure-rate-card")).toBeInTheDocument();
  });

  it("filters by organisation and resets incompatible repository selection", async () => {
    await renderPage();
    await waitFor(() => {
      expect(screen.getByTestId("metrics-repo-select")).toBeInTheDocument();
    });
    fireEvent.change(screen.getByTestId("metrics-repo-select"), {
      target: { value: frontendRepo.full_name },
    });
    await waitFor(() => {
      expect(screen.getByTestId("metrics-repo-select")).toHaveValue(frontendRepo.full_name);
    });
    fireEvent.change(screen.getByTestId("metrics-org-select"), {
      target: { value: "indiacollab" },
    });
    expect(screen.getByTestId("metrics-repo-select")).toHaveValue("all");
    await waitFor(() => {
      expect(analyticsApi.getUnifiedEngineeringMetrics).toHaveBeenCalledWith(
        expect.objectContaining({ organisation: "indiacollab", repository: undefined }),
        expect.any(AbortSignal),
      );
    });
  });

  it("loads repository deployment history when a single repository is selected", async () => {
    await renderPage({ repository: frontendRepo.full_name });
    await waitFor(() => {
      expect(analyticsApi.getDeploymentHistory).toHaveBeenCalledWith(
        "indiacollab",
        "India-collaboration-frontend",
        expect.any(Object),
        expect.any(AbortSignal),
      );
    });
    await openDeploymentDetail();
    await waitFor(() => {
      expect(screen.getByTestId("deployments-table")).toBeInTheDocument();
    });
  });

  it("shows partial repository failures as a slim flag without fabricating complete success", async () => {
    vi.mocked(analyticsApi.getUnifiedEngineeringMetrics).mockResolvedValue(
      unifiedMetricsResponse({
        scope: {
          organisation: null,
          repository: null,
          selected_repository_count: 2,
          successful_repository_count: 1,
          partial_repository_count: 0,
          failed_repository_count: 1,
          unconfigured_repository_count: 0,
          deployment_configured_count: 2,
          catalogue_repository_count: 2,
          catalogue_discovery_complete: true,
          catalogue_truncated: false,
        },
        partial: true,
        sample_complete: false,
        deployment_frequency: {
          ...metricsResponse().deployment_frequency,
          available: false,
          value: null,
          sample_complete: false,
          reason: "Configured repository failures prevent complete organisation DORA sample.",
        },
        repositories: [
          {
            full_name: frontendRepo.full_name,
            owner_login: frontendRepo.owner_login,
            name: frontendRepo.name,
            configured: true,
            status: "success",
            connection_id: "c1",
            metrics: metricsResponse(),
            error_code: null,
            error_message: null,
            warnings: [],
            dora_unavailable_reason: null,
          },
          {
            full_name: backendRepo.full_name,
            owner_login: backendRepo.owner_login,
            name: backendRepo.name,
            configured: true,
            status: "failed",
            connection_id: null,
            metrics: null,
            error_code: "github_permission_error",
            error_message: "Actions denied",
            warnings: [],
            dora_unavailable_reason: null,
          },
        ],
        warnings: ["Deployment history failed for indiacollab/india-collaboration-backend."],
      }),
    );
    await renderPage();
    await waitFor(() => {
      expect(screen.getByTestId("df-card")).toBeInTheDocument();
    });
    expect(screen.queryByTestId("unified-partial-flag")).not.toBeInTheDocument();
    expect(screen.queryByTestId("metrics-warnings")).not.toBeInTheDocument();
    expect(screen.queryByText(/Warnings and completeness/i)).not.toBeInTheDocument();
    expect(screen.queryByTestId("org-repo-table")).not.toBeInTheDocument();
    expect(screen.getByTestId("df-value")).toHaveTextContent("Unavailable");
    expect(screen.getByTestId("lt-card")).toBeInTheDocument();
    expect(screen.getByTestId("file-revisit-card")).toBeInTheDocument();
  });

  it("marks incomplete catalogue discovery clearly", async () => {
    vi.mocked(analyticsApi.getUnifiedEngineeringMetrics).mockResolvedValue(
      organisationMetricsResponse({
        scope: {
          ...organisationMetricsResponse().scope,
          catalogue_discovery_complete: false,
          catalogue_truncated: true,
        },
        warnings: ["Repository catalogue discovery is incomplete."],
        deployment_frequency: {
          ...organisationMetricsResponse().deployment_frequency,
          available: false,
          value: null,
          sample_complete: false,
        },
      }),
    );
    await renderPage();
    await waitFor(() => {
      expect(screen.getByTestId("org-discovery-incomplete")).toBeInTheDocument();
    });
    expect(screen.getByTestId("df-value")).toHaveTextContent("Unavailable");
  });

  it("opens lead time detail with supporting commits", async () => {
    await renderPage({ repository: "indiacollab/India-collaboration-frontend" });
    await waitFor(() => {
      expect(screen.getByTestId("lt-card")).toBeInTheDocument();
    });
    expect(screen.queryByTestId("lt-commits-table")).not.toBeInTheDocument();
    fireEvent.click(screen.getByTestId("lt-card"));
    expect(screen.getByTestId("lead-time-detail")).toBeInTheDocument();
    expect(screen.getByTestId("lt-commits-table")).toBeInTheDocument();
  });

  it("opens lead time detail with supporting commits", async () => {
    await renderPage({ repository: "indiacollab/India-collaboration-frontend" });
    await waitFor(() => {
      expect(screen.getByTestId("lt-card")).toBeInTheDocument();
    });
    fireEvent.click(screen.getByTestId("lt-card"));
    await waitFor(() => {
      expect(screen.getByTestId("lead-time-detail")).toBeInTheDocument();
    });
    expect(screen.getByTestId("lt-commits-table")).toBeInTheDocument();
  });

  it("shows loading state while unified metrics resolve", async () => {
    let resolveMetrics: (value: UnifiedEngineeringMetricsResponse) => void = () => undefined;
    vi.mocked(analyticsApi.getUnifiedEngineeringMetrics).mockImplementation(
      () =>
        new Promise((resolve) => {
          resolveMetrics = resolve;
        }),
    );
    await renderPage();
    await waitFor(() => {
      expect(screen.getByTestId("metrics-loading")).toBeInTheDocument();
    });
    expect(screen.queryByTestId("df-card")).not.toBeInTheDocument();
    resolveMetrics(organisationMetricsResponse());
    await waitFor(() => {
      expect(screen.getByTestId("df-card")).toBeInTheDocument();
    });
  });

  it("shows soft rate-limit flag while keeping partial unified metrics", async () => {
    vi.mocked(analyticsApi.getUnifiedEngineeringMetrics).mockResolvedValue(
      organisationMetricsResponse({
        rate_limited: true,
        warnings: ["Unified metrics fan-out stopped because a GitHub rate limit was encountered."],
        deployment_frequency: {
          ...organisationMetricsResponse().deployment_frequency,
          available: false,
          value: null,
          sample_complete: false,
          reason: "Rate limited before complete organisation sample.",
        },
        repositories: [
          {
            full_name: frontendRepo.full_name,
            owner_login: frontendRepo.owner_login,
            name: frontendRepo.name,
            configured: true,
            status: "success",
            connection_id: "c1",
            metrics: metricsResponse(),
            error_code: null,
            error_message: null,
            warnings: [],
            dora_unavailable_reason: null,
          },
          {
            full_name: backendRepo.full_name,
            owner_login: backendRepo.owner_login,
            name: backendRepo.name,
            configured: true,
            status: "failed",
            connection_id: null,
            metrics: null,
            error_code: "github_rate_limit",
            error_message: "Rate limited",
            warnings: [],
            dora_unavailable_reason: null,
          },
        ],
        scope: {
          ...organisationMetricsResponse().scope,
          repos_succeeded: 1,
          repos_failed: 1,
        },
      }),
    );
    await renderPage();
    await waitFor(() => {
      expect(screen.getByTestId("org-rate-limited-flag")).toBeInTheDocument();
    });
    expect(screen.getByTestId("organisation-summary")).toBeInTheDocument();
    expect(screen.getByTestId("df-value")).toHaveTextContent("Unavailable");
    expect(screen.queryByTestId("metrics-rate-limit")).not.toBeInTheDocument();
  });

  it("handles global unified metrics API failure without stale KPIs", async () => {
    vi.mocked(analyticsApi.getUnifiedEngineeringMetrics).mockRejectedValue(
      new ApiError("Boom", 500, { code: "github_api_error", message: "Boom" }),
    );
    await renderPage();
    await waitFor(() => {
      expect(screen.getByTestId("metrics-error")).toBeInTheDocument();
    });
    expect(screen.queryByTestId("df-card")).not.toBeInTheDocument();
    expect(screen.queryByTestId("organisation-summary")).not.toBeInTheDocument();
  });

  it("handles global unified rate-limit API failure", async () => {
    vi.mocked(analyticsApi.getUnifiedEngineeringMetrics).mockRejectedValue(
      new ApiError("Rate limited", 429, { code: "github_rate_limit", message: "Rate limited" }),
    );
    await renderPage();
    await waitFor(() => {
      expect(screen.getByTestId("metrics-rate-limit")).toBeInTheDocument();
    });
    expect(screen.queryByTestId("df-card")).not.toBeInTheDocument();
  });

  it("shows empty eligible and no-DORA unified states", async () => {
    vi.mocked(analyticsApi.getUnifiedEngineeringMetrics).mockResolvedValue(
      unifiedMetricsResponse({
        scope: {
          organisation: null,
          repository: null,
          selected_repository_count: 0,
          successful_repository_count: 0,
          partial_repository_count: 0,
          failed_repository_count: 0,
          unconfigured_repository_count: 0,
          deployment_configured_count: 0,
          catalogue_repository_count: 0,
          catalogue_discovery_complete: true,
          catalogue_truncated: false,
        },
        repositories: [],
        eligible_repositories: [],
        deployment_frequency: {
          ...metricsResponse().deployment_frequency,
          available: false,
          value: null,
          sample_complete: false,
          reason: "No eligible repositories.",
        },
      }),
    );
    await renderPage();
    await waitFor(() => {
      expect(screen.getByTestId("org-no-eligible-repos")).toBeInTheDocument();
    });
    expect(screen.getByTestId("df-value")).toHaveTextContent("Unavailable");

    vi.mocked(analyticsApi.getUnifiedEngineeringMetrics).mockResolvedValue(
      unifiedMetricsResponse({
        scope: {
          organisation: null,
          repository: null,
          selected_repository_count: 2,
          successful_repository_count: 1,
          partial_repository_count: 0,
          failed_repository_count: 0,
          unconfigured_repository_count: 2,
          deployment_configured_count: 0,
          catalogue_repository_count: 2,
          catalogue_discovery_complete: true,
          catalogue_truncated: false,
        },
        repositories: [
          {
            full_name: "indiacollab/docs-site",
            owner_login: "indiacollab",
            name: "docs-site",
            configured: false,
            status: "success",
            connection_id: "c1",
            metrics: metricsResponse({ configured: false }),
            error_code: null,
            error_message: null,
            warnings: [],
            dora_unavailable_reason: "Not configured",
          },
        ],
        deployment_frequency: {
          ...metricsResponse().deployment_frequency,
          available: false,
          value: null,
          sample_complete: false,
          reason: "No configured deployment workflows.",
        },
      }),
    );
    fireEvent.click(screen.getByRole("button", { name: "Refresh data" }));
    await waitFor(() => {
      expect(screen.getByTestId("org-no-dora-repos")).toBeInTheDocument();
    });
    expect(screen.getByTestId("df-value")).toHaveTextContent("Unavailable");
  });

  it("does not show unavailable unified metrics as zero or partial-complete", async () => {
    vi.mocked(analyticsApi.getUnifiedEngineeringMetrics).mockResolvedValue(
      organisationMetricsResponse({
        deployment_frequency: {
          ...organisationMetricsResponse().deployment_frequency,
          available: false,
          value: null,
          sample_complete: false,
          reason: "Unavailable across repositories.",
        },
        lead_time_for_changes: {
          ...organisationMetricsResponse().lead_time_for_changes,
          available: false,
          value: null,
          median: null,
          mean: null,
          sample_complete: false,
        },
        production_deployment_failure_rate: {
          ...organisationMetricsResponse().production_deployment_failure_rate,
          available: false,
          value: null,
          sample_complete: false,
        },
        deployment_recovery_time: {
          ...organisationMetricsResponse().deployment_recovery_time,
          available: false,
          value: null,
          median: null,
          sample_complete: false,
        },
        code_churn: {
          ...organisationMetricsResponse().code_churn,
          available: false,
          value: null,
          total_churn: null,
          sample_complete: false,
        },
        file_revisit_rate: {
          ...organisationMetricsResponse().file_revisit_rate,
          available: false,
          value: null,
          sample_complete: false,
        },
      }),
    );
    await renderPage();
    await waitFor(() => {
      expect(screen.getByTestId("df-value")).toHaveTextContent("Unavailable");
    });
    expect(screen.getByTestId("df-value").textContent).not.toBe("0");
    expect(screen.getByTestId("lt-median")).toHaveTextContent("Unavailable");
    expect(screen.getByTestId("failure-rate-value")).toHaveTextContent("Unavailable");
    expect(screen.getByTestId("code-churn-value")).toHaveTextContent("Unavailable");
    expect(screen.getByTestId("file-revisit-value")).toHaveTextContent("Unavailable");
    expect(screen.queryByTestId("df-incomplete")).not.toBeInTheDocument();
    expect(screen.queryByTestId("code-churn-incomplete")).not.toBeInTheDocument();
  });

  it("loads primary-organisation deployment history when org filter matches connection", async () => {
    await renderPage();
    await waitFor(() => {
      expect(screen.getByTestId("metrics-org-select")).not.toBeDisabled();
    });
    fireEvent.change(screen.getByTestId("metrics-org-select"), {
      target: { value: "indiacollab" },
    });
    await waitFor(() => {
      expect(analyticsApi.getOrganisationDeploymentHistory).toHaveBeenCalled();
    });
  });

});

async function clickRefreshWorkflowDiscovery() {
  const button = await screen.findByTestId("refresh-workflow-discovery");
  fireEvent.click(button);
}

describe("EngineeringMetricsPage workflow discovery status", () => {
  beforeEach(() => {
    mockDefaultApis();
    vi.mocked(workflowRegistryApi.refreshDeploymentWorkflows).mockClear();
  });

  it("does not call discovery on page load or filter changes", async () => {
    await renderPage();
    await waitFor(() => {
      expect(screen.getByTestId("df-card")).toBeInTheDocument();
    });
    expect(workflowRegistryApi.refreshDeploymentWorkflows).not.toHaveBeenCalled();
    fireEvent.change(screen.getByTestId("metrics-org-select"), {
      target: { value: "indiacollab" },
    });
    await waitFor(() => {
      expect(analyticsApi.getUnifiedEngineeringMetrics).toHaveBeenCalled();
    });
    expect(workflowRegistryApi.refreshDeploymentWorkflows).not.toHaveBeenCalled();
    expect(screen.queryByTestId("workflow-discovery-warning")).not.toBeInTheDocument();
    expect(screen.queryByTestId("workflow-discovery-complete")).not.toBeInTheDocument();
  });

  it("does not run discovery when metric Refresh is clicked", async () => {
    await renderPage();
    await waitFor(() => {
      expect(screen.getByTestId("df-card")).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole("button", { name: "Refresh data" }));
    await waitFor(() => {
      expect(analyticsApi.getUnifiedEngineeringMetrics).toHaveBeenCalled();
    });
    expect(workflowRegistryApi.refreshDeploymentWorkflows).not.toHaveBeenCalled();
  });

  it("runs discovery only from Refresh Workflow Discovery and shows completion", async () => {
    await renderPage();
    await clickRefreshWorkflowDiscovery();
    const status = await screen.findByTestId("workflow-discovery-complete");
    expect(workflowRegistryApi.refreshDeploymentWorkflows).toHaveBeenCalledTimes(1);
    expect(status).toHaveTextContent(/Workflow discovery completed/i);
    expect(status).toHaveTextContent(/high-confidence verified/i);
    expect(screen.queryByTestId("workflow-discovery-warning")).not.toBeInTheDocument();
  });

  it("shows a concise warning with repository counts when discovery is partial", async () => {
    vi.mocked(workflowRegistryApi.refreshDeploymentWorkflows).mockResolvedValue(
      discoveryResponse({
        discovery_complete: false,
        discovery_truncated: true,
        discovery_status: "partial",
        catalogue_total: 10,
        repositories_inspected: 7,
        repositories_skipped: 2,
        repositories_failed: 1,
      }),
    );
    await renderPage();
    await clickRefreshWorkflowDiscovery();
    const warning = await screen.findByTestId("workflow-discovery-warning");
    expect(warning).toHaveTextContent(/uncertain or incomplete/i);
    expect(warning).toHaveTextContent("7 of 10 repositories inspected");
    expect(warning).toHaveTextContent("2 skipped");
    expect(warning).toHaveTextContent("1 could not be inspected");
    expect(warning).toHaveTextContent(/excluded from DORA/i);
    expect(warning).toHaveTextContent(/may be incomplete/i);
  });

  it("shows a failed discovery warning without blocking metrics", async () => {
    vi.mocked(workflowRegistryApi.refreshDeploymentWorkflows).mockRejectedValue(
      new ApiError("Discovery unavailable", 500),
    );
    await renderPage();
    await waitFor(() => {
      expect(screen.getByTestId("df-card")).toBeInTheDocument();
    });
    await clickRefreshWorkflowDiscovery();
    const warning = await screen.findByTestId("workflow-discovery-warning");
    expect(warning).toHaveTextContent(/Workflow discovery failed/i);
    expect(warning).toHaveTextContent(/excluded from DORA/i);
    expect(screen.getByTestId("df-card")).toBeInTheDocument();
  });

  it("scopes explicit discovery to the selected organisation", async () => {
    await renderPage();
    await waitFor(() => {
      expect(screen.getByTestId("metrics-org-select")).not.toBeDisabled();
    });
    fireEvent.change(screen.getByTestId("metrics-org-select"), {
      target: { value: "indiacollab" },
    });
    await waitFor(() => {
      expect(screen.getByTestId("metrics-org-select")).toHaveValue("indiacollab");
    });
    await clickRefreshWorkflowDiscovery();
    await waitFor(() => {
      expect(workflowRegistryApi.refreshDeploymentWorkflows).toHaveBeenCalledWith(
        expect.objectContaining({ organisation: "indiacollab" }),
      );
    });
  });

  it("preserves the latest discovery summary when filters change", async () => {
    vi.mocked(workflowRegistryApi.refreshDeploymentWorkflows).mockResolvedValue(
      discoveryResponse({
        discovery_complete: false,
        discovery_truncated: true,
        discovery_status: "partial",
        catalogue_total: 8,
        repositories_inspected: 5,
        repositories_skipped: 3,
        repositories_failed: 0,
      }),
    );
    await renderPage();
    await clickRefreshWorkflowDiscovery();
    expect(await screen.findByTestId("workflow-discovery-warning")).toHaveTextContent(
      "5 of 8 repositories inspected",
    );
    fireEvent.change(screen.getByTestId("metrics-org-select"), {
      target: { value: "indiacollab" },
    });
    await waitFor(() => {
      expect(screen.getByTestId("metrics-org-select")).toHaveValue("indiacollab");
    });
    expect(screen.getByTestId("workflow-discovery-warning")).toHaveTextContent(
      "5 of 8 repositories inspected",
    );
    expect(workflowRegistryApi.refreshDeploymentWorkflows).toHaveBeenCalledTimes(1);
  });

  it("ignores duplicate concurrent discovery clicks", async () => {
    let resolveDiscovery!: (value: WorkflowRegistryListResponse) => void;
    vi.mocked(workflowRegistryApi.refreshDeploymentWorkflows).mockImplementation(
      () =>
        new Promise<WorkflowRegistryListResponse>((resolve) => {
          resolveDiscovery = resolve;
        }),
    );
    await renderPage();
    const button = await screen.findByTestId("refresh-workflow-discovery");
    fireEvent.click(button);
    await screen.findByTestId("workflow-discovery-loading");
    expect(button).toBeDisabled();
    fireEvent.click(button);
    expect(workflowRegistryApi.refreshDeploymentWorkflows).toHaveBeenCalledTimes(1);
    resolveDiscovery(discoveryResponse());
    expect(await screen.findByTestId("workflow-discovery-complete")).toBeInTheDocument();
  });
});

describe("EngineeringMetricsPage PDF overview layout", () => {
  beforeEach(() => {
    mockDefaultApis();
  });

  function weeklyHistory() {
    const base = historyResponse();
    const template = base.items[0];
    const make = (id: number, status: "success" | "failure", completedAt: string) => ({
      ...template,
      deployment_id: `indiacollab/India-collaboration-frontend/actions/${id}`,
      run_id: id,
      environment: "production" as const,
      status,
      conclusion: status,
      completed_at: completedAt,
    });
    const items = [
      make(21, "success", "2026-09-01T10:00:00+00:00"),
      make(22, "failure", "2026-09-02T10:00:00+00:00"),
      make(23, "success", "2026-09-09T10:00:00+00:00"),
      make(24, "success", "2026-09-10T10:00:00+00:00"),
      make(25, "success", "2026-09-16T10:00:00+00:00"),
    ];
    return historyResponse({ items, total_matched: items.length });
  }

  it("renders header actions, synced label, and the four DORA cards without View details links", async () => {
    await renderPage();
    await waitFor(() => {
      expect(screen.getByTestId("df-card")).toBeInTheDocument();
    });
    expect(screen.getByRole("button", { name: "Re-discover workflows" })).toHaveAttribute(
      "data-testid",
      "refresh-workflow-discovery",
    );
    expect(screen.getByTestId("refresh-metrics")).toHaveTextContent("Refresh data");
    expect(screen.getByTestId("metrics-synced")).toHaveTextContent(/^Synced /);
    for (const [testId, title] of [
      ["df-card", "Deployment Frequency"],
      ["lt-card", "Lead Time for Changes"],
      ["failure-rate-card", "Change Failure Rate"],
      ["recovery-card", "Time to Restore"],
    ] as const) {
      const card = screen.getByTestId(testId);
      expect(card).toHaveTextContent(title);
      expect(within(card).queryByText(/View details/i)).not.toBeInTheDocument();
    }
    expect(screen.getByTestId("df-card")).toHaveTextContent("Complete data");
    expect(screen.getByTestId("weekly-trend-card")).toBeInTheDocument();
    expect(screen.getByTestId("repository-metrics-section")).toBeInTheDocument();
    expect(screen.queryByTestId("metrics-footnote")).not.toBeInTheDocument();
    expect(screen.getByTestId("file-revisit-card")).toBeInTheDocument();
  });

  it("applies date presets and toggles custom date inputs", async () => {
    await renderPage();
    await waitFor(() => {
      expect(screen.getByTestId("df-card")).toBeInTheDocument();
    });
    expect(screen.getByTestId("custom-date-inputs")).toBeInTheDocument();

    fireEvent.click(screen.getByTestId("date-preset-30d"));
    expect(screen.queryByTestId("custom-date-inputs")).not.toBeInTheDocument();
    expect(screen.getByTestId("date-range-display")).toHaveTextContent("Nov 1, 2026");
    expect(screen.getByTestId("date-range-display")).toHaveTextContent("Nov 30, 2026");
    await waitFor(() => {
      expect(analyticsApi.getUnifiedEngineeringMetrics).toHaveBeenLastCalledWith(
        expect.objectContaining({ from: "2026-11-01", to: "2026-12-01" }),
        expect.any(AbortSignal),
      );
    });

    fireEvent.click(screen.getByTestId("date-preset-90d"));
    await waitFor(() => {
      expect(analyticsApi.getUnifiedEngineeringMetrics).toHaveBeenLastCalledWith(
        expect.objectContaining({ from: "2026-09-02", to: "2026-12-01" }),
        expect.any(AbortSignal),
      );
    });

    fireEvent.click(screen.getByTestId("date-preset-ytd"));
    await waitFor(() => {
      expect(analyticsApi.getUnifiedEngineeringMetrics).toHaveBeenLastCalledWith(
        expect.objectContaining({ from: "2026-01-01", to: "2026-12-01" }),
        expect.any(AbortSignal),
      );
    });

    fireEvent.click(screen.getByTestId("date-preset-custom"));
    expect(screen.getByLabelText("From (UTC, inclusive)")).toHaveValue("2026-01-01");
    expect(screen.getByLabelText("To (UTC, inclusive)")).toHaveValue("2026-11-30");
  });

  it("switches the weekly trend series and shows empty state without data", async () => {
    await renderPage();
    await waitFor(() => {
      expect(screen.getByTestId("weekly-trend-card")).toBeInTheDocument();
    });
    // Default fixtures have fewer than two weekly points: never invent a chart.
    expect(screen.getByTestId("weekly-trend-empty")).toBeInTheDocument();
    expect(screen.queryByTestId("weekly-trend-chart")).not.toBeInTheDocument();
    for (const id of ["deployments", "lead-time", "failure-rate", "restore"]) {
      fireEvent.click(screen.getByTestId(`trend-toggle-${id}`));
      expect(screen.getByTestId(`trend-toggle-${id}`)).toHaveAttribute("aria-pressed", "true");
    }
  });

  it("renders the weekly trend chart from loaded history samples without KPI sparklines", async () => {
    vi.mocked(analyticsApi.getDeploymentHistory).mockResolvedValue(weeklyHistory());
    await renderPage({ repository: frontendRepo.full_name });
    await waitFor(() => {
      expect(screen.getByTestId("weekly-trend-chart")).toBeInTheDocument();
    });
    expect(screen.queryByTestId("failure-rate-card-sparkline")).not.toBeInTheDocument();
    expect(screen.queryByTestId("df-card-sparkline")).not.toBeInTheDocument();
    expect(screen.queryByTestId("lt-card-sparkline")).not.toBeInTheDocument();
    expect(screen.queryByTestId("recovery-card-sparkline")).not.toBeInTheDocument();
    fireEvent.click(screen.getByTestId("trend-toggle-failure-rate"));
    expect(screen.getByTestId("weekly-trend-chart")).toBeInTheDocument();
    fireEvent.click(screen.getByTestId("trend-toggle-restore"));
    expect(screen.getByTestId("weekly-trend-empty")).toBeInTheDocument();
  });

  it("opens detail views from churn/revisit View details and DORA cards", async () => {
    await renderPage();
    await waitFor(() => {
      expect(screen.getByTestId("code-churn-view-details")).toBeInTheDocument();
    });
    fireEvent.click(screen.getByTestId("code-churn-view-details"));
    expect(screen.getByTestId("code-churn-detail")).toBeInTheDocument();
    fireEvent.click(screen.getByTestId("metrics-detail-back"));
    fireEvent.click(screen.getByTestId("file-revisit-view-details"));
    expect(screen.getByTestId("file-revisit-detail")).toBeInTheDocument();
    fireEvent.click(screen.getByTestId("metrics-detail-back"));
    fireEvent.click(screen.getByTestId("recovery-card"));
    expect(screen.getByTestId("recovery-detail")).toBeInTheDocument();
    fireEvent.click(screen.getByTestId("metrics-detail-back"));
    fireEvent.click(screen.getByTestId("lt-card"));
    expect(screen.getByTestId("lead-time-detail")).toBeInTheDocument();
  });

  it("lists repositories, opens repository detail, and exports CSV", async () => {
    const createObjectURL = vi.fn(() => "blob:mock");
    const revokeObjectURL = vi.fn();
    Object.assign(URL, { createObjectURL, revokeObjectURL });
    const clickSpy = vi
      .spyOn(HTMLAnchorElement.prototype, "click")
      .mockImplementation(() => undefined);

    await renderPage();
    await waitFor(() => {
      expect(screen.getAllByTestId("repository-metrics-row").length).toBeGreaterThan(0);
    });
    const exportButton = screen.getByTestId("export-repository-csv");
    expect(exportButton).toBeEnabled();
    fireEvent.click(exportButton);
    expect(createObjectURL).toHaveBeenCalledTimes(1);
    expect(clickSpy).toHaveBeenCalledTimes(1);
    expect(revokeObjectURL).toHaveBeenCalledWith("blob:mock");

    fireEvent.click(screen.getAllByTestId("repository-metrics-link")[0]);
    expect(screen.getByTestId("repository-detail")).toBeInTheDocument();
    expect(screen.getByTestId("metrics-scope-selector")).toBeInTheDocument();
    expect(screen.getByTestId("metrics-repo-select")).toHaveValue("all");
    clickSpy.mockRestore();
  });
});

describe("EngineeringMetricsPage final POC refinements", () => {
  beforeEach(() => {
    mockDefaultApis();
  });

  function zeroTouchedRevisit(): FileRevisitRateMetric {
    return {
      ...metricsResponse().file_revisit_rate,
      available: true,
      value: 0,
      unique_files_touched: 0,
      unique_files_revisited: 0,
      sample_complete: true,
      reason: null,
      warnings: [],
      files: [],
    };
  }

  function repoMetricsWithRevisit(revisit: FileRevisitRateMetric): EngineeringMetricsResponse {
    return metricsResponse({ file_revisit_rate: revisit });
  }

  /** Multi-repo (organisation / all-repositories) response whose repos all carry `revisit`. */
  function multiRepoWithRevisit(
    revisit: FileRevisitRateMetric,
    scope: Partial<UnifiedEngineeringMetricsResponse["scope"]> = {},
  ): UnifiedEngineeringMetricsResponse {
    const base = unifiedMetricsResponse();
    return unifiedMetricsResponse({
      scope: { ...base.scope, ...scope },
      file_revisit_rate: revisit,
      repositories: base.repositories.map((row) => ({
        ...row,
        metrics: row.metrics ? { ...row.metrics, file_revisit_rate: revisit } : row.metrics,
      })),
    });
  }

  it("shows visible proxy labels on the failure-rate and recovery cards", async () => {
    await renderPage();
    await waitFor(() => {
      expect(screen.getByTestId("failure-rate-card")).toBeInTheDocument();
    });
    const frLabel = within(screen.getByTestId("failure-rate-card")).getByTestId(
      "failure-rate-proxy-label",
    );
    expect(frLabel).toBeVisible();
    expect(frLabel).not.toHaveClass("visually-hidden");
    expect(frLabel).toHaveTextContent(/deployment failure rate proxy/i);
    expect(frLabel).toHaveTextContent(/failed production deployments, not incidents/i);

    const rtLabel = within(screen.getByTestId("recovery-card")).getByTestId(
      "recovery-proxy-label",
    );
    expect(rtLabel).toBeVisible();
    expect(rtLabel).not.toHaveClass("visually-hidden");
    expect(rtLabel).toHaveTextContent(/deployment recovery time/i);
    expect(rtLabel).toHaveTextContent(/failed deployment to the next successful deployment/i);

    // Genuine DORA metrics keep their titles and carry no proxy label.
    expect(screen.getByTestId("df-card")).toHaveTextContent("Deployment Frequency");
    expect(screen.getByTestId("lt-card")).toHaveTextContent("Lead Time for Changes");
    expect(screen.getByTestId("df-card").querySelector(".eo-kpi-subtitle")).toBeNull();
    expect(screen.getByTestId("lt-card").querySelector(".eo-kpi-subtitle")).toBeNull();
  });

  it("omits DORA bands for proxy metrics but keeps them for genuine DORA metrics", async () => {
    await renderPage();
    await waitFor(() => {
      expect(screen.getByTestId("failure-rate-value")).toHaveTextContent("33.3%");
    });
    // Values are unchanged; only the band is removed.
    expect(screen.getByTestId("recovery-median")).not.toHaveTextContent("Unavailable");
    expect(screen.queryByTestId("failure-rate-band")).not.toBeInTheDocument();
    expect(screen.queryByTestId("recovery-band")).not.toBeInTheDocument();
    for (const id of ["failure-rate-card", "recovery-card"]) {
      expect(
        within(screen.getByTestId(id)).queryByText(/^(Elite|High|Medium|Low)$/),
      ).not.toBeInTheDocument();
    }
    // Fixture: 2 deploys / 7 days → High; 24 h median lead time → Medium.
    expect(screen.getByTestId("df-band")).toHaveTextContent("High");
    expect(screen.getByTestId("lt-band")).toHaveTextContent("Medium");
  });

  it("shows No data (not 0.0%) for a single repository with zero touched files", async () => {
    vi.mocked(analyticsApi.getUnifiedEngineeringMetrics).mockResolvedValue(
      unifiedMetricsResponseFromMetrics(repoMetricsWithRevisit(zeroTouchedRevisit())),
    );
    await renderPage({ repository: "indiacollab/India-collaboration-frontend" });
    await waitFor(() => {
      expect(screen.getByTestId("file-revisit-value")).toHaveTextContent("No data");
    });
    expect(screen.getByTestId("file-revisit-value")).not.toHaveTextContent("0.0%");
    expect(screen.getByTestId("file-revisit-no-files")).toBeInTheDocument();
    expect(screen.getByTestId("file-revisit-card").querySelector(".eo-donut-arc")).toBeNull();

    fireEvent.click(screen.getByTestId("file-revisit-view-details"));
    expect(screen.getByTestId("file-revisit-detail")).toBeInTheDocument();
    expect(
      within(screen.getByTestId("file-revisit-detail")).getByTestId("file-revisit-value"),
    ).toHaveTextContent("No data");
  });

  it("preserves a genuine 0.0% when files were touched but none revisited", async () => {
    vi.mocked(analyticsApi.getUnifiedEngineeringMetrics).mockResolvedValue(
      unifiedMetricsResponseFromMetrics(
        repoMetricsWithRevisit({
          ...zeroTouchedRevisit(),
          unique_files_touched: 4,
          unique_files_revisited: 0,
        }),
      ),
    );
    await renderPage({ repository: "indiacollab/India-collaboration-frontend" });
    await waitFor(() => {
      expect(screen.getByTestId("file-revisit-value")).toHaveTextContent("0.0%");
    });
    expect(screen.queryByTestId("file-revisit-no-files")).not.toBeInTheDocument();
    expect(screen.getByTestId("file-revisit-card")).toHaveTextContent("of 4 touched files");
  });

  it("shows No data consistently across the unified dashboard, table and repository detail", async () => {
    vi.mocked(analyticsApi.getUnifiedEngineeringMetrics).mockResolvedValue(
      multiRepoWithRevisit(zeroTouchedRevisit()),
    );
    await renderPage();
    await waitFor(() => {
      expect(screen.getByTestId("file-revisit-value")).toHaveTextContent("No data");
    });
    const rows = screen.getAllByTestId("repository-metrics-row");
    expect(rows.length).toBe(2);
    for (const row of rows) {
      const cells = row.querySelectorAll("td");
      expect(cells[cells.length - 1]).toHaveTextContent("No data");
    }
    fireEvent.click(screen.getAllByTestId("repository-metrics-link")[0]);
    expect(screen.getByTestId("repo-detail-revisit")).toHaveTextContent("No data");
    expect(screen.getByTestId("repo-detail-revisit")).not.toHaveTextContent("0.0%");
    expect(screen.getByTestId("repository-detail")).toHaveTextContent("Revisit: No data");
  });

  it("shows No data in organisation scope and keeps incomplete history Unavailable", async () => {
    vi.mocked(analyticsApi.getUnifiedEngineeringMetrics).mockResolvedValue(
      multiRepoWithRevisit(zeroTouchedRevisit(), { organisation: "indiacollab" }),
    );
    await renderPage();
    await waitFor(() => {
      expect(screen.getByTestId("file-revisit-value")).toHaveTextContent("No data");
    });
    cleanup();

    // Incomplete history with some touched files must stay Unavailable, not No data / 0%.
    vi.mocked(analyticsApi.getUnifiedEngineeringMetrics).mockResolvedValue(
      multiRepoWithRevisit(
        {
          ...zeroTouchedRevisit(),
          available: false,
          value: null,
          unique_files_touched: 3,
          sample_complete: false,
          reason: "Incomplete file history",
        },
        { organisation: "indiacollab" },
      ),
    );
    await renderPage();
    await waitFor(() => {
      expect(screen.getByTestId("file-revisit-value")).toHaveTextContent("Unavailable");
    });
    expect(screen.queryByTestId("file-revisit-no-files")).not.toBeInTheDocument();
    for (const row of screen.getAllByTestId("repository-metrics-row")) {
      const cells = row.querySelectorAll("td");
      expect(cells[cells.length - 1]).toHaveTextContent("—");
    }
  });
});

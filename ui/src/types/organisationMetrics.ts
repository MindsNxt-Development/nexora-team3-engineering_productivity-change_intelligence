/** Organisation-level Engineering Metrics contracts (Module 3 Phase 3/4). */

import type {
  DeploymentCompleteness,
  DeploymentRequestLimits,
  NormalizedDeploymentEvent,
} from "@/types/deployments";
import type {
  CodeChurnMetric,
  DeploymentFrequencyMetric,
  DeploymentRecoveryTimeMetric,
  EngineeringMetricsLimits,
  EngineeringMetricsResponse,
  FileRevisitRateMetric,
  LeadTimeForChangesMetric,
  ProductionDeploymentFailureRateMetric,
} from "@/types/engineeringMetrics";
import type { RepositorySummary } from "@/types/github";

export type RepoProcessingStatus = "success" | "partial" | "failed" | "unconfigured";
export type DeploymentRepoStatus = "success" | "failed" | "unconfigured" | "skipped";

export interface RepositoryExclusionCounts {
  archived: number;
  disabled: number;
  forks: number;
  other: number;
}

export interface OrganisationRepositoryDiscovery {
  organisation: string;
  repositories: RepositorySummary[];
  total_discovered: number;
  eligible_count: number;
  excluded: RepositoryExclusionCounts;
  discovery_complete: boolean;
  pages_fetched: number;
  truncated: boolean;
  truncation_notes: string[];
  warnings: string[];
}

export interface OrganisationRepositoryMetricResult {
  full_name: string;
  owner_login: string;
  name: string;
  configured: boolean;
  status: RepoProcessingStatus;
  metrics: EngineeringMetricsResponse | null;
  error_code: string | null;
  error_message: string | null;
}

export interface OrganisationMetricsScope {
  organisation: string;
  total_discovered: number;
  eligible_count: number;
  deployment_configured_count: number;
  repos_considered: number;
  repos_succeeded: number;
  repos_partial: number;
  repos_failed: number;
  repos_unconfigured: number;
  repo_list_complete: boolean;
  discovery: OrganisationRepositoryDiscovery | null;
}

export interface OrganisationEngineeringMetricsResponse {
  organisation: string;
  range_from: string;
  range_to: string;
  as_of: string;
  data_freshness: string;
  event_source: "github_actions";
  scope: OrganisationMetricsScope;
  deployment_frequency: DeploymentFrequencyMetric;
  lead_time_for_changes: LeadTimeForChangesMetric;
  production_deployment_failure_rate: ProductionDeploymentFailureRateMetric;
  deployment_recovery_time: DeploymentRecoveryTimeMetric;
  code_churn: CodeChurnMetric;
  file_revisit_rate: FileRevisitRateMetric;
  repositories: OrganisationRepositoryMetricResult[];
  eligible_repositories: RepositorySummary[];
  limits: EngineeringMetricsLimits;
  warnings: string[];
  rate_limited: boolean;
  total_duration_ms: number | null;
}

export interface OrganisationDeploymentRepoResult {
  full_name: string;
  configured: boolean;
  status: DeploymentRepoStatus;
  event_count: number;
  error_code: string | null;
  error_message: string | null;
}

export interface OrganisationDeploymentHistoryResponse {
  organisation: string;
  range_from: string;
  range_to: string;
  as_of: string;
  data_freshness: string;
  event_source: "github_actions";
  items: NormalizedDeploymentEvent[];
  page: number;
  per_page: number;
  has_next: boolean;
  total_matched: number;
  limits: DeploymentRequestLimits;
  completeness: DeploymentCompleteness;
  repositories: OrganisationDeploymentRepoResult[];
  scope: OrganisationMetricsScope;
  warnings: string[];
  rate_limited: boolean;
  discovery_complete: boolean;
}

/** Unified Engineering Metrics contracts (Module 3 Phase 4 — multi-PAT). */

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
import type { CatalogueRepository } from "@/types/github";
import type { RepoProcessingStatus } from "@/types/organisationMetrics";

export interface UnifiedEngineeringMetricsScope {
  organisation: string | null;
  repository: string | null;
  selected_repository_count: number;
  successful_repository_count: number;
  partial_repository_count: number;
  failed_repository_count: number;
  unconfigured_repository_count: number;
  deployment_configured_count: number;
  catalogue_repository_count: number;
  catalogue_discovery_complete: boolean;
  catalogue_truncated: boolean;
}

export interface UnifiedRepositoryMetricResult {
  full_name: string;
  owner_login: string;
  name: string;
  configured: boolean;
  status: RepoProcessingStatus;
  connection_id: string | null;
  metrics: EngineeringMetricsResponse | null;
  error_code: string | null;
  error_message: string | null;
  warnings: string[];
  dora_unavailable_reason: string | null;
}

export interface UnifiedEngineeringMetricsResponse {
  scope: UnifiedEngineeringMetricsScope;
  range_from: string;
  range_to: string;
  as_of: string;
  data_freshness: string;
  event_source: "github_actions";
  deployment_frequency: DeploymentFrequencyMetric;
  lead_time_for_changes: LeadTimeForChangesMetric;
  production_deployment_failure_rate: ProductionDeploymentFailureRateMetric;
  deployment_recovery_time: DeploymentRecoveryTimeMetric;
  code_churn: CodeChurnMetric;
  file_revisit_rate: FileRevisitRateMetric;
  repositories: UnifiedRepositoryMetricResult[];
  eligible_repositories: CatalogueRepository[];
  limits: EngineeringMetricsLimits;
  partial: boolean;
  sample_complete: boolean;
  warnings: string[];
  rate_limited: boolean;
  total_duration_ms: number | null;
}

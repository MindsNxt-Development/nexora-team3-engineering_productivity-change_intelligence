/** Module 3 Phase 3b/3c — Engineering metrics contracts. */

import type {
  DeploymentCompleteness,
  DeploymentRequestLimits,
  NormalizedDeploymentEvent,
} from "@/types/deployments";

export interface ComponentDeploymentCounts {
  frontend: number;
  backend: number;
  total: number;
}

export interface DeploymentFrequencyMetric {
  available: boolean;
  value: number | null;
  unit: string | null;
  basis: string | null;
  period_from: string | null;
  period_to: string | null;
  period_days: number | null;
  frequency_per_day: number | null;
  by_component: ComponentDeploymentCounts;
  deployment_ids: string[];
  warnings: string[];
  sample_complete: boolean;
  reason: string | null;
  note: string | null;
}

export interface LeadTimeCommitSample {
  sha: string;
  short_sha: string;
  committed_at: string | null;
  message: string | null;
  is_merge_commit: boolean;
  lead_time_hours: number | null;
  excluded: boolean;
  exclusion_reason: string | null;
  associated_pr_numbers: number[];
  deployment_id: string | null;
}

export interface LeadTimeDeploymentSample {
  deployment_id: string;
  component: "frontend" | "backend";
  head_sha: string | null;
  previous_sha: string | null;
  deployed_at: string | null;
  baseline_available: boolean;
  comparison_complete: boolean;
  commits_returned: number;
  commits_total_reported: number | null;
  eligible_commit_count: number;
  excluded_commit_count: number;
  warnings: string[];
}

export interface LeadTimeForChangesMetric {
  available: boolean;
  value: number | null;
  median: number | null;
  mean: number | null;
  unit: string | null;
  basis: string | null;
  sample_count: number;
  warnings: string[];
  sample_complete: boolean;
  reason: string | null;
  deployments_evaluated: number;
  deployments_with_baseline: number;
  deployments_without_baseline: number;
  supporting_commits: LeadTimeCommitSample[];
  supporting_deployments: LeadTimeDeploymentSample[];
}

export type TimestampSource =
  | "completed_at"
  | "updated_at"
  | "run_started_at"
  | "created_at"
  | "missing";

export interface ComponentFailureRateStats {
  available: boolean;
  value: number | null;
  failed_deployments: number;
  successful_deployments: number;
  completed_deployments: number;
  sample_complete: boolean;
  reason: string | null;
}

export interface ProductionDeploymentFailureRateMetric {
  available: boolean;
  value: number | null;
  unit: string | null;
  basis: string | null;
  metric_kind: "operational_proxy";
  label: string;
  dora_disclaimer: string;
  failed_deployments: number;
  successful_deployments: number;
  completed_deployments: number;
  by_component: Record<string, ComponentFailureRateStats>;
  failed_deployment_ids: string[];
  successful_deployment_ids: string[];
  warnings: string[];
  sample_complete: boolean;
  reason: string | null;
}

export interface RecoveryMatchSample {
  failure_deployment_id: string;
  recovery_deployment_id: string | null;
  component: "frontend" | "backend";
  failed_at: string | null;
  recovered_at: string | null;
  failure_timestamp_source: TimestampSource;
  recovery_timestamp_source: TimestampSource | null;
  recovery_hours: number | null;
  matched: boolean;
  shared_recovery_success: boolean;
  unmatched_reason: string | null;
  warnings: string[];
}

export interface DeploymentRecoveryTimeMetric {
  available: boolean;
  value: number | null;
  median: number | null;
  mean: number | null;
  unit: string | null;
  basis: string | null;
  metric_kind: "operational_proxy";
  label: string;
  dora_disclaimer: string;
  matching_methodology: string;
  sample_count: number;
  matched_failures: number;
  unmatched_failures: number;
  by_component: Record<string, { matched: number; unmatched: number; failures: number }>;
  matches: RecoveryMatchSample[];
  warnings: string[];
  sample_complete: boolean;
  reason: string | null;
}

export interface CodeChurnPrSample {
  number: number;
  title: string | null;
  html_url: string | null;
  user_login: string | null;
  merged_at: string | null;
  additions: number | null;
  deletions: number | null;
  changed_files: number | null;
  churn: number | null;
  size_available: boolean;
  warnings: string[];
}

export interface CodeChurnMetric {
  available: boolean;
  value: number | null;
  total_churn: number | null;
  total_additions: number | null;
  total_deletions: number | null;
  average_churn_per_pr: number | null;
  median_churn_per_pr: number | null;
  eligible_pr_count: number;
  measured_pr_count: number;
  missing_size_pr_count: number;
  unit: string | null;
  basis: string | null;
  warnings: string[];
  sample_complete: boolean;
  reason: string | null;
  pull_requests: CodeChurnPrSample[];
}

export interface FileRevisitSample {
  path: string;
  canonical_path: string;
  revisited: boolean;
  touch_count: number;
  pr_numbers: number[];
  first_merged_at: string | null;
  revisit_merged_at: string | null;
  days_between: number | null;
  rename_aliases: string[];
}

export interface FileRevisitRateMetric {
  available: boolean;
  value: number | null;
  unit: string | null;
  basis: string | null;
  unique_files_touched: number;
  unique_files_revisited: number;
  revisit_window_days: number;
  eligible_pr_count: number;
  lookback_pr_count: number;
  disclaimer: string;
  warnings: string[];
  sample_complete: boolean;
  reason: string | null;
  files: FileRevisitSample[];
}

export interface EngineeringMetricsLimits {
  baseline_lookback_days: number;
  max_compares_per_request: number;
  max_supporting_commits: number;
  max_commit_pr_lookups: number;
  recovery_lookahead_days?: number;
  revisit_window_days?: number;
  churn_max_prs?: number;
  revisit_max_file_prs?: number;
  github_requests_used: number;
  compares_used: number;
  churn_requests_used?: number;
  truncated: boolean;
  truncation_notes: string[];
}

export interface EngineeringMetricsResponse {
  owner: string;
  repo: string;
  repository_full_name: string;
  configured: boolean;
  configuration_message: string | null;
  range_from: string;
  range_to: string;
  as_of: string;
  data_freshness: string;
  event_source: "github_actions";
  deployment_frequency: DeploymentFrequencyMetric;
  lead_time_for_changes: LeadTimeForChangesMetric;
  production_deployment_failure_rate: ProductionDeploymentFailureRateMetric;
  deployment_recovery_time: DeploymentRecoveryTimeMetric;
  change_failure_rate?: ProductionDeploymentFailureRateMetric | null;
  failed_deployment_recovery_time?: DeploymentRecoveryTimeMetric | null;
  code_churn: CodeChurnMetric;
  file_revisit_rate: FileRevisitRateMetric;
  production_deployments: NormalizedDeploymentEvent[];
  deployment_limits: DeploymentRequestLimits | null;
  deployment_completeness: DeploymentCompleteness | null;
  limits: EngineeringMetricsLimits;
  warnings: string[];
}

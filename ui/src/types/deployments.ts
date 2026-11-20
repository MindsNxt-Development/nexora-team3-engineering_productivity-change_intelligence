/** Module 3 Phase 3a — GitHub Actions deployment history contracts. */

export type DeploymentEnvironment = "development" | "production";
export type DeploymentComponent = "frontend" | "backend";
export type NormalizedDeploymentStatus =
  | "success"
  | "failure"
  | "cancelled"
  | "timed_out"
  | "neutral"
  | "in_progress"
  | "queued"
  | "unknown";

export interface NormalizedDeploymentEvent {
  deployment_id: string;
  repository_full_name: string;
  repository_owner: string;
  repository_name: string;
  workflow_id: number | null;
  workflow_name: string;
  workflow_path: string;
  run_id: number;
  run_number: number | null;
  run_attempt: number | null;
  head_sha: string | null;
  head_branch: string | null;
  environment: DeploymentEnvironment;
  component: DeploymentComponent;
  status: NormalizedDeploymentStatus;
  conclusion: string | null;
  created_at: string | null;
  run_started_at: string | null;
  updated_at: string | null;
  completed_at: string | null;
  html_url: string | null;
  event_source: "github_actions";
}

export interface DeploymentRequestLimits {
  max_pages_per_workflow: number;
  max_runs_per_workflow: number;
  github_per_page: number;
  github_requests_used: number;
  truncated: boolean;
  truncation_notes: string[];
}

export interface DeploymentCompleteness {
  sample_complete: boolean;
  production_sample_complete?: boolean;
  development_sample_complete?: boolean;
  workflows_attempted: number;
  workflows_succeeded: number;
  workflows_failed: number;
  workflows_not_found: number;
  production_workflows_attempted?: number;
  production_workflows_succeeded?: number;
  production_workflows_failed?: number;
  production_workflows_not_found?: number;
  development_workflows_attempted?: number;
  development_workflows_succeeded?: number;
  development_workflows_failed?: number;
  development_workflows_not_found?: number;
  notes: string[];
}

export interface EngineeringMetricStatus {
  available: boolean;
  value: number | null;
  unit: string | null;
  basis: string | null;
  reason: string | null;
  warnings: string[];
  sample_complete: boolean;
}

export interface EngineeringMetricsAvailability {
  deployment_frequency: EngineeringMetricStatus;
  lead_time_for_changes: EngineeringMetricStatus;
  change_failure_rate: EngineeringMetricStatus;
  failed_deployment_recovery_time: EngineeringMetricStatus;
}

export interface DeploymentHistoryResponse {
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
  items: NormalizedDeploymentEvent[];
  page: number;
  per_page: number;
  has_next: boolean;
  total_matched: number;
  limits: DeploymentRequestLimits;
  completeness: DeploymentCompleteness;
  metrics: EngineeringMetricsAvailability;
  warnings: string[];
}

export interface DeploymentHistoryQuery {
  from?: string;
  to?: string;
  environment?: DeploymentEnvironment | "";
  component?: DeploymentComponent | "";
  status?: NormalizedDeploymentStatus | "";
  page?: number;
  per_page?: number;
}

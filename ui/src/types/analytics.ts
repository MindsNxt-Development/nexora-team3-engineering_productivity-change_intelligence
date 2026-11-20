/** Module 2 Phase 1 — PR workflow analytics contracts. */

export interface MetricMeta {
  sample_size: number;
  excluded_count: number;
  excluded_missing_data: number;
  excluded_drafts: number | null;
  excluded_self_reviews: number | null;
  excluded_pending_reviews: number | null;
  size_unknown: number | null;
  basis: string | null;
  unit: string | null;
  as_of: string;
  available: boolean;
  unavailable_reason: string | null;
  sample_complete: boolean;
}

export interface DurationMetric {
  median_hours: number | null;
  mean_hours: number | null;
  primary_count?: number;
  fallback_count?: number;
  meta: MetricMeta;
}

export interface CountMetric {
  count: number | null;
  meta: MetricMeta;
}

export interface SizeMetric {
  average_additions: number | null;
  average_deletions: number | null;
  average_changed_files: number | null;
  average_lines_touched: number | null;
  meta: MetricMeta;
}

export interface AgeBucket {
  label: string;
  min_hours: number | null;
  max_hours: number | null;
  count: number;
  draft_count: number;
  ready_count: number;
}

export interface OpenPrAgeMetric {
  open_count: number;
  draft_count: number;
  ready_count: number;
  median_age_hours: number | null;
  buckets: AgeBucket[];
  meta: MetricMeta;
}

export interface ReviewActivityMetric {
  submitted_review_count: number | null;
  approved_review_count: number | null;
  changes_requested_count: number | null;
  unique_reviewer_count: number | null;
  meta: MetricMeta;
}

export interface SupportingPullRequest {
  number: number;
  title: string;
  state: string;
  draft: boolean;
  user_login: string | null;
  html_url: string | null;
  created_at: string | null;
  merged_at: string | null;
  closed_at: string | null;
  additions: number | null;
  deletions: number | null;
  changed_files: number | null;
  lines_touched: number | null;
  open_age_hours: number | null;
  cycle_time_hours: number | null;
  cycle_time_basis?: string | null;
  cycle_time_fallback?: boolean | null;
  time_to_first_review_hours: number | null;
  time_to_first_review_basis?: string | null;
  time_to_first_review_fallback?: boolean | null;
  ready_for_review_at?: string | null;
  submitted_review_count: number | null;
  first_review_at: string | null;
  reopen_count?: number | null;
  reopened_at_least_once?: boolean | null;
  reopening_data_available?: boolean;
  review_request_wait_median_hours?: number | null;
  matched_review_request_count?: number | null;
  unmatched_review_count?: number | null;
  review_request_data_available?: boolean;
  included_in: string[];
  owner?: string | null;
  repo?: string | null;
  full_name?: string | null;
}

export interface AnalyticsRequestLimits {
  max_open_prs: number;
  max_closed_prs: number;
  max_closed_pages: number;
  max_detail_fetches: number;
  max_review_fetches: number;
  max_timeline_prs?: number | null;
  max_timeline_pages?: number | null;
  github_requests_used: number;
  truncated: boolean;
  truncation_notes: string[];
}

export interface TimelineEnrichmentStatus {
  enabled: boolean;
  prs_attempted: number;
  prs_succeeded: number;
  prs_failed: number;
  prs_with_events: number;
  prs_without_relevant_events: number;
  pages_fetched: number;
  pages_capped: number;
  timeline_requests_used: number;
  complete: boolean;
  notes: string[];
}

export interface ReopenSummary {
  prs_reopened: number;
  total_reopen_events: number;
  sample_size: number;
  sample_complete: boolean;
  excluded_unavailable: number;
  available: boolean;
  unavailable_reason: string | null;
  notes: string[];
}

export interface ReviewRequestWaitMetric {
  median_hours: number | null;
  mean_hours: number | null;
  primary_count: number;
  fallback_count: number;
  matched_request_count: number;
  unmatched_review_count: number;
  ambiguous_match_count: number;
  cancelled_request_excluded_count: number;
  meta: MetricMeta;
}

export interface PrWorkflowAnalyticsResponse {
  owner: string;
  repo: string;
  range_from: string;
  range_to: string;
  as_of: string;
  data_freshness: string;
  open_pr_age: OpenPrAgeMetric;
  pr_size: SizeMetric;
  throughput: CountMetric;
  cycle_time: DurationMetric;
  time_to_first_review: DurationMetric;
  review_activity: ReviewActivityMetric;
  review_request_wait?: ReviewRequestWaitMetric | null;
  reopen_summary?: ReopenSummary | null;
  pull_requests: SupportingPullRequest[];
  limits: AnalyticsRequestLimits;
  timeline_enrichment?: TimelineEnrichmentStatus | null;
  warnings: string[];
}

export interface UnifiedAnalyticsScope {
  organisation: string | null;
  repository: string | null;
  selected_repository_count: number;
  successful_repository_count: number;
  failed_repository_count: number;
  catalogue_repository_count: number;
  catalogue_discovery_complete: boolean;
  catalogue_truncated: boolean;
}

export interface UnifiedRepositoryAnalyticsResult {
  full_name: string;
  owner_login: string;
  name: string;
  status: string;
  connection_id: string | null;
  sample_complete: boolean;
  truncated: boolean;
  error_code: string | null;
  error_message: string | null;
  warnings: string[];
}

export interface UnifiedPrWorkflowAnalyticsResponse {
  scope: UnifiedAnalyticsScope;
  range_from: string;
  range_to: string;
  as_of: string;
  data_freshness: string;
  open_pr_age: OpenPrAgeMetric;
  pr_size: SizeMetric;
  throughput: CountMetric;
  cycle_time: DurationMetric;
  time_to_first_review: DurationMetric;
  review_activity: ReviewActivityMetric;
  review_request_wait?: ReviewRequestWaitMetric | null;
  reopen_summary?: ReopenSummary | null;
  pull_requests: SupportingPullRequest[];
  repository_results: UnifiedRepositoryAnalyticsResult[];
  limits: AnalyticsRequestLimits;
  timeline_enrichment?: TimelineEnrichmentStatus | null;
  partial: boolean;
  sample_complete: boolean;
  warnings: string[];
}

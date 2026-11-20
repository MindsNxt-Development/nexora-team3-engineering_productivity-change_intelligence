"""Schemas for Module 2 Phase 1 — live PR workflow analytics."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


class MetricMeta(BaseModel):
    sample_size: int = 0
    excluded_count: int = 0
    excluded_missing_data: int = 0
    excluded_drafts: int | None = None
    excluded_self_reviews: int | None = None
    excluded_pending_reviews: int | None = None
    size_unknown: int | None = None
    basis: str | None = None
    unit: str | None = None
    as_of: datetime
    available: bool = True
    unavailable_reason: str | None = None
    # False when GitHub lookback/pagination caps may have omitted eligible PRs.
    sample_complete: bool = True


class DurationMetric(BaseModel):
    median_hours: float | None = None
    mean_hours: float | None = None
    # Phase 2b — ready-for-review primary vs created_at fallback distribution.
    primary_count: int = 0
    fallback_count: int = 0
    meta: MetricMeta


class CountMetric(BaseModel):
    count: int | None = None
    meta: MetricMeta


class SizeMetric(BaseModel):
    average_additions: float | None = None
    average_deletions: float | None = None
    average_changed_files: float | None = None
    average_lines_touched: float | None = None
    meta: MetricMeta


class AgeBucket(BaseModel):
    label: str
    min_hours: float | None = None
    max_hours: float | None = None
    count: int
    draft_count: int = 0
    ready_count: int = 0


class OpenPrAgeMetric(BaseModel):
    open_count: int
    draft_count: int
    ready_count: int
    median_age_hours: float | None = None
    buckets: list[AgeBucket] = Field(default_factory=list)
    meta: MetricMeta


class ReviewActivityMetric(BaseModel):
    submitted_review_count: int | None = None
    approved_review_count: int | None = None
    changes_requested_count: int | None = None
    unique_reviewer_count: int | None = None
    meta: MetricMeta


class SupportingPullRequest(BaseModel):
    number: int
    title: str
    state: str
    draft: bool = False
    user_login: str | None = None
    html_url: str | None = None
    created_at: datetime | None = None
    merged_at: datetime | None = None
    closed_at: datetime | None = None
    additions: int | None = None
    deletions: int | None = None
    changed_files: int | None = None
    lines_touched: int | None = None
    open_age_hours: float | None = None
    cycle_time_hours: float | None = None
    cycle_time_basis: str | None = None
    cycle_time_fallback: bool | None = None
    time_to_first_review_hours: float | None = None
    time_to_first_review_basis: str | None = None
    time_to_first_review_fallback: bool | None = None
    ready_for_review_at: datetime | None = None
    submitted_review_count: int | None = None
    first_review_at: datetime | None = None
    # Phase 2c — reopening from timeline `reopened` events only.
    reopen_count: int | None = None
    reopened_at_least_once: bool | None = None
    reopening_data_available: bool = False
    # Phase 2d — matched individual review-request waiting time.
    review_request_wait_median_hours: float | None = None
    matched_review_request_count: int | None = None
    unmatched_review_count: int | None = None
    review_request_data_available: bool = False
    included_in: list[str] = Field(default_factory=list)
    # Phase 3 unified analytics — repository identity for multi-repo responses.
    owner: str | None = None
    repo: str | None = None
    full_name: str | None = None


class UnifiedAnalyticsScope(BaseModel):
    organisation: str | None = None
    repository: str | None = None
    selected_repository_count: int = 0
    successful_repository_count: int = 0
    failed_repository_count: int = 0
    catalogue_repository_count: int = 0
    catalogue_discovery_complete: bool = False
    catalogue_truncated: bool = False


class UnifiedRepositoryAnalyticsResult(BaseModel):
    full_name: str
    owner_login: str
    name: str
    status: str
    connection_id: str | None = None
    sample_complete: bool = True
    truncated: bool = False
    error_code: str | None = None
    error_message: str | None = None
    warnings: list[str] = Field(default_factory=list)


class UnifiedPrWorkflowAnalyticsResponse(BaseModel):
    """Combined PR workflow analytics across catalogue repositories."""

    scope: UnifiedAnalyticsScope
    range_from: datetime
    range_to: datetime
    as_of: datetime
    data_freshness: str = "live_github"
    open_pr_age: OpenPrAgeMetric
    pr_size: SizeMetric
    throughput: CountMetric
    cycle_time: DurationMetric
    time_to_first_review: DurationMetric
    review_activity: ReviewActivityMetric
    review_request_wait: ReviewRequestWaitMetric | None = None
    reopen_summary: ReopenSummary | None = None
    pull_requests: list[SupportingPullRequest] = Field(default_factory=list)
    repository_results: list[UnifiedRepositoryAnalyticsResult] = Field(
        default_factory=list
    )
    limits: AnalyticsRequestLimits
    timeline_enrichment: TimelineEnrichmentStatus | None = None
    partial: bool = False
    sample_complete: bool = True
    warnings: list[str] = Field(default_factory=list)


class AnalyticsRequestLimits(BaseModel):
    max_open_prs: int
    max_closed_prs: int
    max_closed_pages: int
    max_detail_fetches: int
    max_review_fetches: int
    max_timeline_prs: int | None = None
    max_timeline_pages: int | None = None
    github_requests_used: int
    truncated: bool = False
    truncation_notes: list[str] = Field(default_factory=list)


class TimelineEnrichmentStatus(BaseModel):
    """Phase 2a diagnostics for bounded GitHub timeline enrichment."""

    enabled: bool = True
    prs_attempted: int = 0
    prs_succeeded: int = 0
    prs_failed: int = 0
    prs_with_events: int = 0
    prs_without_relevant_events: int = 0
    pages_fetched: int = 0
    pages_capped: int = 0
    timeline_requests_used: int = 0
    complete: bool = True
    notes: list[str] = Field(default_factory=list)


class ReopenSummary(BaseModel):
    """Phase 2c — aggregate PR reopening from confirmed timeline events."""

    prs_reopened: int = 0
    total_reopen_events: int = 0
    sample_size: int = 0
    sample_complete: bool = True
    excluded_unavailable: int = 0
    available: bool = True
    unavailable_reason: str | None = None
    notes: list[str] = Field(default_factory=list)


class ReviewRequestWaitMetric(BaseModel):
    """Phase 2d — waiting time from review_requested to matching submitted review."""

    median_hours: float | None = None
    mean_hours: float | None = None
    primary_count: int = 0
    fallback_count: int = 0
    matched_request_count: int = 0
    unmatched_review_count: int = 0
    ambiguous_match_count: int = 0
    cancelled_request_excluded_count: int = 0
    meta: MetricMeta


class PrWorkflowAnalyticsResponse(BaseModel):
    owner: str
    repo: str
    range_from: datetime
    range_to: datetime
    as_of: datetime
    data_freshness: str = "live_github"
    open_pr_age: OpenPrAgeMetric
    pr_size: SizeMetric
    throughput: CountMetric
    cycle_time: DurationMetric
    time_to_first_review: DurationMetric
    review_activity: ReviewActivityMetric
    review_request_wait: ReviewRequestWaitMetric | None = None
    reopen_summary: ReopenSummary | None = None
    pull_requests: list[SupportingPullRequest] = Field(default_factory=list)
    limits: AnalyticsRequestLimits
    timeline_enrichment: TimelineEnrichmentStatus | None = None
    warnings: list[str] = Field(default_factory=list)

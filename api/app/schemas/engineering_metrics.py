"""Schemas for Module 3 Phase 3b — Production DF and Lead Time for Changes."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.deployments import (
    DeploymentCompleteness,
    DeploymentRequestLimits,
    NormalizedDeploymentEvent,
)


class ComponentDeploymentCounts(BaseModel):
    frontend: int = 0
    backend: int = 0
    total: int = 0


class DeploymentFrequencyMetric(BaseModel):
    available: bool = False
    value: float | None = None
    unit: str | None = "deployments"
    basis: str | None = "github_actions_production_success_runs"
    period_from: datetime | None = None
    period_to: datetime | None = None
    period_days: float | None = None
    frequency_per_day: float | None = None
    by_component: ComponentDeploymentCounts = Field(
        default_factory=ComponentDeploymentCounts
    )
    deployment_ids: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    sample_complete: bool = False
    reason: str | None = None
    note: str | None = (
        "Combined totals count frontend and backend component deployments "
        "separately; they are not deduplicated into a single product release."
    )


class LeadTimeCommitSample(BaseModel):
    sha: str
    short_sha: str
    committed_at: datetime | None = None
    message: str | None = None
    is_merge_commit: bool = False
    lead_time_hours: float | None = None
    excluded: bool = False
    exclusion_reason: str | None = None
    associated_pr_numbers: list[int] = Field(default_factory=list)
    deployment_id: str | None = None


class LeadTimeDeploymentSample(BaseModel):
    deployment_id: str
    component: Literal["frontend", "backend"]
    head_sha: str | None = None
    previous_sha: str | None = None
    deployed_at: datetime | None = None
    baseline_available: bool = False
    comparison_complete: bool = False
    commits_returned: int = 0
    commits_total_reported: int | None = None
    eligible_commit_count: int = 0
    excluded_commit_count: int = 0
    warnings: list[str] = Field(default_factory=list)


class LeadTimeForChangesMetric(BaseModel):
    available: bool = False
    value: float | None = None
    median: float | None = None
    mean: float | None = None
    unit: str | None = "hours"
    basis: str | None = "commit_authored_at_to_production_deploy"
    sample_count: int = 0
    warnings: list[str] = Field(default_factory=list)
    sample_complete: bool = False
    reason: str | None = None
    deployments_evaluated: int = 0
    deployments_with_baseline: int = 0
    deployments_without_baseline: int = 0
    supporting_commits: list[LeadTimeCommitSample] = Field(default_factory=list)
    supporting_deployments: list[LeadTimeDeploymentSample] = Field(default_factory=list)
    # Full qualifying population for organisation aggregation. Excluded from API
    # responses so metrics_max_supporting_commits remains the response-size limit.
    qualifying_lead_hours: list[float] = Field(default_factory=list, exclude=True)


TimestampSource = Literal[
    "completed_at",
    "updated_at",
    "run_started_at",
    "created_at",
    "missing",
]


class ComponentFailureRateStats(BaseModel):
    available: bool = False
    value: float | None = None
    failed_deployments: int = 0
    successful_deployments: int = 0
    completed_deployments: int = 0
    sample_complete: bool = False
    reason: str | None = None


class ProductionDeploymentFailureRateMetric(BaseModel):
    """Operational production deployment failure proxy — not incident-based DORA CFR."""

    available: bool = False
    value: float | None = None
    unit: str | None = "percentage"
    basis: str | None = "failed_prod_runs_over_success_or_failure_runs"
    metric_kind: Literal["operational_proxy"] = "operational_proxy"
    label: str = "Production Deployment Failure Rate (Operational Proxy)"
    dora_disclaimer: str = (
        "Operational proxy based on GitHub Actions production workflow conclusions. "
        "This is NOT authoritative incident-based DORA Change Failure Rate."
    )
    failed_deployments: int = 0
    successful_deployments: int = 0
    completed_deployments: int = 0
    by_component: dict[str, ComponentFailureRateStats] = Field(default_factory=dict)
    failed_deployment_ids: list[str] = Field(default_factory=list)
    successful_deployment_ids: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    sample_complete: bool = False
    reason: str | None = None


class RecoveryMatchSample(BaseModel):
    failure_deployment_id: str
    recovery_deployment_id: str | None = None
    component: Literal["frontend", "backend"]
    failed_at: datetime | None = None
    recovered_at: datetime | None = None
    failure_timestamp_source: TimestampSource = "missing"
    recovery_timestamp_source: TimestampSource | None = None
    recovery_hours: float | None = None
    matched: bool = False
    shared_recovery_success: bool = False
    unmatched_reason: str | None = None
    warnings: list[str] = Field(default_factory=list)


class DeploymentRecoveryTimeMetric(BaseModel):
    """Operational deployment recovery proxy — not incident MTTR."""

    available: bool = False
    value: float | None = None
    median: float | None = None
    mean: float | None = None
    unit: str | None = "hours"
    basis: str | None = "next_successful_prod_deploy_after_failed_prod_deploy"
    metric_kind: Literal["operational_proxy"] = "operational_proxy"
    label: str = "Deployment Recovery Time (Operational Proxy)"
    dora_disclaimer: str = (
        "Operational proxy pairing a failed production Actions deploy to the next "
        "successful production deploy of the same component. This does NOT prove "
        "incident recovery and is NOT authoritative DORA MTTR."
    )
    matching_methodology: str = (
        "next_success_forward_match: each failed production run in the reporting "
        "window is paired with the earliest later successful production run of the "
        "same component. Multiple failures may share one success; that shared "
        "pairing is flagged and is not independent incident proof."
    )
    sample_count: int = 0
    matched_failures: int = 0
    unmatched_failures: int = 0
    by_component: dict[str, dict[str, int]] = Field(default_factory=dict)
    matches: list[RecoveryMatchSample] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    sample_complete: bool = False
    reason: str | None = None


class CodeChurnPrSample(BaseModel):
    number: int
    title: str | None = None
    html_url: str | None = None
    user_login: str | None = None
    merged_at: datetime | None = None
    additions: int | None = None
    deletions: int | None = None
    changed_files: int | None = None
    churn: int | None = None
    size_available: bool = False
    warnings: list[str] = Field(default_factory=list)


class CodeChurnMetric(BaseModel):
    available: bool = False
    value: float | None = None
    total_churn: float | None = None
    total_additions: float | None = None
    total_deletions: float | None = None
    average_churn_per_pr: float | None = None
    median_churn_per_pr: float | None = None
    eligible_pr_count: int = 0
    measured_pr_count: int = 0
    missing_size_pr_count: int = 0
    unit: str | None = "lines"
    basis: str | None = "merged_pr_additions_plus_deletions"
    warnings: list[str] = Field(default_factory=list)
    sample_complete: bool = False
    reason: str | None = None
    pull_requests: list[CodeChurnPrSample] = Field(default_factory=list)


class FileRevisitSample(BaseModel):
    path: str
    canonical_path: str
    revisited: bool = False
    touch_count: int = 0
    pr_numbers: list[int] = Field(default_factory=list)
    first_merged_at: datetime | None = None
    revisit_merged_at: datetime | None = None
    days_between: float | None = None
    rename_aliases: list[str] = Field(default_factory=list)


class FileRevisitRateMetric(BaseModel):
    available: bool = False
    value: float | None = None
    unit: str | None = "percentage"
    basis: str | None = "unique_files_revisited_within_window_over_unique_files_touched"
    unique_files_touched: int = 0
    unique_files_revisited: int = 0
    revisit_window_days: int = 30
    eligible_pr_count: int = 0
    lookback_pr_count: int = 0
    disclaimer: str = (
        "File revisits indicate repeated path modification across merged PRs. "
        "They are NOT automatically bug fixes, failed changes, or confirmed rework."
    )
    warnings: list[str] = Field(default_factory=list)
    sample_complete: bool = False
    reason: str | None = None
    files: list[FileRevisitSample] = Field(default_factory=list)


class EngineeringMetricsLimits(BaseModel):
    baseline_lookback_days: int
    max_compares_per_request: int
    max_supporting_commits: int
    max_commit_pr_lookups: int
    recovery_lookahead_days: int = 90
    revisit_window_days: int = 30
    churn_max_prs: int = 50
    revisit_max_file_prs: int = 40
    github_requests_used: int
    compares_used: int = 0
    churn_requests_used: int = 0
    truncated: bool = False
    truncation_notes: list[str] = Field(default_factory=list)
    # Aggregate request-scoped diagnostics (no secrets / payloads).
    total_duration_ms: float | None = None
    deployment_collection_ms: float | None = None
    churn_discovery_ms: float | None = None
    pr_detail_ms: float | None = None
    pr_files_ms: float | None = None
    compare_ms: float | None = None
    commit_pr_lookup_ms: float | None = None
    deployment_requests: int = 0
    closed_pr_list_requests: int = 0
    pr_detail_requests: int = 0
    pr_file_requests: int = 0
    compare_requests: int = 0
    commit_pr_lookup_requests: int = 0
    transient_retries: int = 0
    max_observed_file_concurrency: int = 0
    max_observed_detail_concurrency: int = 0


class EngineeringMetricsResponse(BaseModel):
    owner: str
    repo: str
    repository_full_name: str
    configured: bool
    configuration_message: str | None = None
    range_from: datetime
    range_to: datetime
    as_of: datetime
    data_freshness: str = "live_github_actions"
    event_source: Literal["github_actions"] = "github_actions"
    deployment_frequency: DeploymentFrequencyMetric
    lead_time_for_changes: LeadTimeForChangesMetric
    production_deployment_failure_rate: ProductionDeploymentFailureRateMetric
    deployment_recovery_time: DeploymentRecoveryTimeMetric
    # Backward-compatible aliases (same objects) for Phase 3b clients.
    change_failure_rate: ProductionDeploymentFailureRateMetric | None = None
    failed_deployment_recovery_time: DeploymentRecoveryTimeMetric | None = None
    code_churn: CodeChurnMetric
    file_revisit_rate: FileRevisitRateMetric
    production_deployments: list[NormalizedDeploymentEvent] = Field(default_factory=list)
    deployment_limits: DeploymentRequestLimits | None = None
    deployment_completeness: DeploymentCompleteness | None = None
    limits: EngineeringMetricsLimits
    warnings: list[str] = Field(default_factory=list)

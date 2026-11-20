"""Schemas for Module 3 Phase 3a — GitHub Actions deployment events."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

DeploymentEnvironment = Literal["development", "production"]
DeploymentComponent = Literal["frontend", "backend"]
NormalizedDeploymentStatus = Literal[
    "success",
    "failure",
    "cancelled",
    "timed_out",
    "neutral",
    "in_progress",
    "queued",
    "unknown",
]


class NormalizedDeploymentEvent(BaseModel):
    """One deployment event derived from a configured GitHub Actions workflow run."""

    deployment_id: str
    repository_full_name: str
    repository_owner: str
    repository_name: str
    workflow_id: int | None = None
    workflow_name: str
    workflow_path: str
    run_id: int
    run_number: int | None = None
    run_attempt: int | None = None
    head_sha: str | None = None
    head_branch: str | None = None
    environment: DeploymentEnvironment
    component: DeploymentComponent
    status: NormalizedDeploymentStatus
    conclusion: str | None = None
    created_at: datetime | None = None
    run_started_at: datetime | None = None
    updated_at: datetime | None = None
    completed_at: datetime | None = None
    html_url: str | None = None
    event_source: Literal["github_actions"] = "github_actions"


class DeploymentRequestLimits(BaseModel):
    max_pages_per_workflow: int
    max_runs_per_workflow: int
    github_per_page: int
    github_requests_used: int
    truncated: bool = False
    truncation_notes: list[str] = Field(default_factory=list)


class DeploymentCompleteness(BaseModel):
    """Whether the returned history is known-complete within request bounds.

    Overall ``sample_complete`` is true only when every *selected* environment
    that was attempted is complete. Production DORA metrics must use
    ``production_sample_complete`` so development pagination cannot invalidate them.
    """

    sample_complete: bool = True
    production_sample_complete: bool = True
    development_sample_complete: bool = True
    # Timestamp-classification completeness (separate from retrieval/pagination).
    # Unclassifiable = production success/failure with no usable effective timestamp
    # after completed_at → updated_at → run_started_at → created_at.
    timestamp_classification_complete: bool = True
    unclassifiable_production_events: int = 0
    workflows_attempted: int = 0
    workflows_succeeded: int = 0
    workflows_failed: int = 0
    workflows_not_found: int = 0
    production_workflows_attempted: int = 0
    production_workflows_succeeded: int = 0
    production_workflows_failed: int = 0
    production_workflows_not_found: int = 0
    development_workflows_attempted: int = 0
    development_workflows_succeeded: int = 0
    development_workflows_failed: int = 0
    development_workflows_not_found: int = 0
    notes: list[str] = Field(default_factory=list)


class EngineeringMetricStatus(BaseModel):
    """Phase 3a availability contract for Engineering Metrics (no fabricated zeros)."""

    available: bool = False
    value: float | None = None
    unit: str | None = None
    basis: str | None = None
    reason: str | None = None
    warnings: list[str] = Field(default_factory=list)
    sample_complete: bool = False


class EngineeringMetricsAvailability(BaseModel):
    deployment_frequency: EngineeringMetricStatus
    lead_time_for_changes: EngineeringMetricStatus
    change_failure_rate: EngineeringMetricStatus
    failed_deployment_recovery_time: EngineeringMetricStatus


class DeploymentHistoryResponse(BaseModel):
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
    items: list[NormalizedDeploymentEvent] = Field(default_factory=list)
    page: int = Field(ge=1)
    per_page: int = Field(ge=1, le=100)
    has_next: bool = False
    total_matched: int = 0
    limits: DeploymentRequestLimits
    completeness: DeploymentCompleteness
    metrics: EngineeringMetricsAvailability
    warnings: list[str] = Field(default_factory=list)

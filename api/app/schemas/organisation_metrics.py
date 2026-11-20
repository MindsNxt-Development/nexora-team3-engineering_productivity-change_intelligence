"""Schemas for organisation-level Engineering Metrics aggregation (Module 3).

Live-fetch only. No engineering metric persistence.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.deployments import (
    DeploymentCompleteness,
    DeploymentRequestLimits,
    NormalizedDeploymentEvent,
)
from app.schemas.engineering_metrics import (
    CodeChurnMetric,
    DeploymentFrequencyMetric,
    DeploymentRecoveryTimeMetric,
    EngineeringMetricsLimits,
    EngineeringMetricsResponse,
    FileRevisitRateMetric,
    LeadTimeForChangesMetric,
    ProductionDeploymentFailureRateMetric,
)
from app.schemas.repository import OrganisationRepositoryDiscovery, RepositorySummary

RepoProcessingStatus = Literal["success", "partial", "failed", "unconfigured"]
DeploymentRepoStatus = Literal["success", "failed", "unconfigured", "skipped"]


class OrganisationRepositoryMetricResult(BaseModel):
    """Per-repository outcome inside an organisation metrics response."""

    full_name: str
    owner_login: str
    name: str
    configured: bool = False
    status: RepoProcessingStatus
    metrics: EngineeringMetricsResponse | None = None
    error_code: str | None = None
    error_message: str | None = None


class OrganisationMetricsScope(BaseModel):
    organisation: str
    total_discovered: int = 0
    eligible_count: int = 0
    deployment_configured_count: int = 0
    repos_considered: int = 0
    repos_succeeded: int = 0
    repos_partial: int = 0
    repos_failed: int = 0
    repos_unconfigured: int = 0
    repo_list_complete: bool = False
    discovery: OrganisationRepositoryDiscovery | None = None


class OrganisationEngineeringMetricsResponse(BaseModel):
    organisation: str
    range_from: datetime
    range_to: datetime
    as_of: datetime
    data_freshness: str = "live_github_actions"
    event_source: Literal["github_actions"] = "github_actions"
    scope: OrganisationMetricsScope
    deployment_frequency: DeploymentFrequencyMetric
    lead_time_for_changes: LeadTimeForChangesMetric
    production_deployment_failure_rate: ProductionDeploymentFailureRateMetric
    deployment_recovery_time: DeploymentRecoveryTimeMetric
    code_churn: CodeChurnMetric
    file_revisit_rate: FileRevisitRateMetric
    repositories: list[OrganisationRepositoryMetricResult] = Field(default_factory=list)
    eligible_repositories: list[RepositorySummary] = Field(default_factory=list)
    limits: EngineeringMetricsLimits
    warnings: list[str] = Field(default_factory=list)
    rate_limited: bool = False
    total_duration_ms: float | None = None


class OrganisationDeploymentRepoResult(BaseModel):
    full_name: str
    configured: bool = False
    status: DeploymentRepoStatus
    event_count: int = 0
    error_code: str | None = None
    error_message: str | None = None


class OrganisationDeploymentHistoryResponse(BaseModel):
    organisation: str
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
    completeness: DeploymentCompleteness = Field(default_factory=DeploymentCompleteness)
    repositories: list[OrganisationDeploymentRepoResult] = Field(default_factory=list)
    scope: OrganisationMetricsScope
    warnings: list[str] = Field(default_factory=list)
    rate_limited: bool = False
    discovery_complete: bool = False

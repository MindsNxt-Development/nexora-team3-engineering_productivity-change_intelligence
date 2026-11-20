"""Schemas for Phase 4 — unified Engineering Metrics across catalogue repositories.

Live-fetch only. No engineering metric persistence. Reuses Module 3 metric models.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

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
from app.schemas.organisation_metrics import RepoProcessingStatus
from app.schemas.repository import CatalogueRepository


class UnifiedEngineeringMetricsScope(BaseModel):
    organisation: str | None = None
    repository: str | None = None
    selected_repository_count: int = 0
    successful_repository_count: int = 0
    partial_repository_count: int = 0
    failed_repository_count: int = 0
    unconfigured_repository_count: int = 0
    deployment_configured_count: int = 0
    catalogue_repository_count: int = 0
    catalogue_discovery_complete: bool = False
    catalogue_truncated: bool = False


class UnifiedRepositoryMetricResult(BaseModel):
    """Per-repository outcome inside a unified engineering-metrics response."""

    full_name: str
    owner_login: str
    name: str
    configured: bool = False
    status: RepoProcessingStatus
    connection_id: str | None = None
    metrics: EngineeringMetricsResponse | None = None
    error_code: str | None = None
    error_message: str | None = None
    warnings: list[str] = Field(default_factory=list)
    dora_unavailable_reason: str | None = None


class UnifiedEngineeringMetricsResponse(BaseModel):
    """Combined Engineering Metrics across catalogue repositories (all by default)."""

    scope: UnifiedEngineeringMetricsScope
    range_from: datetime
    range_to: datetime
    as_of: datetime
    data_freshness: str = "live_github_actions"
    event_source: Literal["github_actions"] = "github_actions"
    deployment_frequency: DeploymentFrequencyMetric
    lead_time_for_changes: LeadTimeForChangesMetric
    production_deployment_failure_rate: ProductionDeploymentFailureRateMetric
    deployment_recovery_time: DeploymentRecoveryTimeMetric
    code_churn: CodeChurnMetric
    file_revisit_rate: FileRevisitRateMetric
    repositories: list[UnifiedRepositoryMetricResult] = Field(default_factory=list)
    eligible_repositories: list[CatalogueRepository] = Field(default_factory=list)
    limits: EngineeringMetricsLimits
    partial: bool = False
    sample_complete: bool = False
    warnings: list[str] = Field(default_factory=list)
    rate_limited: bool = False
    total_duration_ms: float | None = None

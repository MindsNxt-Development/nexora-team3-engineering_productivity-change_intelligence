"""DORA Discovery Phase 2/5 — read-only workflow classification contracts.

Classification never enables workflows for DORA metrics. Results are ephemeral
(no PostgreSQL / engineering-event persistence).
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

WorkflowConfidenceBand = Literal["high", "medium", "low"]
WorkflowClassificationLabel = Literal[
    "likely_deployment",
    "possible_deployment",
    "likely_ci",
    "unclassified",
]
SuggestedDeploymentEnvironment = Literal[
    "production",
    "development",
    "staging",
    "unknown",
]
SuggestedDeploymentComponent = Literal["frontend", "backend"]

RepositoryDiscoveryOutcome = Literal["inspected", "skipped", "failed"]


class WorkflowClassificationResult(BaseModel):
    """One workflow's read-only deployment-likelihood classification."""

    repository_full_name: str
    owner_login: str
    repository_name: str
    workflow_id: int | str | None = None
    workflow_name: str | None = None
    workflow_path: str | None = None
    workflow_state: str | None = None
    confidence: WorkflowConfidenceBand
    confidence_score: float = Field(ge=0.0, le=100.0)
    classification: WorkflowClassificationLabel
    suggested_environment: SuggestedDeploymentEnvironment = "unknown"
    suggested_component: SuggestedDeploymentComponent | None = None
    expected_branch: str | None = None
    evidence: list[str] = Field(default_factory=list)
    uncertainty_reasons: list[str] = Field(default_factory=list)
    rejection_reasons: list[str] = Field(default_factory=list)
    yaml_fetched: bool = False
    yaml_parse_error: str | None = None
    # Phase 2 never auto-enables candidates for DORA aggregation.
    dora_enabled: bool = False
    connection_id: str | None = None
    warnings: list[str] = Field(default_factory=list)


class RepositoryWorkflowDiscoveryResult(BaseModel):
    """Bounded discovery + classification for a single repository."""

    repository_full_name: str
    owner_login: str
    repository_name: str
    workflows: list[WorkflowClassificationResult] = Field(default_factory=list)
    discovery_complete: bool = False
    truncated: bool = False
    rate_limited: bool = False
    permission_error: str | None = None
    connection_id: str | None = None
    workflows_listed: int = 0
    yaml_fetches_used: int = 0
    warnings: list[str] = Field(default_factory=list)
    # Phase 5 — explicit outcome (never conflate failed/skipped with empty).
    outcome: RepositoryDiscoveryOutcome = "inspected"
    outcome_reason: str | None = None


class CatalogueWorkflowDiscoveryResult(BaseModel):
    """Multi-repository discovery across the unified catalogue (multi-PAT)."""

    repositories: list[RepositoryWorkflowDiscoveryResult] = Field(default_factory=list)
    selected_repository_count: int = 0
    processed_repository_count: int = 0
    truncated: bool = False
    rate_limited: bool = False
    discovery_complete: bool = False
    warnings: list[str] = Field(default_factory=list)
    total_duration_ms: float | None = None
    # Phase 5 outcome aggregates
    repositories_inspected: int = 0
    repositories_skipped: int = 0
    repositories_failed: int = 0
    workflows_discovered: int = 0
    yaml_files_inspected: int = 0
    repository_budget_truncated: bool = False
    skip_reasons: list[str] = Field(default_factory=list)
    failure_reasons: list[str] = Field(default_factory=list)

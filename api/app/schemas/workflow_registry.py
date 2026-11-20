"""DORA Discovery Phase 3/5 — workflow configuration registry contracts.

Stores workflow configuration only (verified / pending / rejected).
Does not persist GitHub runs or engineering metrics.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

WorkflowRegistryStatus = Literal["verified", "pending", "rejected"]
WorkflowRegistrySource = Literal["icp_seed", "discovered", "manual"]
WorkflowRegistryEnvironment = Literal[
    "production",
    "development",
    "staging",
    "unknown",
]
WorkflowRegistryComponent = Literal["frontend", "backend"]
DiscoveryStatus = Literal["complete", "partial", "incomplete", "failed"]


class WorkflowRegistryEntry(BaseModel):
    """One configurable deployment-workflow registry record."""

    id: str
    repository_full_name: str
    owner_login: str
    repository_name: str
    workflow_id: int | str | None = None
    workflow_name: str | None = None
    workflow_path: str
    workflow_filename: str
    environment: WorkflowRegistryEnvironment = "unknown"
    component: WorkflowRegistryComponent | None = None
    expected_branch: str | None = None
    status: WorkflowRegistryStatus
    source: WorkflowRegistrySource = "discovered"
    confidence: Literal["high", "medium", "low"] | None = None
    confidence_score: float | None = Field(default=None, ge=0.0, le=100.0)
    classification: str | None = None
    evidence: list[str] = Field(default_factory=list)
    uncertainty_reasons: list[str] = Field(default_factory=list)
    rejection_reasons: list[str] = Field(default_factory=list)
    stale: bool = False
    last_seen_at: str | None = None
    confirmed_at: str | None = None
    rejected_at: str | None = None
    updated_at: str | None = None
    # Phase 4: True when verified + reliable mapping may feed DORA collection.
    dora_enabled: bool = False
    notes: str | None = None


class WorkflowRegistryUpdateRequest(BaseModel):
    """Edit mapping fields for a registry entry."""

    workflow_name: str | None = None
    workflow_path: str | None = None
    environment: WorkflowRegistryEnvironment | None = None
    component: WorkflowRegistryComponent | None = None
    expected_branch: str | None = None
    notes: str | None = None


class WorkflowRegistryListResponse(BaseModel):
    entries: list[WorkflowRegistryEntry] = Field(default_factory=list)
    verified_count: int = 0
    pending_count: int = 0
    rejected_count: int = 0
    stale_count: int = 0
    icp_seed_count: int = 0
    discovery_ran: bool = False
    discovery_complete: bool = False
    discovery_truncated: bool = False
    discovery_rate_limited: bool = False
    # Phase 5 — explicit catalogue-wide completeness.
    discovery_status: DiscoveryStatus | None = None
    catalogue_total: int = 0
    repositories_inspected: int = 0
    repositories_skipped: int = 0
    repositories_failed: int = 0
    workflows_discovered: int = 0
    yaml_files_inspected: int = 0
    skip_reasons: list[str] = Field(default_factory=list)
    failure_reasons: list[str] = Field(default_factory=list)
    stale_reconciliation_performed: bool = False
    # Phase 4: verified registry configurations feed DeploymentService / DORA.
    dora_uses_registry: bool = True
    warnings: list[str] = Field(default_factory=list)

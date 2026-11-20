"""Phase 4/5/6 synchronisation API contracts."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

SyncMode = Literal["auto", "initial", "incremental"]
SyncJobStatus = Literal["pending", "running", "succeeded", "partial", "failed"]
SyncCompleteness = Literal["complete", "partial", "failed", "unknown"]


class WorkflowRunSyncRequest(BaseModel):
    mode: SyncMode = "auto"
    organisation: str | None = Field(
        default=None,
        description="Optional organisation login filter from persisted catalogue.",
    )
    repository: str | None = Field(
        default=None,
        description="Optional repository full_name filter (owner/name).",
    )


class RepositorySyncResult(BaseModel):
    repository_full_name: str
    connection_id: str | None = None
    status: SyncJobStatus
    completeness: SyncCompleteness = "unknown"
    workflows_attempted: int = 0
    workflows_succeeded: int = 0
    workflows_failed: int = 0
    records_fetched: int = 0
    records_inserted: int = 0
    records_updated: int = 0
    reviews_fetched: int = 0
    files_fetched: int = 0
    timeline_events_fetched: int = 0
    incomplete_child_prs: int = 0
    compares_attempted: int = 0
    compares_succeeded: int = 0
    compares_failed: int = 0
    compares_truncated: int = 0
    commit_pr_lookups_attempted: int = 0
    commit_pr_links_fetched: int = 0
    snapshots_complete: bool = True
    pr_associations_complete: bool = True
    truncated: bool = False
    range_from: datetime | None = None
    range_to: datetime | None = None
    watermark_advanced: bool = False
    warnings: list[str] = Field(default_factory=list)
    error_summary: str | None = None


class WorkflowRunSyncResponse(BaseModel):
    job_id: int | None = None
    job_type: str
    entity_type: str = "workflow_runs"
    mode: SyncMode
    status: SyncJobStatus
    completeness: SyncCompleteness
    started_at: datetime | None = None
    finished_at: datetime | None = None
    repositories_selected: int = 0
    repositories_succeeded: int = 0
    repositories_failed: int = 0
    records_fetched: int = 0
    records_inserted: int = 0
    records_updated: int = 0
    rate_limit_reset_at: datetime | None = None
    collection_scope: str = (
        "dora_eligible_workflows"
    )
    notes: list[str] = Field(default_factory=list)
    repository_results: list[RepositorySyncResult] = Field(default_factory=list)
    message: str | None = None


class PullRequestGraphSyncResponse(BaseModel):
    job_id: int | None = None
    job_type: str
    entity_type: str = "pull_requests"
    mode: SyncMode
    status: SyncJobStatus
    completeness: SyncCompleteness
    started_at: datetime | None = None
    finished_at: datetime | None = None
    repositories_selected: int = 0
    repositories_succeeded: int = 0
    repositories_failed: int = 0
    records_fetched: int = 0
    records_inserted: int = 0
    records_updated: int = 0
    reviews_fetched: int = 0
    files_fetched: int = 0
    timeline_events_fetched: int = 0
    rate_limit_reset_at: datetime | None = None
    collection_scope: str = "all_mapped_repositories"
    notes: list[str] = Field(default_factory=list)
    repository_results: list[RepositorySyncResult] = Field(default_factory=list)
    message: str | None = None


class LeadTimeCommitSyncResponse(BaseModel):
    job_id: int | None = None
    job_type: str
    entity_type: str = "commit_snapshots"
    mode: SyncMode
    status: SyncJobStatus
    completeness: SyncCompleteness
    started_at: datetime | None = None
    finished_at: datetime | None = None
    repositories_selected: int = 0
    repositories_succeeded: int = 0
    repositories_failed: int = 0
    records_fetched: int = 0
    records_inserted: int = 0
    records_updated: int = 0
    compares_attempted: int = 0
    compares_succeeded: int = 0
    compares_failed: int = 0
    compares_truncated: int = 0
    commit_pr_lookups_attempted: int = 0
    commit_pr_links_fetched: int = 0
    rate_limit_reset_at: datetime | None = None
    collection_scope: str = "dora_eligible_repositories"
    notes: list[str] = Field(default_factory=list)
    repository_results: list[RepositorySyncResult] = Field(default_factory=list)
    message: str | None = None

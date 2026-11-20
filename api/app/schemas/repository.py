"""Schemas for repository responses (Module 1 Phases 2–4).

Engineering records are not persisted — GitHub remains the source of truth.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


class RepositorySummary(BaseModel):
    id: int
    name: str
    full_name: str
    owner_login: str
    description: str | None = None
    html_url: str | None = None
    private: bool = False
    visibility: str | None = None
    default_branch: str | None = None
    language: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    pushed_at: datetime | None = None
    archived: bool = False
    disabled: bool = False
    fork: bool = False
    stargazers_count: int | None = None
    forks_count: int | None = None


class RepositoryDetail(RepositorySummary):
    clone_url: str | None = None
    ssh_url: str | None = None
    open_issues_count: int | None = None


class BranchSummary(BaseModel):
    name: str
    protected: bool = False
    commit_sha: str | None = None
    commit_url: str | None = None


class CommitSummary(BaseModel):
    sha: str
    short_sha: str
    message: str
    author_name: str | None = None
    author_email: str | None = None
    author_date: datetime | None = None
    html_url: str | None = None
    author_login: str | None = None
    author_avatar_url: str | None = None


class PullRequestSummary(BaseModel):
    number: int
    title: str
    body: str | None = None
    state: str
    draft: bool = False
    user_login: str | None = None
    user_avatar_url: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    closed_at: datetime | None = None
    merged_at: datetime | None = None
    html_url: str | None = None
    base_ref: str | None = None
    head_ref: str | None = None
    head_sha: str | None = None
    base_sha: str | None = None


class PullRequestDetail(PullRequestSummary):
    merged: bool | None = None
    mergeable: bool | None = None
    comments: int | None = None
    review_comments: int | None = None
    commits: int | None = None
    additions: int | None = None
    deletions: int | None = None
    changed_files: int | None = None


class ChangedFileSummary(BaseModel):
    filename: str
    status: str
    additions: int = 0
    deletions: int = 0
    changes: int = 0
    previous_filename: str | None = None
    patch: str | None = None
    blob_url: str | None = None
    raw_url: str | None = None
    contents_url: str | None = None


class ReviewSummary(BaseModel):
    id: int
    user_login: str | None = None
    user_avatar_url: str | None = None
    state: str
    body: str | None = None
    submitted_at: datetime | None = None
    commit_id: str | None = None
    html_url: str | None = None


class RepositoryListQuery(BaseModel):
    page: int = Field(default=1, ge=1)
    per_page: int = Field(default=30, ge=1, le=100)
    type: str | None = Field(
        default="all",
        description="GitHub type filter: all|public|private|forks|sources|member",
    )
    sort: str | None = Field(default="updated", description="created|updated|pushed|full_name")
    direction: str | None = Field(default="desc", description="asc|desc")


class RepositoryExclusionCounts(BaseModel):
    """Counts of repositories excluded during organisation discovery."""

    archived: int = 0
    fork: int = 0
    disabled: int = 0


class OrganisationRepositoryDiscovery(BaseModel):
    """Complete organisation repository discovery result for org-level metrics.

    ``repositories`` contains only eligible repositories (identity via ``full_name``).
    Discovery completeness is explicit — truncated/failed walks never claim success.
    """

    organisation: str
    repositories: list[RepositorySummary] = Field(default_factory=list)
    total_discovered: int = 0
    eligible_count: int = 0
    excluded: RepositoryExclusionCounts = Field(default_factory=RepositoryExclusionCounts)
    discovery_complete: bool = False
    pages_fetched: int = 0
    truncated: bool = False
    truncation_notes: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class CatalogueRepository(RepositorySummary):
    """Unified catalogue entry deduplicated by ``owner/repository`` (full_name)."""

    accessible_via: list[str] = Field(
        default_factory=list,
        description="Connection IDs that can access this repository.",
    )
    organisations: list[str] = Field(
        default_factory=list,
        description="Organisation logins observed for this repository.",
    )


class ConnectionDiscoveryResult(BaseModel):
    """Per-connection outcome while building the unified catalogue."""

    connection_id: str
    organisation: str | None = None
    account_login: str | None = None
    status: str
    organisations_discovered: list[str] = Field(default_factory=list)
    repositories_discovered: int = 0
    pages_fetched: int = 0
    discovery_complete: bool = False
    truncated: bool = False
    message: str | None = None
    warnings: list[str] = Field(default_factory=list)


class UnifiedRepositoryCatalogue(BaseModel):
    """Merged repository catalogue across all connected PATs.

    Deduplicated by canonical GitHub identity ``owner/repository`` (full_name).
    Engineering payloads are never persisted — this is a live discovery result.
    """

    repositories: list[CatalogueRepository] = Field(default_factory=list)
    total_repositories: int = 0
    connection_results: list[ConnectionDiscoveryResult] = Field(default_factory=list)
    discovery_complete: bool = False
    truncated: bool = False
    warnings: list[str] = Field(default_factory=list)
    message: str | None = None

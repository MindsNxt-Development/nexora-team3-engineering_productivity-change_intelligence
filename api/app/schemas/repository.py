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

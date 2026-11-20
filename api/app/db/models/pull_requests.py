"""Phase 5 — pull request graph ORM models.

Persists PR summaries/details, reviews, changed files (no patch), and filtered
timeline events required by Delivery Insights. Analytics remain on live GitHub
until a later cutover phase.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


class PullRequest(Base):
    __tablename__ = "pull_requests"
    __table_args__ = (
        UniqueConstraint("repository_id", "number", name="uq_pull_requests_repo_number"),
        Index("ix_pull_requests_repository_id_merged_at", "repository_id", "merged_at"),
        Index("ix_pull_requests_repository_id_updated_at", "repository_id", "updated_at"),
        Index("ix_pull_requests_repository_id_state", "repository_id", "state"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    repository_id: Mapped[int] = mapped_column(
        ForeignKey("repositories.id", ondelete="CASCADE"),
        nullable=False,
    )
    number: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(String(1024), nullable=False)
    body: Mapped[str | None] = mapped_column(Text, nullable=True)
    state: Mapped[str] = mapped_column(String(32), nullable=False)
    draft: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    user_login: Mapped[str | None] = mapped_column(String(255), nullable=True)
    user_avatar_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    html_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    merged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    base_ref: Mapped[str | None] = mapped_column(String(255), nullable=True)
    head_ref: Mapped[str | None] = mapped_column(String(255), nullable=True)
    head_sha: Mapped[str | None] = mapped_column(String(64), nullable=True)
    base_sha: Mapped[str | None] = mapped_column(String(64), nullable=True)
    merged: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    mergeable: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    comments: Mapped[int | None] = mapped_column(Integer, nullable=True)
    review_comments: Mapped[int | None] = mapped_column(Integer, nullable=True)
    commits_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    additions: Mapped[int | None] = mapped_column(Integer, nullable=True)
    deletions: Mapped[int | None] = mapped_column(Integer, nullable=True)
    changed_files: Mapped[int | None] = mapped_column(Integer, nullable=True)
    detail_synced_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    reviews_synced_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    files_synced_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    timeline_synced_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    reviews_complete: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    files_complete: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    timeline_complete: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    source_connection_id: Mapped[str | None] = mapped_column(String(64), nullable=True)

    reviews: Mapped[list[PullRequestReview]] = relationship(
        back_populates="pull_request",
        cascade="all, delete-orphan",
    )
    files: Mapped[list[PullRequestFile]] = relationship(
        back_populates="pull_request",
        cascade="all, delete-orphan",
    )
    timeline_events: Mapped[list[PullRequestTimelineEvent]] = relationship(
        back_populates="pull_request",
        cascade="all, delete-orphan",
    )


class PullRequestReview(Base):
    __tablename__ = "pull_request_reviews"
    __table_args__ = (
        UniqueConstraint("github_review_id", name="uq_pull_request_reviews_github_id"),
        Index("ix_pull_request_reviews_pr_submitted", "pull_request_id", "submitted_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    github_review_id: Mapped[int] = mapped_column(Integer, nullable=False)
    pull_request_id: Mapped[int] = mapped_column(
        ForeignKey("pull_requests.id", ondelete="CASCADE"),
        nullable=False,
    )
    user_login: Mapped[str | None] = mapped_column(String(255), nullable=True)
    user_avatar_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    state: Mapped[str] = mapped_column(String(64), nullable=False)
    body: Mapped[str | None] = mapped_column(Text, nullable=True)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    commit_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    html_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)

    pull_request: Mapped[PullRequest] = relationship(back_populates="reviews")


class PullRequestFile(Base):
    __tablename__ = "pull_request_files"
    __table_args__ = (
        UniqueConstraint(
            "pull_request_id",
            "filename",
            name="uq_pull_request_files_pr_filename",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    pull_request_id: Mapped[int] = mapped_column(
        ForeignKey("pull_requests.id", ondelete="CASCADE"),
        nullable=False,
    )
    filename: Mapped[str] = mapped_column(String(1024), nullable=False)
    status: Mapped[str] = mapped_column(String(64), nullable=False, default="unknown")
    additions: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    deletions: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    changes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    previous_filename: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    # Intentionally omit patch / blob / raw URLs for storage footprint.

    pull_request: Mapped[PullRequest] = relationship(back_populates="files")


class PullRequestTimelineEvent(Base):
    __tablename__ = "pull_request_timeline_events"
    __table_args__ = (
        UniqueConstraint(
            "event_key",
            name="uq_pull_request_timeline_events_event_key",
        ),
        Index(
            "ix_pull_request_timeline_events_pr_event_created",
            "pull_request_id",
            "event",
            "created_at",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    pull_request_id: Mapped[int] = mapped_column(
        ForeignKey("pull_requests.id", ondelete="CASCADE"),
        nullable=False,
    )
    # Stable key: github event id, node_id, or deterministic composite.
    event_key: Mapped[str] = mapped_column(String(255), nullable=False)
    github_event_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    node_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    event: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    actor_login: Mapped[str | None] = mapped_column(String(255), nullable=True)
    requested_reviewer_login: Mapped[str | None] = mapped_column(String(255), nullable=True)
    requested_team_slug: Mapped[str | None] = mapped_column(String(255), nullable=True)
    requested_team_name: Mapped[str | None] = mapped_column(String(255), nullable=True)

    pull_request: Mapped[PullRequest] = relationship(back_populates="timeline_events")

"""Phase 6 — lead-time commit snapshot ORM models.

Persists compare-derived commit facts and optional commit→PR associations.
Lead-time analytics remain on live GitHub until a later cutover phase.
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
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class CommitSnapshot(Base):
    __tablename__ = "commit_snapshots"
    __table_args__ = (
        UniqueConstraint(
            "repository_id",
            "sha",
            name="uq_commit_snapshots_repo_sha",
        ),
        Index("ix_commit_snapshots_repository_id_author_date", "repository_id", "author_date"),
        Index("ix_commit_snapshots_repository_id_last_seen_at", "repository_id", "last_seen_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    repository_id: Mapped[int] = mapped_column(
        ForeignKey("repositories.id", ondelete="CASCADE"),
        nullable=False,
    )
    sha: Mapped[str] = mapped_column(String(64), nullable=False)
    author_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    committer_date: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    message_subject: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    is_merge_commit: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    parent_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    first_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    source_connection_id: Mapped[str | None] = mapped_column(String(64), nullable=True)


class CommitPullRequest(Base):
    __tablename__ = "commit_pull_requests"
    __table_args__ = (
        UniqueConstraint(
            "repository_id",
            "sha",
            "pr_number",
            name="uq_commit_pull_requests_repo_sha_pr",
        ),
        Index("ix_commit_pull_requests_repository_id_sha", "repository_id", "sha"),
        Index("ix_commit_pull_requests_repository_id_pr_number", "repository_id", "pr_number"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    repository_id: Mapped[int] = mapped_column(
        ForeignKey("repositories.id", ondelete="CASCADE"),
        nullable=False,
    )
    sha: Mapped[str] = mapped_column(String(64), nullable=False)
    pr_number: Mapped[int] = mapped_column(Integer, nullable=False)
    synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    source_connection_id: Mapped[str | None] = mapped_column(String(64), nullable=True)

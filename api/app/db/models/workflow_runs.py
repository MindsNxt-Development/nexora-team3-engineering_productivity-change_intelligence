"""Phase 4 — persisted GitHub Actions workflow runs.

Storage is not limited to DORA-eligible runs; collection services decide
which workflows to fetch. Analytics remain on live GitHub in this phase.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


class WorkflowRun(Base):
    __tablename__ = "workflow_runs"
    __table_args__ = (
        UniqueConstraint("github_run_id", name="uq_workflow_runs_github_run_id"),
        Index("ix_workflow_runs_repository_id_created_at", "repository_id", "created_at"),
        Index("ix_workflow_runs_github_workflow_id_created_at", "github_workflow_id", "created_at"),
        Index("ix_workflow_runs_head_sha", "head_sha"),
        Index("ix_workflow_runs_path", "path"),
        Index("ix_workflow_runs_status", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    github_run_id: Mapped[int] = mapped_column(Integer, nullable=False)
    repository_id: Mapped[int] = mapped_column(
        ForeignKey("repositories.id", ondelete="CASCADE"),
        nullable=False,
    )
    github_workflow_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    run_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    run_attempt: Mapped[int | None] = mapped_column(Integer, nullable=True)
    head_sha: Mapped[str | None] = mapped_column(String(64), nullable=True)
    head_branch: Mapped[str | None] = mapped_column(String(255), nullable=True)
    status: Mapped[str | None] = mapped_column(String(64), nullable=True)
    conclusion: Mapped[str | None] = mapped_column(String(64), nullable=True)
    name: Mapped[str | None] = mapped_column(String(512), nullable=True)
    path: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    html_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    run_started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    source_connection_id: Mapped[str | None] = mapped_column(String(64), nullable=True)

    repository = relationship("Repository")

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates
from sqlalchemy.types import Uuid

from app.core.database import Base
from app.models.provider_time import require_aware_datetime


class PullRequest(Base):
    __tablename__ = "pull_request"
    __table_args__ = (
        UniqueConstraint(
            "repository_id",
            "provider_pull_request_id",
            name="uq_pull_request_repository_provider_pr",
        ),
    )

    pr_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    repository_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("repository.repository_id"), nullable=False
    )
    provider_pull_request_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source_branch: Mapped[str | None] = mapped_column(String(255), nullable=True)
    target_branch: Mapped[str | None] = mapped_column(String(255), nullable=True)
    title: Mapped[str | None] = mapped_column(String(500), nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    state: Mapped[str | None] = mapped_column(String(50), nullable=True)
    draft: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    head_sha: Mapped[str | None] = mapped_column(String(100), nullable=True)
    base_sha: Mapped[str | None] = mapped_column(String(100), nullable=True)
    merge_commit_sha: Mapped[str | None] = mapped_column(String(100), nullable=True)
    html_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Team 1 employee UUID. Not a foreign key. Not author_external_id.
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    # Provider user id. Not a Team 1 employee UUID and not a foreign key.
    author_external_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    author_contributor_identity_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("contributor_identity.contributor_identity_id"),
        nullable=True,
        index=True,
    )
    # External employee identifier (Team 1). The ERD draws an FK badge; no Team 3 FK is created.
    merged_by: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    provider_created_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    provider_updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    merged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_applied_source_revision: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False), nullable=True)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False), nullable=True)

    repository: Mapped[Repository] = relationship(back_populates="pull_requests")
    author_contributor: Mapped[ContributorIdentity | None] = relationship(
        back_populates="authored_pull_requests",
        foreign_keys=[author_contributor_identity_id],
    )
    changed_files: Mapped[list[PrChangedFile]] = relationship(back_populates="pull_request")
    reviews: Mapped[list[PrReview]] = relationship(back_populates="pull_request")
    task_links: Mapped[list[TaskPrLink]] = relationship(back_populates="pull_request")
    commit_links: Mapped[list[CommitPrLink]] = relationship(back_populates="pull_request")
    metrics: Mapped[list[PrMetrics]] = relationship(back_populates="pull_request")
    review_metrics: Mapped[list[ReviewMetrics]] = relationship(back_populates="pull_request")
    change_analyses: Mapped[list[ChangeAnalysis]] = relationship(back_populates="pull_request")
    expected_scopes: Mapped[list[ExpectedChangeScope]] = relationship(back_populates="pull_request")
    actual_scopes: Mapped[list[ActualChangeScope]] = relationship(back_populates="pull_request")
    build_links: Mapped[list[BuildPullRequest]] = relationship(back_populates="pull_request")

    @validates(
        "provider_created_at",
        "provider_updated_at",
        "closed_at",
        "merged_at",
    )
    def _validate_provider_timestamp(self, _key: str, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        return require_aware_datetime(value)

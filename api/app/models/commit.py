from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import JSON, DateTime, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates
from sqlalchemy.types import Uuid

from app.core.database import Base
from app.models.provider_time import require_aware_datetime


class Commit(Base):
    __tablename__ = "commit"
    __table_args__ = (
        UniqueConstraint("repository_id", "sha", name="uq_commit_repository_sha"),
    )

    commit_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    repository_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("repository.repository_id"), nullable=False
    )
    # Optional pointer retained from the ERD. Not exclusive membership.
    # A commit can also appear on many branches through commit_branch.
    branch_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("branch.branch_id"),
        nullable=True,
        index=True,
    )
    author_contributor_identity_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("contributor_identity.contributor_identity_id"),
        nullable=True,
        index=True,
    )
    committer_contributor_identity_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("contributor_identity.contributor_identity_id"),
        nullable=True,
        index=True,
    )
    sha: Mapped[str | None] = mapped_column(String(100), nullable=True)
    parent_shas: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    message: Mapped[str | None] = mapped_column(Text, nullable=True)
    author_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    author_email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # Provider user id. Not a Team 1 employee UUID.
    author_provider_user_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    committer_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    committer_email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    committer_provider_user_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    html_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    authored_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    committed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_applied_source_revision: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False), nullable=True)

    repository: Mapped[Repository] = relationship(back_populates="commits")
    branch: Mapped[Branch | None] = relationship(back_populates="commits")
    branch_memberships: Mapped[list[CommitBranch]] = relationship(back_populates="commit")
    author_contributor: Mapped[ContributorIdentity | None] = relationship(
        back_populates="authored_commits",
        foreign_keys=[author_contributor_identity_id],
    )
    committer_contributor: Mapped[ContributorIdentity | None] = relationship(
        back_populates="committed_commits",
        foreign_keys=[committer_contributor_identity_id],
    )
    pull_request_links: Mapped[list[CommitPrLink]] = relationship(back_populates="commit")
    build_links: Mapped[list[BuildCommit]] = relationship(back_populates="commit")
    deployments: Mapped[list[Deployment]] = relationship(back_populates="commit")

    @validates("authored_at", "committed_at")
    def _validate_provider_timestamp(self, _key: str, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        return require_aware_datetime(value)

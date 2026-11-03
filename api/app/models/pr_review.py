from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates
from sqlalchemy.types import Uuid

from app.core.database import Base
from app.models.provider_time import require_aware_datetime


class PrReview(Base):
    __tablename__ = "pr_review"
    __table_args__ = (
        UniqueConstraint(
            "pr_id",
            "provider_review_id",
            name="uq_pr_review_pr_provider_review",
        ),
    )

    review_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    pr_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("pull_request.pr_id"), nullable=False
    )
    provider_review_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # Team 1 employee UUID. Not a foreign key. Not reviewer_external_id.
    reviewer_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    # Provider user id. Not a Team 1 employee UUID and not a foreign key.
    reviewer_external_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    reviewer_contributor_identity_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("contributor_identity.contributor_identity_id"),
        nullable=True,
        index=True,
    )
    state: Mapped[str | None] = mapped_column(String(50), nullable=True)
    comments: Mapped[str | None] = mapped_column(Text, nullable=True)
    commit_sha: Mapped[str | None] = mapped_column(String(100), nullable=True)
    html_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_applied_source_revision: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False), nullable=True)

    pull_request: Mapped[PullRequest] = relationship(back_populates="reviews")
    reviewer_contributor: Mapped[ContributorIdentity | None] = relationship(
        back_populates="reviews",
        foreign_keys=[reviewer_contributor_identity_id],
    )

    @validates("submitted_at")
    def _validate_provider_timestamp(self, _key: str, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        return require_aware_datetime(value)

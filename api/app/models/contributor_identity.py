from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import DateTime, Index, String, text
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates
from sqlalchemy.types import Uuid

from app.core.database import Base
from app.models.identifiers import require_uuid


class ContributorIdentity(Base):
    """Team 3 map from a GitHub user to an optional Team 1 employee.

    organization_id, employee_id, department_id, and team_id are Team 1 UUID
    values. None of them is a foreign key. employee_id stays null when the
    GitHub user has no employee match. user_id is not stored.
    """

    __tablename__ = "contributor_identity"
    __table_args__ = (
        Index(
            "uq_contributor_identity_org_provider_user",
            "organization_id",
            "provider",
            "provider_user_id",
            unique=True,
            postgresql_where=text("provider_user_id IS NOT NULL"),
            sqlite_where=text("provider_user_id IS NOT NULL"),
        ),
    )

    contributor_identity_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    employee_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    department_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    team_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    provider: Mapped[str] = mapped_column(String(50), nullable=False)
    provider_user_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    github_login: Mapped[str | None] = mapped_column(String(255), nullable=True)
    display_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False), nullable=True)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False), nullable=True)

    authored_commits: Mapped[list[Commit]] = relationship(
        back_populates="author_contributor",
        foreign_keys="Commit.author_contributor_identity_id",
    )
    committed_commits: Mapped[list[Commit]] = relationship(
        back_populates="committer_contributor",
        foreign_keys="Commit.committer_contributor_identity_id",
    )
    authored_pull_requests: Mapped[list[PullRequest]] = relationship(
        back_populates="author_contributor",
        foreign_keys="PullRequest.author_contributor_identity_id",
    )
    reviews: Mapped[list[PrReview]] = relationship(
        back_populates="reviewer_contributor",
        foreign_keys="PrReview.reviewer_contributor_identity_id",
    )

    @validates("organization_id", "employee_id", "department_id", "team_id")
    def _validate_team1_uuid(self, _key: str, value: uuid.UUID | None) -> uuid.UUID | None:
        return require_uuid(value)

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates
from sqlalchemy.types import Uuid

from app.core.database import Base
from app.models.provider_time import require_aware_datetime


class Branch(Base):
    __tablename__ = "branch"
    __table_args__ = (
        Index(
            "uq_branch_repository_name",
            "repository_id",
            "name",
            unique=True,
            postgresql_where=text("name IS NOT NULL"),
            sqlite_where=text("name IS NOT NULL"),
        ),
    )

    branch_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    repository_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("repository.repository_id"), nullable=False
    )
    name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    is_default: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    last_commit_sha: Mapped[str | None] = mapped_column(String(100), nullable=True)
    protected: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    provider_updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_applied_source_revision: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False), nullable=True)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False), nullable=True)

    repository: Mapped[Repository] = relationship(back_populates="branches")
    commits: Mapped[list[Commit]] = relationship(back_populates="branch")
    memberships: Mapped[list[CommitBranch]] = relationship(back_populates="branch")

    @validates("provider_updated_at")
    def _validate_provider_timestamp(self, _key: str, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        return require_aware_datetime(value)

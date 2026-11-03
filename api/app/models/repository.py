from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates
from sqlalchemy.types import Uuid

from app.core.database import Base
from app.models.identifiers import require_uuid
from app.models.provider_time import require_aware_datetime


class Repository(Base):
    __tablename__ = "repository"
    __table_args__ = (
        UniqueConstraint(
            "organization_id",
            "provider",
            "provider_repository_id",
            name="uq_repository_org_provider_external",
        ),
        UniqueConstraint(
            "organization_id",
            "full_name",
            name="uq_repository_org_full_name",
        ),
    )

    repository_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    # Team 1 organization UUID. Not a foreign key into the Team 1 database.
    organization_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    provider_repository_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    owner_login: Mapped[str | None] = mapped_column(String(255), nullable=True)
    name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    full_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    provider: Mapped[str | None] = mapped_column(String(50), nullable=True)
    url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    default_branch: Mapped[str | None] = mapped_column(String(100), nullable=True)
    visibility: Mapped[str | None] = mapped_column(String(50), nullable=True)
    archived: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    disabled: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    is_active: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    provider_created_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    provider_updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_applied_source_revision: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False), nullable=True)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False), nullable=True)

    branches: Mapped[list[Branch]] = relationship(back_populates="repository")
    commits: Mapped[list[Commit]] = relationship(back_populates="repository")
    pull_requests: Mapped[list[PullRequest]] = relationship(back_populates="repository")
    components: Mapped[list[CodeComponent]] = relationship(back_populates="repository")
    builds: Mapped[list[Build]] = relationship(back_populates="repository")
    deployments: Mapped[list[Deployment]] = relationship(back_populates="repository")

    @validates("organization_id")
    def _validate_organization_id(self, _key: str, value: uuid.UUID | None) -> uuid.UUID | None:
        return require_uuid(value)

    @validates("provider_created_at", "provider_updated_at")
    def _validate_provider_timestamp(self, _key: str, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        return require_aware_datetime(value)

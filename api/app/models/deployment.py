from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, Text, event, text
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates
from sqlalchemy.types import Uuid

from app.core.database import Base
from app.models.provider_time import require_aware_datetime
from app.models.repository_scope import require_same_repository


class Deployment(Base):
    """Canonical deployment for one repository.

    deployment_id is the Team 3 identifier. provider_deployment_id is a vendor
    id. build_id and commit_id are optional and are not unique, so one build
    or commit may be deployed more than once. environment_name is a string,
    not a service record. status is an open string. ON DELETE NO ACTION:
    deleting the repository, build, or commit is refused while this row
    points at it. Service, incident, and RCA are not stored.
    """

    __tablename__ = "deployment"
    __table_args__ = (
        CheckConstraint(
            "provider_deployment_id IS NULL OR provider IS NOT NULL",
            name="ck_deployment_provider_id_requires_provider",
        ),
        Index(
            "uq_deployment_repository_provider_external",
            "repository_id",
            "provider",
            "provider_deployment_id",
            unique=True,
            postgresql_where=text("provider_deployment_id IS NOT NULL"),
            sqlite_where=text("provider_deployment_id IS NOT NULL"),
        ),
    )

    deployment_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    repository_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("repository.repository_id", ondelete="NO ACTION"),
        nullable=False,
        index=True,
    )
    build_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("build.build_id", ondelete="NO ACTION"),
        nullable=True,
        index=True,
    )
    commit_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("commit.commit_id", ondelete="NO ACTION"),
        nullable=True,
        index=True,
    )
    provider: Mapped[str | None] = mapped_column(String(50), nullable=True)
    provider_deployment_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    environment_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    status: Mapped[str | None] = mapped_column(String(50), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    url: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False), nullable=True)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False), nullable=True)

    repository: Mapped[Repository] = relationship(back_populates="deployments")
    build: Mapped[Build | None] = relationship(back_populates="deployments")
    commit: Mapped[Commit | None] = relationship(back_populates="deployments")

    @validates("started_at", "finished_at")
    def _validate_provider_timestamp(self, _key: str, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        return require_aware_datetime(value)


@event.listens_for(Deployment, "before_insert")
@event.listens_for(Deployment, "before_update")
def _deployment_same_repository(mapper, connection, target: Deployment) -> None:
    require_same_repository(
        connection,
        target.repository_id,
        "build",
        "build_id",
        target.build_id,
        "deployment build",
    )
    require_same_repository(
        connection,
        target.repository_id,
        "commit",
        "commit_id",
        target.commit_id,
        "deployment commit",
    )

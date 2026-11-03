from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    event,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates
from sqlalchemy.types import Uuid

from app.core.database import Base
from app.models.provider_time import require_aware_datetime
from app.models.repository_scope import repository_id_of, require_same_repository


class Build(Base):
    """Canonical build for one repository.

    build_id is the Team 3 identifier. provider_build_id is a vendor id and
    is not a foreign key. status is an open string. Deleting a repository is
    refused while a build still points at it (ON DELETE NO ACTION). No cascade.
    """

    __tablename__ = "build"
    __table_args__ = (
        CheckConstraint(
            "provider_build_id IS NULL OR provider IS NOT NULL",
            name="ck_build_provider_id_requires_provider",
        ),
        Index(
            "uq_build_repository_provider_external",
            "repository_id",
            "provider",
            "provider_build_id",
            unique=True,
            postgresql_where=text("provider_build_id IS NOT NULL"),
            sqlite_where=text("provider_build_id IS NOT NULL"),
        ),
    )

    build_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    repository_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("repository.repository_id", ondelete="NO ACTION"),
        nullable=False,
        index=True,
    )
    provider: Mapped[str | None] = mapped_column(String(50), nullable=True)
    provider_build_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    status: Mapped[str | None] = mapped_column(String(50), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    url: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False), nullable=True)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False), nullable=True)

    repository: Mapped[Repository] = relationship(back_populates="builds")
    commit_links: Mapped[list[BuildCommit]] = relationship(back_populates="build")
    pull_request_links: Mapped[list[BuildPullRequest]] = relationship(back_populates="build")
    deployments: Mapped[list[Deployment]] = relationship(back_populates="build")

    @validates("started_at", "finished_at")
    def _validate_provider_timestamp(self, _key: str, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        return require_aware_datetime(value)


class BuildCommit(Base):
    """Many commits can be recorded on one build, and one commit on many builds.

    ON DELETE NO ACTION. The build or commit must be unlinked before either
    parent row can be deleted.
    """

    __tablename__ = "build_commit"
    __table_args__ = (
        UniqueConstraint(
            "build_id",
            "commit_id",
            name="uq_build_commit_build_id_commit_id",
        ),
    )

    build_commit_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    build_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("build.build_id", ondelete="NO ACTION"),
        nullable=False,
    )
    commit_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("commit.commit_id", ondelete="NO ACTION"),
        nullable=False,
        index=True,
    )
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False), nullable=True)

    build: Mapped[Build] = relationship(back_populates="commit_links")
    commit: Mapped[Commit] = relationship(back_populates="build_links")


class BuildPullRequest(Base):
    """Many pull requests can be recorded on one build.

    ON DELETE NO ACTION. The build or pull request must be unlinked before
    either parent row can be deleted.
    """

    __tablename__ = "build_pull_request"
    __table_args__ = (
        UniqueConstraint(
            "build_id",
            "pr_id",
            name="uq_build_pull_request_build_id_pr_id",
        ),
    )

    build_pull_request_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    build_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("build.build_id", ondelete="NO ACTION"),
        nullable=False,
    )
    pr_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("pull_request.pr_id", ondelete="NO ACTION"),
        nullable=False,
        index=True,
    )
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False), nullable=True)

    build: Mapped[Build] = relationship(back_populates="pull_request_links")
    pull_request: Mapped[PullRequest] = relationship(back_populates="build_links")


@event.listens_for(BuildCommit, "before_insert")
@event.listens_for(BuildCommit, "before_update")
def _build_commit_same_repository(mapper, connection, target: BuildCommit) -> None:
    build_repository_id = repository_id_of(connection, "build", "build_id", target.build_id)
    if build_repository_id is None:
        return
    require_same_repository(
        connection,
        build_repository_id,
        "commit",
        "commit_id",
        target.commit_id,
        "build commit",
    )


@event.listens_for(BuildPullRequest, "before_insert")
@event.listens_for(BuildPullRequest, "before_update")
def _build_pull_request_same_repository(mapper, connection, target: BuildPullRequest) -> None:
    build_repository_id = repository_id_of(connection, "build", "build_id", target.build_id)
    if build_repository_id is None:
        return
    require_same_repository(
        connection,
        build_repository_id,
        "pull_request",
        "pr_id",
        target.pr_id,
        "build pull request",
    )

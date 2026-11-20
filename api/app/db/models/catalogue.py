"""Phase 2 — organisation / repository / multi-PAT access ORM models."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


class Organisation(Base):
    __tablename__ = "organisations"

    login: Mapped[str] = mapped_column(String(255), primary_key=True)
    name: Mapped[str | None] = mapped_column(String(512), nullable=True)
    synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    repository_links: Mapped[list[RepositoryOrganisation]] = relationship(
        back_populates="organisation",
        cascade="all, delete-orphan",
    )


class Repository(Base):
    __tablename__ = "repositories"
    __table_args__ = (
        UniqueConstraint("github_id", name="uq_repositories_github_id"),
        UniqueConstraint("full_name", name="uq_repositories_full_name"),
        Index("ix_repositories_owner_login", "owner_login"),
        Index("ix_repositories_pushed_at", "pushed_at"),
        Index("ix_repositories_full_name_nocase", "full_name"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    github_id: Mapped[int] = mapped_column(Integer, nullable=False)
    full_name: Mapped[str] = mapped_column(
        String(512, collation="NOCASE"),
        nullable=False,
    )
    owner_login: Mapped[str] = mapped_column(String(255), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    html_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    private: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    visibility: Mapped[str | None] = mapped_column(String(64), nullable=True)
    default_branch: Mapped[str | None] = mapped_column(String(255), nullable=True)
    language: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    pushed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    archived: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    disabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    fork: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    stargazers_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    forks_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_catalogue_sync_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    organisation_links: Mapped[list[RepositoryOrganisation]] = relationship(
        back_populates="repository",
        cascade="all, delete-orphan",
    )
    connection_links: Mapped[list[RepositoryConnection]] = relationship(
        back_populates="repository",
        cascade="all, delete-orphan",
    )


class RepositoryOrganisation(Base):
    __tablename__ = "repository_organisations"

    repository_id: Mapped[int] = mapped_column(
        ForeignKey("repositories.id", ondelete="CASCADE"),
        primary_key=True,
    )
    org_login: Mapped[str] = mapped_column(
        ForeignKey("organisations.login", ondelete="CASCADE"),
        primary_key=True,
    )

    repository: Mapped[Repository] = relationship(back_populates="organisation_links")
    organisation: Mapped[Organisation] = relationship(back_populates="repository_links")


class GitHubConnectionMeta(Base):
    """Connection metadata only — never stores PAT plaintext or ciphertext."""

    __tablename__ = "github_connections_meta"

    connection_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    organisation: Mapped[str | None] = mapped_column(String(255), nullable=True)
    organisation_name: Mapped[str | None] = mapped_column(String(512), nullable=True)
    account_login: Mapped[str | None] = mapped_column(String(255), nullable=True)
    membership_verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    status: Mapped[str] = mapped_column(String(64), nullable=False, default="connected")
    last_validated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    repository_links: Mapped[list[RepositoryConnection]] = relationship(
        back_populates="connection",
        cascade="all, delete-orphan",
    )


class RepositoryConnection(Base):
    __tablename__ = "repository_connections"
    __table_args__ = (Index("ix_repository_connections_connection_id", "connection_id"),)

    repository_id: Mapped[int] = mapped_column(
        ForeignKey("repositories.id", ondelete="CASCADE"),
        primary_key=True,
    )
    connection_id: Mapped[str] = mapped_column(
        ForeignKey("github_connections_meta.connection_id", ondelete="CASCADE"),
        primary_key=True,
    )
    last_verified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    repository: Mapped[Repository] = relationship(back_populates="connection_links")
    connection: Mapped[GitHubConnectionMeta] = relationship(back_populates="repository_links")

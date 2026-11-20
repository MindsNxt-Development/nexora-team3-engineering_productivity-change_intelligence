"""Phase 2 organisation and repository catalogue persistence.

Revision ID: 20261116_0002
Revises: 20261116_0001
Create Date: 2026-11-16

Adds organisations, repositories, repository_organisations,
github_connections_meta, and repository_connections. Does not touch PATs,
workflow registry, or later-phase engineering entity tables.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "20261116_0002"
down_revision: Union[str, Sequence[str], None] = "20261116_0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "organisations",
        sa.Column("login", sa.String(length=255), nullable=False),
        sa.Column("name", sa.String(length=512), nullable=True),
        sa.Column("synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("login"),
    )

    op.create_table(
        "github_connections_meta",
        sa.Column("connection_id", sa.String(length=64), nullable=False),
        sa.Column("organisation", sa.String(length=255), nullable=True),
        sa.Column("organisation_name", sa.String(length=512), nullable=True),
        sa.Column("account_login", sa.String(length=255), nullable=True),
        sa.Column("membership_verified", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("status", sa.String(length=64), nullable=False, server_default="connected"),
        sa.Column("last_validated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("connection_id"),
    )

    op.create_table(
        "repositories",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("github_id", sa.Integer(), nullable=False),
        sa.Column("full_name", sa.String(length=512, collation="NOCASE"), nullable=False),
        sa.Column("owner_login", sa.String(length=255), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("html_url", sa.String(length=1024), nullable=True),
        sa.Column("private", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("visibility", sa.String(length=64), nullable=True),
        sa.Column("default_branch", sa.String(length=255), nullable=True),
        sa.Column("language", sa.String(length=128), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("pushed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("archived", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("disabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("fork", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("stargazers_count", sa.Integer(), nullable=True),
        sa.Column("forks_count", sa.Integer(), nullable=True),
        sa.Column("last_catalogue_sync_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("github_id", name="uq_repositories_github_id"),
        sa.UniqueConstraint("full_name", name="uq_repositories_full_name"),
    )
    op.create_index("ix_repositories_owner_login", "repositories", ["owner_login"])
    op.create_index("ix_repositories_pushed_at", "repositories", ["pushed_at"])
    op.create_index("ix_repositories_full_name_nocase", "repositories", ["full_name"])

    op.create_table(
        "repository_organisations",
        sa.Column("repository_id", sa.Integer(), nullable=False),
        sa.Column("org_login", sa.String(length=255), nullable=False),
        sa.ForeignKeyConstraint(["org_login"], ["organisations.login"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["repository_id"], ["repositories.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("repository_id", "org_login"),
    )

    op.create_table(
        "repository_connections",
        sa.Column("repository_id", sa.Integer(), nullable=False),
        sa.Column("connection_id", sa.String(length=64), nullable=False),
        sa.Column("last_verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["connection_id"],
            ["github_connections_meta.connection_id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(["repository_id"], ["repositories.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("repository_id", "connection_id"),
    )
    op.create_index(
        "ix_repository_connections_connection_id",
        "repository_connections",
        ["connection_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_repository_connections_connection_id",
        table_name="repository_connections",
    )
    op.drop_table("repository_connections")
    op.drop_table("repository_organisations")
    op.drop_index("ix_repositories_full_name_nocase", table_name="repositories")
    op.drop_index("ix_repositories_pushed_at", table_name="repositories")
    op.drop_index("ix_repositories_owner_login", table_name="repositories")
    op.drop_table("repositories")
    op.drop_table("github_connections_meta")
    op.drop_table("organisations")

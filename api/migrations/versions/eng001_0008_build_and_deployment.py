"""Canonical build and deployment tables.

eng001_0008 follows eng001_0007. It creates empty tables. It does not read
or rewrite existing rows. Foreign keys use ON DELETE NO ACTION: a parent row
cannot be deleted while a child still references it. There is no cascade.

Revision ID: eng001_0008
Revises: eng001_0007
Create Date: 2026-11-02

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "eng001_0008"
down_revision: Union[str, Sequence[str], None] = "eng001_0007"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "build",
        sa.Column("build_id", sa.Uuid(), nullable=False),
        sa.Column("repository_id", sa.Uuid(), nullable=False),
        sa.Column("provider", sa.String(length=50), nullable=True),
        sa.Column("provider_build_id", sa.String(length=255), nullable=True),
        sa.Column("status", sa.String(length=50), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("url", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=False), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=False), nullable=True),
        sa.CheckConstraint(
            "provider_build_id IS NULL OR provider IS NOT NULL",
            name="ck_build_provider_id_requires_provider",
        ),
        sa.ForeignKeyConstraint(
            ["repository_id"],
            ["repository.repository_id"],
            name="fk_build_repository_id",
            ondelete="NO ACTION",
        ),
        sa.PrimaryKeyConstraint("build_id", name="pk_build"),
    )
    op.create_index("ix_build_repository_id", "build", ["repository_id"])
    op.create_index(
        "uq_build_repository_provider_external",
        "build",
        ["repository_id", "provider", "provider_build_id"],
        unique=True,
        postgresql_where=sa.text("provider_build_id IS NOT NULL"),
        sqlite_where=sa.text("provider_build_id IS NOT NULL"),
    )
    op.create_table(
        "build_commit",
        sa.Column("build_commit_id", sa.Uuid(), nullable=False),
        sa.Column("build_id", sa.Uuid(), nullable=False),
        sa.Column("commit_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=False), nullable=True),
        sa.ForeignKeyConstraint(
            ["build_id"],
            ["build.build_id"],
            name="fk_build_commit_build_id",
            ondelete="NO ACTION",
        ),
        sa.ForeignKeyConstraint(
            ["commit_id"],
            ["commit.commit_id"],
            name="fk_build_commit_commit_id",
            ondelete="NO ACTION",
        ),
        sa.PrimaryKeyConstraint("build_commit_id", name="pk_build_commit"),
        sa.UniqueConstraint(
            "build_id",
            "commit_id",
            name="uq_build_commit_build_id_commit_id",
        ),
    )
    op.create_index("ix_build_commit_commit_id", "build_commit", ["commit_id"])
    op.create_table(
        "build_pull_request",
        sa.Column("build_pull_request_id", sa.Uuid(), nullable=False),
        sa.Column("build_id", sa.Uuid(), nullable=False),
        sa.Column("pr_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=False), nullable=True),
        sa.ForeignKeyConstraint(
            ["build_id"],
            ["build.build_id"],
            name="fk_build_pull_request_build_id",
            ondelete="NO ACTION",
        ),
        sa.ForeignKeyConstraint(
            ["pr_id"],
            ["pull_request.pr_id"],
            name="fk_build_pull_request_pr_id",
            ondelete="NO ACTION",
        ),
        sa.PrimaryKeyConstraint("build_pull_request_id", name="pk_build_pull_request"),
        sa.UniqueConstraint(
            "build_id",
            "pr_id",
            name="uq_build_pull_request_build_id_pr_id",
        ),
    )
    op.create_index("ix_build_pull_request_pr_id", "build_pull_request", ["pr_id"])
    op.create_table(
        "deployment",
        sa.Column("deployment_id", sa.Uuid(), nullable=False),
        sa.Column("repository_id", sa.Uuid(), nullable=False),
        sa.Column("build_id", sa.Uuid(), nullable=True),
        sa.Column("commit_id", sa.Uuid(), nullable=True),
        sa.Column("provider", sa.String(length=50), nullable=True),
        sa.Column("provider_deployment_id", sa.String(length=255), nullable=True),
        sa.Column("environment_name", sa.String(length=255), nullable=True),
        sa.Column("status", sa.String(length=50), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("url", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=False), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=False), nullable=True),
        sa.CheckConstraint(
            "provider_deployment_id IS NULL OR provider IS NOT NULL",
            name="ck_deployment_provider_id_requires_provider",
        ),
        sa.ForeignKeyConstraint(
            ["repository_id"],
            ["repository.repository_id"],
            name="fk_deployment_repository_id",
            ondelete="NO ACTION",
        ),
        sa.ForeignKeyConstraint(
            ["build_id"],
            ["build.build_id"],
            name="fk_deployment_build_id",
            ondelete="NO ACTION",
        ),
        sa.ForeignKeyConstraint(
            ["commit_id"],
            ["commit.commit_id"],
            name="fk_deployment_commit_id",
            ondelete="NO ACTION",
        ),
        sa.PrimaryKeyConstraint("deployment_id", name="pk_deployment"),
    )
    op.create_index("ix_deployment_repository_id", "deployment", ["repository_id"])
    op.create_index("ix_deployment_build_id", "deployment", ["build_id"])
    op.create_index("ix_deployment_commit_id", "deployment", ["commit_id"])
    op.create_index(
        "uq_deployment_repository_provider_external",
        "deployment",
        ["repository_id", "provider", "provider_deployment_id"],
        unique=True,
        postgresql_where=sa.text("provider_deployment_id IS NOT NULL"),
        sqlite_where=sa.text("provider_deployment_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_table("deployment")
    op.drop_table("build_pull_request")
    op.drop_table("build_commit")
    op.drop_table("build")

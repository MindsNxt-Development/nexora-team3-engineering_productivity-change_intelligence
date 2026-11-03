"""Add contributor_identity and optional contributor links.

Team 1 UUIDs are stored without foreign keys. employee_id may be null.

Revision ID: eng001_0004
Revises: eng001_0003
Create Date: 2026-11-02

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "eng001_0004"
down_revision: Union[str, Sequence[str], None] = "eng001_0003"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "contributor_identity",
        sa.Column("contributor_identity_id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("employee_id", sa.Uuid(), nullable=True),
        sa.Column("department_id", sa.Uuid(), nullable=True),
        sa.Column("team_id", sa.Uuid(), nullable=True),
        sa.Column("provider", sa.String(length=50), nullable=False),
        sa.Column("provider_user_id", sa.String(length=255), nullable=True),
        sa.Column("github_login", sa.String(length=255), nullable=True),
        sa.Column("display_name", sa.String(length=255), nullable=True),
        sa.Column("email", sa.String(length=255), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=False), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=False), nullable=True),
        sa.PrimaryKeyConstraint("contributor_identity_id", name="pk_contributor_identity"),
    )
    op.create_index(
        "uq_contributor_identity_org_provider_user",
        "contributor_identity",
        ["organization_id", "provider", "provider_user_id"],
        unique=True,
        postgresql_where=sa.text("provider_user_id IS NOT NULL"),
        sqlite_where=sa.text("provider_user_id IS NOT NULL"),
    )
    with op.batch_alter_table("commit") as batch:
        batch.add_column(
            sa.Column("author_contributor_identity_id", sa.Uuid(), nullable=True)
        )
        batch.add_column(
            sa.Column("committer_contributor_identity_id", sa.Uuid(), nullable=True)
        )
        batch.create_foreign_key(
            "fk_commit_author_contributor_identity_id",
            "contributor_identity",
            ["author_contributor_identity_id"],
            ["contributor_identity_id"],
        )
        batch.create_foreign_key(
            "fk_commit_committer_contributor_identity_id",
            "contributor_identity",
            ["committer_contributor_identity_id"],
            ["contributor_identity_id"],
        )
    with op.batch_alter_table("pull_request") as batch:
        batch.add_column(
            sa.Column("author_contributor_identity_id", sa.Uuid(), nullable=True)
        )
        batch.create_foreign_key(
            "fk_pull_request_author_contributor_identity_id",
            "contributor_identity",
            ["author_contributor_identity_id"],
            ["contributor_identity_id"],
        )
    with op.batch_alter_table("pr_review") as batch:
        batch.add_column(
            sa.Column("reviewer_contributor_identity_id", sa.Uuid(), nullable=True)
        )
        batch.create_foreign_key(
            "fk_pr_review_reviewer_contributor_identity_id",
            "contributor_identity",
            ["reviewer_contributor_identity_id"],
            ["contributor_identity_id"],
        )


def downgrade() -> None:
    with op.batch_alter_table("pr_review") as batch:
        batch.drop_constraint(
            "fk_pr_review_reviewer_contributor_identity_id",
            type_="foreignkey",
        )
        batch.drop_column("reviewer_contributor_identity_id")
    with op.batch_alter_table("pull_request") as batch:
        batch.drop_constraint(
            "fk_pull_request_author_contributor_identity_id",
            type_="foreignkey",
        )
        batch.drop_column("author_contributor_identity_id")
    with op.batch_alter_table("commit") as batch:
        batch.drop_constraint(
            "fk_commit_committer_contributor_identity_id",
            type_="foreignkey",
        )
        batch.drop_constraint(
            "fk_commit_author_contributor_identity_id",
            type_="foreignkey",
        )
        batch.drop_column("committer_contributor_identity_id")
        batch.drop_column("author_contributor_identity_id")
    op.drop_index(
        "uq_contributor_identity_org_provider_user",
        table_name="contributor_identity",
    )
    op.drop_table("contributor_identity")

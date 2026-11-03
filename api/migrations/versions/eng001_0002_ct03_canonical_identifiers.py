"""CT-03 canonical identifiers and provider timestamps.

Adds nullable columns, replaces the global repository and commit unique keys
with organization- and repository-scoped keys, and converts three provider
event timestamps to UTC. Does not backfill values or set NOT NULL.

Revision ID: eng001_0002
Revises: eng001_0001
Create Date: 2026-10-29

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "eng001_0002"
down_revision: Union[str, Sequence[str], None] = "eng001_0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_PROVIDER_TIMESTAMP_COLUMNS = (
    ("commit", "committed_at"),
    ("pull_request", "merged_at"),
    ("pr_review", "submitted_at"),
)


def _drop_unique(table: str, name: str) -> None:
    with op.batch_alter_table(table) as batch:
        batch.drop_constraint(name, type_="unique")


def _add_unique(table: str, name: str, columns: list[str]) -> None:
    with op.batch_alter_table(table) as batch:
        batch.create_unique_constraint(name, columns)


def _set_timestamp_type(table: str, column: str, *, timezone: bool) -> None:
    bind = op.get_bind()
    existing = sa.DateTime(timezone=not timezone)
    target = sa.DateTime(timezone=timezone)
    if bind.dialect.name == "postgresql":
        using = f"{column} AT TIME ZONE 'UTC'"
        op.alter_column(
            table,
            column,
            existing_type=existing,
            type_=target,
            existing_nullable=True,
            postgresql_using=using,
        )
        return
    with op.batch_alter_table(table) as batch:
        batch.alter_column(
            column,
            existing_type=existing,
            type_=target,
            existing_nullable=True,
        )


def upgrade() -> None:
    op.add_column("repository", sa.Column("organization_id", sa.String(length=255), nullable=True))
    op.add_column(
        "repository",
        sa.Column("provider_repository_id", sa.String(length=255), nullable=True),
    )
    op.add_column("repository", sa.Column("owner_login", sa.String(length=255), nullable=True))
    op.add_column("repository", sa.Column("visibility", sa.String(length=50), nullable=True))
    op.add_column("repository", sa.Column("archived", sa.Boolean(), nullable=True))
    op.add_column("repository", sa.Column("disabled", sa.Boolean(), nullable=True))
    op.add_column(
        "repository",
        sa.Column("provider_created_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "repository",
        sa.Column("provider_updated_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column("branch", sa.Column("protected", sa.Boolean(), nullable=True))
    op.add_column(
        "branch",
        sa.Column("provider_updated_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column("commit", sa.Column("parent_shas", sa.JSON(), nullable=True))
    op.add_column(
        "commit",
        sa.Column("author_provider_user_id", sa.String(length=255), nullable=True),
    )
    op.add_column("commit", sa.Column("committer_name", sa.String(length=255), nullable=True))
    op.add_column("commit", sa.Column("committer_email", sa.String(length=255), nullable=True))
    op.add_column(
        "commit",
        sa.Column("committer_provider_user_id", sa.String(length=255), nullable=True),
    )
    op.add_column("commit", sa.Column("html_url", sa.Text(), nullable=True))
    op.add_column("commit", sa.Column("authored_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(
        "pull_request",
        sa.Column("provider_pull_request_id", sa.String(length=255), nullable=True),
    )
    op.add_column("pull_request", sa.Column("number", sa.Integer(), nullable=True))
    op.add_column("pull_request", sa.Column("draft", sa.Boolean(), nullable=True))
    op.add_column("pull_request", sa.Column("head_sha", sa.String(length=100), nullable=True))
    op.add_column("pull_request", sa.Column("base_sha", sa.String(length=100), nullable=True))
    op.add_column(
        "pull_request",
        sa.Column("merge_commit_sha", sa.String(length=100), nullable=True),
    )
    op.add_column("pull_request", sa.Column("html_url", sa.Text(), nullable=True))
    op.add_column(
        "pull_request",
        sa.Column("author_external_id", sa.String(length=255), nullable=True),
    )
    op.add_column(
        "pull_request",
        sa.Column("provider_created_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "pull_request",
        sa.Column("provider_updated_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column("pull_request", sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(
        "pr_changed_file",
        sa.Column("previous_path", sa.String(length=500), nullable=True),
    )
    op.add_column(
        "pr_changed_file",
        sa.Column("patch_availability", sa.String(length=50), nullable=True),
    )
    op.add_column(
        "pr_review",
        sa.Column("provider_review_id", sa.String(length=255), nullable=True),
    )
    op.add_column(
        "pr_review",
        sa.Column("reviewer_external_id", sa.String(length=255), nullable=True),
    )
    op.add_column("pr_review", sa.Column("commit_sha", sa.String(length=100), nullable=True))
    op.add_column("pr_review", sa.Column("html_url", sa.Text(), nullable=True))

    _drop_unique("repository", "uq_repository_full_name")
    _drop_unique("commit", "uq_commit_sha")
    _add_unique(
        "repository",
        "uq_repository_org_provider_external",
        ["organization_id", "provider", "provider_repository_id"],
    )
    _add_unique(
        "repository",
        "uq_repository_org_full_name",
        ["organization_id", "full_name"],
    )
    _add_unique("commit", "uq_commit_repository_sha", ["repository_id", "sha"])
    _add_unique(
        "pull_request",
        "uq_pull_request_repository_provider_pr",
        ["repository_id", "provider_pull_request_id"],
    )
    _add_unique(
        "pr_review",
        "uq_pr_review_pr_provider_review",
        ["pr_id", "provider_review_id"],
    )

    for table, column in _PROVIDER_TIMESTAMP_COLUMNS:
        _set_timestamp_type(table, column, timezone=True)


def downgrade() -> None:
    for table, column in reversed(_PROVIDER_TIMESTAMP_COLUMNS):
        _set_timestamp_type(table, column, timezone=False)

    _drop_unique("pr_review", "uq_pr_review_pr_provider_review")
    _drop_unique("pull_request", "uq_pull_request_repository_provider_pr")
    _drop_unique("commit", "uq_commit_repository_sha")
    _drop_unique("repository", "uq_repository_org_full_name")
    _drop_unique("repository", "uq_repository_org_provider_external")
    _add_unique("commit", "uq_commit_sha", ["sha"])
    _add_unique("repository", "uq_repository_full_name", ["full_name"])

    op.drop_column("pr_review", "html_url")
    op.drop_column("pr_review", "commit_sha")
    op.drop_column("pr_review", "reviewer_external_id")
    op.drop_column("pr_review", "provider_review_id")
    op.drop_column("pr_changed_file", "patch_availability")
    op.drop_column("pr_changed_file", "previous_path")
    op.drop_column("pull_request", "closed_at")
    op.drop_column("pull_request", "provider_updated_at")
    op.drop_column("pull_request", "provider_created_at")
    op.drop_column("pull_request", "author_external_id")
    op.drop_column("pull_request", "html_url")
    op.drop_column("pull_request", "merge_commit_sha")
    op.drop_column("pull_request", "base_sha")
    op.drop_column("pull_request", "head_sha")
    op.drop_column("pull_request", "draft")
    op.drop_column("pull_request", "number")
    op.drop_column("pull_request", "provider_pull_request_id")
    op.drop_column("commit", "authored_at")
    op.drop_column("commit", "html_url")
    op.drop_column("commit", "committer_provider_user_id")
    op.drop_column("commit", "committer_email")
    op.drop_column("commit", "committer_name")
    op.drop_column("commit", "author_provider_user_id")
    op.drop_column("commit", "parent_shas")
    op.drop_column("branch", "provider_updated_at")
    op.drop_column("branch", "protected")
    op.drop_column("repository", "provider_updated_at")
    op.drop_column("repository", "provider_created_at")
    op.drop_column("repository", "disabled")
    op.drop_column("repository", "archived")
    op.drop_column("repository", "visibility")
    op.drop_column("repository", "owner_login")
    op.drop_column("repository", "provider_repository_id")
    op.drop_column("repository", "organization_id")

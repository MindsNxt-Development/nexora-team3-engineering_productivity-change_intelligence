"""Phase 6 lead-time commit snapshots and commit→PR associations.

Revision ID: 20261116_0006
Revises: 20261116_0005
Create Date: 2026-11-16
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20261116_0006"
down_revision: Union[str, Sequence[str], None] = "20261116_0005"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "commit_snapshots",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("repository_id", sa.Integer(), nullable=False),
        sa.Column("sha", sa.String(length=64), nullable=False),
        sa.Column("author_date", sa.DateTime(timezone=True), nullable=True),
        sa.Column("committer_date", sa.DateTime(timezone=True), nullable=True),
        sa.Column("message_subject", sa.String(length=1024), nullable=True),
        sa.Column(
            "is_merge_commit",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column("parent_count", sa.Integer(), nullable=True),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("source_connection_id", sa.String(length=64), nullable=True),
        sa.ForeignKeyConstraint(
            ["repository_id"],
            ["repositories.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "repository_id",
            "sha",
            name="uq_commit_snapshots_repo_sha",
        ),
    )
    op.create_index(
        "ix_commit_snapshots_repository_id_author_date",
        "commit_snapshots",
        ["repository_id", "author_date"],
    )
    op.create_index(
        "ix_commit_snapshots_repository_id_last_seen_at",
        "commit_snapshots",
        ["repository_id", "last_seen_at"],
    )

    op.create_table(
        "commit_pull_requests",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("repository_id", sa.Integer(), nullable=False),
        sa.Column("sha", sa.String(length=64), nullable=False),
        sa.Column("pr_number", sa.Integer(), nullable=False),
        sa.Column("synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("source_connection_id", sa.String(length=64), nullable=True),
        sa.ForeignKeyConstraint(
            ["repository_id"],
            ["repositories.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "repository_id",
            "sha",
            "pr_number",
            name="uq_commit_pull_requests_repo_sha_pr",
        ),
    )
    op.create_index(
        "ix_commit_pull_requests_repository_id_sha",
        "commit_pull_requests",
        ["repository_id", "sha"],
    )
    op.create_index(
        "ix_commit_pull_requests_repository_id_pr_number",
        "commit_pull_requests",
        ["repository_id", "pr_number"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_commit_pull_requests_repository_id_pr_number",
        table_name="commit_pull_requests",
    )
    op.drop_index(
        "ix_commit_pull_requests_repository_id_sha",
        table_name="commit_pull_requests",
    )
    op.drop_table("commit_pull_requests")
    op.drop_index(
        "ix_commit_snapshots_repository_id_last_seen_at",
        table_name="commit_snapshots",
    )
    op.drop_index(
        "ix_commit_snapshots_repository_id_author_date",
        table_name="commit_snapshots",
    )
    op.drop_table("commit_snapshots")

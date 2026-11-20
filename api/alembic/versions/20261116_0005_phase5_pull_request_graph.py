"""Phase 5 pull request graph tables.

Revision ID: 20261116_0005
Revises: 20261116_0004
Create Date: 2026-11-16
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20261116_0005"
down_revision: Union[str, Sequence[str], None] = "20261116_0004"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "pull_requests",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("repository_id", sa.Integer(), nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(length=1024), nullable=False),
        sa.Column("body", sa.Text(), nullable=True),
        sa.Column("state", sa.String(length=32), nullable=False),
        sa.Column("draft", sa.Boolean(), nullable=False, server_default=sa.text("0")),
        sa.Column("user_login", sa.String(length=255), nullable=True),
        sa.Column("user_avatar_url", sa.String(length=1024), nullable=True),
        sa.Column("html_url", sa.String(length=1024), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("merged_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("base_ref", sa.String(length=255), nullable=True),
        sa.Column("head_ref", sa.String(length=255), nullable=True),
        sa.Column("head_sha", sa.String(length=64), nullable=True),
        sa.Column("base_sha", sa.String(length=64), nullable=True),
        sa.Column("merged", sa.Boolean(), nullable=True),
        sa.Column("mergeable", sa.Boolean(), nullable=True),
        sa.Column("comments", sa.Integer(), nullable=True),
        sa.Column("review_comments", sa.Integer(), nullable=True),
        sa.Column("commits_count", sa.Integer(), nullable=True),
        sa.Column("additions", sa.Integer(), nullable=True),
        sa.Column("deletions", sa.Integer(), nullable=True),
        sa.Column("changed_files", sa.Integer(), nullable=True),
        sa.Column("detail_synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reviews_synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("files_synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("timeline_synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "reviews_complete",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column(
            "files_complete",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column(
            "timeline_complete",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("source_connection_id", sa.String(length=64), nullable=True),
        sa.ForeignKeyConstraint(
            ["repository_id"],
            ["repositories.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "repository_id",
            "number",
            name="uq_pull_requests_repo_number",
        ),
    )
    op.create_index(
        "ix_pull_requests_repository_id_merged_at",
        "pull_requests",
        ["repository_id", "merged_at"],
    )
    op.create_index(
        "ix_pull_requests_repository_id_updated_at",
        "pull_requests",
        ["repository_id", "updated_at"],
    )
    op.create_index(
        "ix_pull_requests_repository_id_state",
        "pull_requests",
        ["repository_id", "state"],
    )

    op.create_table(
        "pull_request_reviews",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("github_review_id", sa.Integer(), nullable=False),
        sa.Column("pull_request_id", sa.Integer(), nullable=False),
        sa.Column("user_login", sa.String(length=255), nullable=True),
        sa.Column("user_avatar_url", sa.String(length=1024), nullable=True),
        sa.Column("state", sa.String(length=64), nullable=False),
        sa.Column("body", sa.Text(), nullable=True),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("commit_id", sa.String(length=64), nullable=True),
        sa.Column("html_url", sa.String(length=1024), nullable=True),
        sa.ForeignKeyConstraint(
            ["pull_request_id"],
            ["pull_requests.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "github_review_id",
            name="uq_pull_request_reviews_github_id",
        ),
    )
    op.create_index(
        "ix_pull_request_reviews_pr_submitted",
        "pull_request_reviews",
        ["pull_request_id", "submitted_at"],
    )

    op.create_table(
        "pull_request_files",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("pull_request_id", sa.Integer(), nullable=False),
        sa.Column("filename", sa.String(length=1024), nullable=False),
        sa.Column("status", sa.String(length=64), nullable=False, server_default="unknown"),
        sa.Column("additions", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("deletions", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("changes", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("previous_filename", sa.String(length=1024), nullable=True),
        sa.ForeignKeyConstraint(
            ["pull_request_id"],
            ["pull_requests.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "pull_request_id",
            "filename",
            name="uq_pull_request_files_pr_filename",
        ),
    )

    op.create_table(
        "pull_request_timeline_events",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("pull_request_id", sa.Integer(), nullable=False),
        sa.Column("event_key", sa.String(length=255), nullable=False),
        sa.Column("github_event_id", sa.Integer(), nullable=True),
        sa.Column("node_id", sa.String(length=255), nullable=True),
        sa.Column("event", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("actor_login", sa.String(length=255), nullable=True),
        sa.Column("requested_reviewer_login", sa.String(length=255), nullable=True),
        sa.Column("requested_team_slug", sa.String(length=255), nullable=True),
        sa.Column("requested_team_name", sa.String(length=255), nullable=True),
        sa.ForeignKeyConstraint(
            ["pull_request_id"],
            ["pull_requests.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "event_key",
            name="uq_pull_request_timeline_events_event_key",
        ),
    )
    op.create_index(
        "ix_pull_request_timeline_events_pr_event_created",
        "pull_request_timeline_events",
        ["pull_request_id", "event", "created_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_pull_request_timeline_events_pr_event_created",
        table_name="pull_request_timeline_events",
    )
    op.drop_table("pull_request_timeline_events")
    op.drop_table("pull_request_files")
    op.drop_index(
        "ix_pull_request_reviews_pr_submitted",
        table_name="pull_request_reviews",
    )
    op.drop_table("pull_request_reviews")
    op.drop_index("ix_pull_requests_repository_id_state", table_name="pull_requests")
    op.drop_index("ix_pull_requests_repository_id_updated_at", table_name="pull_requests")
    op.drop_index("ix_pull_requests_repository_id_merged_at", table_name="pull_requests")
    op.drop_table("pull_requests")

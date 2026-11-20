"""Phase 3 deployment workflow registry migration to SQLite.

Revision ID: 20261116_0003
Revises: 20261116_0002
Create Date: 2026-11-16

Adds workflow_registry_entries for configuration only. Does not migrate
encrypted file contents automatically — use the import command.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "20261116_0003"
down_revision: Union[str, Sequence[str], None] = "20261116_0002"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "workflow_registry_entries",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column(
            "repository_full_name",
            sa.String(length=512, collation="NOCASE"),
            nullable=False,
        ),
        sa.Column("owner_login", sa.String(length=255), nullable=False),
        sa.Column("repository_name", sa.String(length=255), nullable=False),
        sa.Column("workflow_id", sa.String(length=128), nullable=True),
        sa.Column("workflow_name", sa.String(length=512), nullable=True),
        sa.Column(
            "workflow_path",
            sa.String(length=1024, collation="NOCASE"),
            nullable=False,
        ),
        sa.Column("workflow_filename", sa.String(length=512), nullable=False),
        sa.Column("environment", sa.String(length=64), nullable=False),
        sa.Column("component", sa.String(length=64), nullable=True),
        sa.Column("expected_branch", sa.String(length=255), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("source", sa.String(length=32), nullable=False),
        sa.Column("confidence", sa.String(length=16), nullable=True),
        sa.Column("confidence_score", sa.Float(), nullable=True),
        sa.Column("classification", sa.String(length=64), nullable=True),
        sa.Column("evidence", sa.JSON(), nullable=False),
        sa.Column("uncertainty_reasons", sa.JSON(), nullable=False),
        sa.Column("rejection_reasons", sa.JSON(), nullable=False),
        sa.Column("stale", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("last_seen_at", sa.String(length=64), nullable=True),
        sa.Column("confirmed_at", sa.String(length=64), nullable=True),
        sa.Column("rejected_at", sa.String(length=64), nullable=True),
        sa.Column("updated_at", sa.String(length=64), nullable=True),
        sa.Column("dora_enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("row_created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("row_updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "repository_full_name",
            "workflow_path",
            name="uq_workflow_registry_repo_path",
        ),
    )
    op.create_index("ix_workflow_registry_status", "workflow_registry_entries", ["status"])
    op.create_index(
        "ix_workflow_registry_dora_enabled",
        "workflow_registry_entries",
        ["dora_enabled"],
    )
    op.create_index("ix_workflow_registry_stale", "workflow_registry_entries", ["stale"])
    op.create_index(
        "ix_workflow_registry_owner_login",
        "workflow_registry_entries",
        ["owner_login"],
    )


def downgrade() -> None:
    op.drop_index("ix_workflow_registry_owner_login", table_name="workflow_registry_entries")
    op.drop_index("ix_workflow_registry_stale", table_name="workflow_registry_entries")
    op.drop_index(
        "ix_workflow_registry_dora_enabled",
        table_name="workflow_registry_entries",
    )
    op.drop_index("ix_workflow_registry_status", table_name="workflow_registry_entries")
    op.drop_table("workflow_registry_entries")

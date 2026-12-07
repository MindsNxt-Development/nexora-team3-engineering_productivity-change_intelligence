"""Phase 3.1 — Change Intelligence mapping-review tables.

Revision ID: 20260304_0001
Revises:
Create Date: 2026-03-04
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20260304_0001"
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = ("change_intelligence",)
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "ci_mapping_reviews",
        sa.Column("mapping_id", sa.String(length=512), primary_key=True),
        sa.Column("relationship_type", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=64), nullable=False),
        sa.Column("subject_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "original_association_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column(
            "candidates_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("current_override_id", sa.String(length=128), nullable=True),
        sa.Column("latest_decision_id", sa.String(length=128), nullable=True),
        sa.Column("source_fingerprint", sa.String(length=128), nullable=False),
        sa.Column(
            "source_changed_since_review",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column(
            "automatic_confirmed",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    op.create_index(
        "ix_ci_mapping_reviews_relationship_type",
        "ci_mapping_reviews",
        ["relationship_type"],
    )
    op.create_index("ix_ci_mapping_reviews_status", "ci_mapping_reviews", ["status"])
    op.create_index(
        "ix_ci_mapping_reviews_type_status",
        "ci_mapping_reviews",
        ["relationship_type", "status"],
    )

    op.create_table(
        "ci_mapping_overrides",
        sa.Column("override_id", sa.String(length=128), primary_key=True),
        sa.Column("mapping_id", sa.String(length=512), nullable=False),
        sa.Column("relationship_type", sa.String(length=64), nullable=False),
        sa.Column("target_entity_type", sa.String(length=64), nullable=False),
        sa.Column("target_entity_id", sa.String(length=512), nullable=True),
        sa.Column("reviewer_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("rationale", sa.Text(), nullable=False),
        sa.Column("decision_id", sa.String(length=128), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.ForeignKeyConstraint(
            ["mapping_id"],
            ["ci_mapping_reviews.mapping_id"],
            ondelete="CASCADE",
        ),
    )
    op.create_index(
        "ix_ci_mapping_overrides_mapping_id",
        "ci_mapping_overrides",
        ["mapping_id"],
    )
    op.create_index(
        "ix_ci_mapping_overrides_decision_id",
        "ci_mapping_overrides",
        ["decision_id"],
    )

    op.create_table(
        "ci_mapping_history",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("mapping_id", sa.String(length=512), nullable=False),
        sa.Column("decision_id", sa.String(length=128), nullable=False),
        sa.Column("action", sa.String(length=64), nullable=False),
        sa.Column("previous_status", sa.String(length=64), nullable=True),
        sa.Column("new_status", sa.String(length=64), nullable=False),
        sa.Column("decision_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "original_association_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column(
            "previous_override_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
        sa.Column(
            "new_override_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
        sa.Column("reviewer_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("rationale", sa.Text(), nullable=True),
        sa.Column("source_fingerprint", sa.String(length=128), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.ForeignKeyConstraint(
            ["mapping_id"],
            ["ci_mapping_reviews.mapping_id"],
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint("decision_id", name="uq_ci_mapping_history_decision_id"),
        sa.UniqueConstraint(
            "mapping_id",
            "idempotency_key",
            name="uq_ci_mapping_history_mapping_idempotency",
        ),
    )
    op.create_index(
        "ix_ci_mapping_history_mapping_id",
        "ci_mapping_history",
        ["mapping_id"],
    )
    op.create_index(
        "ix_ci_mapping_history_mapping_decided",
        "ci_mapping_history",
        ["mapping_id", "decided_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_ci_mapping_history_mapping_decided", table_name="ci_mapping_history")
    op.drop_index("ix_ci_mapping_history_mapping_id", table_name="ci_mapping_history")
    op.drop_table("ci_mapping_history")
    op.drop_index("ix_ci_mapping_overrides_decision_id", table_name="ci_mapping_overrides")
    op.drop_index("ix_ci_mapping_overrides_mapping_id", table_name="ci_mapping_overrides")
    op.drop_table("ci_mapping_overrides")
    op.drop_index("ix_ci_mapping_reviews_type_status", table_name="ci_mapping_reviews")
    op.drop_index("ix_ci_mapping_reviews_status", table_name="ci_mapping_reviews")
    op.drop_index(
        "ix_ci_mapping_reviews_relationship_type", table_name="ci_mapping_reviews"
    )
    op.drop_table("ci_mapping_reviews")

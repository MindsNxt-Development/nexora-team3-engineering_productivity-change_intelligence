"""Store source revision text and one ingestion receipt per delivery.

Receipt uniqueness is organization_id, connection_id, and delivery_id.
This revision does not compare revisions and does not delete canonical rows.

Revision ID: eng001_0006
Revises: eng001_0005
Create Date: 2026-11-02

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "eng001_0006"
down_revision: Union[str, Sequence[str], None] = "eng001_0005"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_REVISION_TABLES = (
    "repository",
    "branch",
    "commit",
    "pull_request",
    "pr_changed_file",
    "pr_review",
)


def upgrade() -> None:
    for table_name in _REVISION_TABLES:
        op.add_column(
            table_name,
            sa.Column("last_applied_source_revision", sa.Text(), nullable=True),
        )
    op.create_table(
        "ingestion_receipt",
        sa.Column("receipt_id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("connection_id", sa.String(length=255), nullable=False),
        sa.Column("delivery_id", sa.String(length=255), nullable=False),
        sa.Column("fingerprint", sa.String(length=255), nullable=False),
        sa.Column("entity_type", sa.String(length=50), nullable=False),
        sa.Column("operation", sa.String(length=50), nullable=False),
        sa.Column("status", sa.String(length=50), nullable=False),
        sa.Column("canonical_id", sa.Uuid(), nullable=True),
        sa.Column("correlation_id", sa.String(length=255), nullable=True),
        sa.Column("source_revision", sa.Text(), nullable=True),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=False), nullable=True),
        sa.PrimaryKeyConstraint("receipt_id", name="pk_ingestion_receipt"),
        sa.UniqueConstraint(
            "organization_id",
            "connection_id",
            "delivery_id",
            name="uq_ingestion_receipt_org_connection_delivery",
        ),
    )


def downgrade() -> None:
    op.drop_table("ingestion_receipt")
    for table_name in reversed(_REVISION_TABLES):
        op.drop_column(table_name, "last_applied_source_revision")

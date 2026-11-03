"""Convert repository.organization_id to UUID.

The PostgreSQL cast accepts only canonical UUID text. Non-UUID values abort
the migration. Existing values are not rewritten and rows are not deleted.

Revision ID: eng001_0003
Revises: eng001_0002
Create Date: 2026-11-02

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "eng001_0003"
down_revision: Union[str, Sequence[str], None] = "eng001_0002"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_UUID_TEXT = (
    "^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
)


def _refuse_non_uuid_organization_ids() -> None:
    context = op.get_context()
    if context.as_sql or context.dialect.name != "postgresql":
        return
    bind = op.get_bind()
    invalid = bind.execute(
        sa.text(
            "SELECT count(*) FROM repository "
            "WHERE organization_id IS NOT NULL "
            f"AND organization_id !~* '{_UUID_TEXT}'"
        )
    ).scalar()
    if invalid:
        raise RuntimeError(
            "eng001_0003 refused: "
            f"{invalid} repository.organization_id values are not UUIDs"
        )


def upgrade() -> None:
    _refuse_non_uuid_organization_ids()
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.alter_column(
            "repository",
            "organization_id",
            existing_type=sa.String(length=255),
            type_=sa.Uuid(as_uuid=True),
            existing_nullable=True,
            postgresql_using="organization_id::uuid",
        )
        return
    with op.batch_alter_table("repository") as batch:
        batch.alter_column(
            "organization_id",
            existing_type=sa.String(length=255),
            type_=sa.Uuid(as_uuid=True),
            existing_nullable=True,
        )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.alter_column(
            "repository",
            "organization_id",
            existing_type=sa.Uuid(as_uuid=True),
            type_=sa.String(length=255),
            existing_nullable=True,
            postgresql_using="organization_id::text",
        )
        return
    with op.batch_alter_table("repository") as batch:
        batch.alter_column(
            "organization_id",
            existing_type=sa.Uuid(as_uuid=True),
            type_=sa.String(length=255),
            existing_nullable=True,
        )

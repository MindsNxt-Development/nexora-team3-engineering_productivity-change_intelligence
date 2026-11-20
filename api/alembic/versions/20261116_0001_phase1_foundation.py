"""Phase 1 SQLite foundation baseline (no entity tables).

Revision ID: 20261116_0001
Revises:
Create Date: 2026-11-16

Creates the Alembic version tracking baseline only. GitHub entity tables are
intentionally deferred to later phases.
"""

from __future__ import annotations

from typing import Sequence, Union

# revision identifiers, used by Alembic.
revision: str = "20261116_0001"
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # No application tables in Phase 1.
    pass


def downgrade() -> None:
    pass

"""Optional commit branch pointer, many-branch membership, and uniqueness.

eng001_0005 follows eng001_0004 so the Alembic history has one head.
It does not read contributor_identity. A nullable commit.branch_id still
holds at most one branch, so commit_branch stores membership. Existing
branch_id values are copied into that table and left on commit.

Duplicate branch names, changed-file paths, or commit/PR links abort the
upgrade. Those rows are not deleted.

Revision ID: eng001_0005
Revises: eng001_0004
Create Date: 2026-11-02

"""

import uuid
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "eng001_0005"
down_revision: Union[str, Sequence[str], None] = "eng001_0004"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _require_zero(sql: str, message: str) -> None:
    if op.get_context().as_sql:
        return
    count = op.get_bind().execute(sa.text(sql)).scalar()
    if count:
        raise RuntimeError(message)


def upgrade() -> None:
    _require_zero(
        """
        SELECT count(*) FROM (
            SELECT repository_id, name
            FROM branch
            WHERE name IS NOT NULL
            GROUP BY repository_id, name
            HAVING count(*) > 1
        ) duplicates
        """,
        "eng001_0005 refused: duplicate branch names exist within a repository",
    )
    _require_zero(
        """
        SELECT count(*) FROM (
            SELECT pr_id, file_path
            FROM pr_changed_file
            WHERE file_path IS NOT NULL
            GROUP BY pr_id, file_path
            HAVING count(*) > 1
        ) duplicates
        """,
        "eng001_0005 refused: duplicate changed-file paths exist within a pull request",
    )
    _require_zero(
        """
        SELECT count(*) FROM (
            SELECT commit_id, pr_id
            FROM commit_pr_link
            GROUP BY commit_id, pr_id
            HAVING count(*) > 1
        ) duplicates
        """,
        "eng001_0005 refused: duplicate commit_pr_link pairs exist",
    )
    op.create_table(
        "commit_branch",
        sa.Column("commit_branch_id", sa.Uuid(), nullable=False),
        sa.Column("commit_id", sa.Uuid(), nullable=False),
        sa.Column("branch_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=False), nullable=True),
        sa.ForeignKeyConstraint(
            ["commit_id"],
            ["commit.commit_id"],
            name="fk_commit_branch_commit_id",
        ),
        sa.ForeignKeyConstraint(
            ["branch_id"],
            ["branch.branch_id"],
            name="fk_commit_branch_branch_id",
        ),
        sa.PrimaryKeyConstraint("commit_branch_id", name="pk_commit_branch"),
        sa.UniqueConstraint(
            "commit_id",
            "branch_id",
            name="uq_commit_branch_commit_id_branch_id",
        ),
    )
    if op.get_context().as_sql:
        if op.get_context().dialect.name == "postgresql":
            op.execute(
                sa.text(
                    "INSERT INTO commit_branch (commit_branch_id, commit_id, branch_id) "
                    "SELECT gen_random_uuid(), commit_id, branch_id "
                    'FROM "commit" WHERE branch_id IS NOT NULL'
                )
            )
        rows = []
    else:
        rows = (
            op.get_bind()
            .execute(
                sa.text(
                    'SELECT commit_id, branch_id FROM "commit" '
                    "WHERE branch_id IS NOT NULL"
                )
            )
            .all()
        )
    for commit_id, branch_id in rows:
        op.get_bind().execute(
            sa.text(
                "INSERT INTO commit_branch (commit_branch_id, commit_id, branch_id) "
                "VALUES (:commit_branch_id, :commit_id, :branch_id)"
            ),
            {
                "commit_branch_id": str(uuid.uuid4()),
                "commit_id": str(commit_id),
                "branch_id": str(branch_id),
            },
        )
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.alter_column(
            "commit",
            "branch_id",
            existing_type=sa.Uuid(),
            nullable=True,
        )
    else:
        with op.batch_alter_table("commit") as batch:
            batch.alter_column(
                "branch_id",
                existing_type=sa.Uuid(),
                nullable=True,
            )
    op.create_index(
        "uq_branch_repository_name",
        "branch",
        ["repository_id", "name"],
        unique=True,
        postgresql_where=sa.text("name IS NOT NULL"),
        sqlite_where=sa.text("name IS NOT NULL"),
    )
    op.create_index(
        "uq_pr_changed_file_pr_id_file_path",
        "pr_changed_file",
        ["pr_id", "file_path"],
        unique=True,
        postgresql_where=sa.text("file_path IS NOT NULL"),
        sqlite_where=sa.text("file_path IS NOT NULL"),
    )
    with op.batch_alter_table("commit_pr_link") as batch:
        batch.create_unique_constraint(
            "uq_commit_pr_link_commit_id_pr_id",
            ["commit_id", "pr_id"],
        )


def downgrade() -> None:
    if not op.get_context().as_sql:
        null_branches = op.get_bind().execute(
            sa.text('SELECT count(*) FROM "commit" WHERE branch_id IS NULL')
        ).scalar()
        if null_branches:
            raise RuntimeError(
                "eng001_0005 downgrade refused: "
                f"{null_branches} commits have no branch_id. "
                "Those rows were not deleted."
            )
    with op.batch_alter_table("commit_pr_link") as batch:
        batch.drop_constraint("uq_commit_pr_link_commit_id_pr_id", type_="unique")
    op.drop_index("uq_pr_changed_file_pr_id_file_path", table_name="pr_changed_file")
    op.drop_index("uq_branch_repository_name", table_name="branch")
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.alter_column(
            "commit",
            "branch_id",
            existing_type=sa.Uuid(),
            nullable=False,
        )
    else:
        with op.batch_alter_table("commit") as batch:
            batch.alter_column(
                "branch_id",
                existing_type=sa.Uuid(),
                nullable=False,
            )
    op.drop_table("commit_branch")

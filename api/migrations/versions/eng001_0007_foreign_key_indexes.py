"""Add secondary indexes for foreign keys that are not already indexed.

Unique keys whose first column is the foreign key are left unchanged.
pr_metrics stays without a uniqueness rule. Its grain is not decided.

Revision ID: eng001_0007
Revises: eng001_0006
Create Date: 2026-11-02

"""

from typing import Sequence, Union

from alembic import op

revision: str = "eng001_0007"
down_revision: Union[str, Sequence[str], None] = "eng001_0006"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_INDEXES = (
    ("ix_commit_branch_id", "commit", ["branch_id"]),
    ("ix_commit_author_contributor_identity_id", "commit", ["author_contributor_identity_id"]),
    (
        "ix_commit_committer_contributor_identity_id",
        "commit",
        ["committer_contributor_identity_id"],
    ),
    (
        "ix_pull_request_author_contributor_identity_id",
        "pull_request",
        ["author_contributor_identity_id"],
    ),
    (
        "ix_pr_review_reviewer_contributor_identity_id",
        "pr_review",
        ["reviewer_contributor_identity_id"],
    ),
    ("ix_commit_branch_branch_id", "commit_branch", ["branch_id"]),
    ("ix_task_pr_link_pr_id", "task_pr_link", ["pr_id"]),
    ("ix_commit_pr_link_pr_id", "commit_pr_link", ["pr_id"]),
    ("ix_code_component_repository_id", "code_component", ["repository_id"]),
    ("ix_component_dependency_component_id", "component_dependency", ["component_id"]),
    (
        "ix_component_dependency_depends_on_component_id",
        "component_dependency",
        ["depends_on_component_id"],
    ),
    ("ix_pr_metrics_pr_id", "pr_metrics", ["pr_id"]),
    ("ix_review_metrics_pr_id", "review_metrics", ["pr_id"]),
    ("ix_change_analysis_pr_id", "change_analysis", ["pr_id"]),
    ("ix_change_finding_analysis_id", "change_finding", ["analysis_id"]),
    ("ix_change_finding_component_id", "change_finding", ["component_id"]),
    ("ix_expected_change_scope_pr_id", "expected_change_scope", ["pr_id"]),
    ("ix_actual_change_scope_pr_id", "actual_change_scope", ["pr_id"]),
    ("ix_scope_finding_actual_scope_id", "scope_finding", ["actual_scope_id"]),
)


def upgrade() -> None:
    for name, table_name, columns in _INDEXES:
        op.create_index(name, table_name, columns)


def downgrade() -> None:
    for name, table_name, _columns in reversed(_INDEXES):
        op.drop_index(name, table_name=table_name)

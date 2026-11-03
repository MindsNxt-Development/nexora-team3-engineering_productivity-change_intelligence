from sqlalchemy import JSON, DateTime, String, Text, create_engine, inspect
from sqlalchemy.schema import UniqueConstraint
from sqlalchemy.types import Uuid

from app.core.database import Base
from app.models import Commit, PrChangedFile, PrReview, PullRequest, Repository
from app.models.branch import Branch

EXPECTED_TABLES = {
    "repository",
    "branch",
    "commit",
    "pull_request",
    "pr_changed_file",
    "pr_review",
    "task_pr_link",
    "commit_pr_link",
    "code_component",
    "component_dependency",
    "pr_metrics",
    "review_metrics",
    "change_analysis",
    "change_finding",
    "expected_change_scope",
    "actual_change_scope",
    "scope_finding",
    "contributor_identity",
    "commit_branch",
    "ingestion_receipt",
    "build",
    "build_commit",
    "build_pull_request",
    "deployment",
}

ORIGINAL_TABLES = EXPECTED_TABLES - {
    "contributor_identity",
    "commit_branch",
    "ingestion_receipt",
    "build",
    "build_commit",
    "build_pull_request",
    "deployment",
}


def test_original_seventeen_tables_remain():
    assert ORIGINAL_TABLES <= set(Base.metadata.tables)
    assert len(ORIGINAL_TABLES) == 17
    assert "deployment_metrics" not in Base.metadata.tables
    assert "incident_pr_link" not in Base.metadata.tables


def test_commit_branch_pointer_is_optional_and_not_exclusive():
    assert Commit.__table__.c.branch_id.nullable is True
    assert Commit.__table__.c.branch_id.foreign_keys
    assert not Commit.__table__.c.branch_id.unique
    assert "commit_branch" in Base.metadata.tables


def test_branch_name_is_unique_per_repository_when_present():
    unique_constraints = [
        constraint
        for constraint in Branch.__table__.constraints
        if isinstance(constraint, UniqueConstraint)
    ]
    assert unique_constraints == []
    assert not Branch.__table__.c.name.unique
    index = next(
        index for index in Branch.__table__.indexes if index.name == "uq_branch_repository_name"
    )
    assert index.unique is True
    assert [column.name for column in index.columns] == ["repository_id", "name"]


def test_deferred_contract_columns_are_absent():
    for table in Base.metadata.tables.values():
        assert "patch" not in table.c
        assert "deleted_at" not in table.c
    assert "source_revision" not in Repository.__table__.c
    assert "source_revision" in Base.metadata.tables["ingestion_receipt"].c
    assert "patch" not in PrChangedFile.__table__.c
    assert isinstance(PrChangedFile.__table__.c.patch_availability.type, String)
    assert PrChangedFile.__table__.c.patch_availability.nullable is True


def test_organization_id_is_a_team1_uuid_and_provider_ids_stay_strings():
    organization = Repository.__table__.c.organization_id
    assert isinstance(organization.type, Uuid)
    assert organization.nullable is True
    assert not organization.foreign_keys
    for column in (
        Repository.__table__.c.provider_repository_id,
        PullRequest.__table__.c.provider_pull_request_id,
        PrReview.__table__.c.provider_review_id,
        PullRequest.__table__.c.author_external_id,
        PrReview.__table__.c.reviewer_external_id,
        Commit.__table__.c.author_provider_user_id,
    ):
        assert isinstance(column.type, String)
        assert column.nullable is True
        assert not column.foreign_keys


def test_team1_employee_columns_stay_uuids():
    for column in (
        PullRequest.__table__.c.created_by,
        PullRequest.__table__.c.merged_by,
        PrReview.__table__.c.reviewer_id,
    ):
        assert isinstance(column.type, Uuid)
        assert not column.foreign_keys


def test_provider_urls_and_parent_shas_use_unbounded_storage():
    assert isinstance(Commit.__table__.c.html_url.type, Text)
    assert isinstance(Commit.__table__.c.parent_shas.type, JSON)
    assert isinstance(PullRequest.__table__.c.html_url.type, Text)
    assert isinstance(PrReview.__table__.c.html_url.type, Text)


def test_provider_timestamps_are_timezone_aware_and_bookkeeping_times_are_not():
    aware = (
        Repository.__table__.c.provider_created_at,
        Repository.__table__.c.provider_updated_at,
        Branch.__table__.c.provider_updated_at,
        Commit.__table__.c.authored_at,
        Commit.__table__.c.committed_at,
        PullRequest.__table__.c.provider_created_at,
        PullRequest.__table__.c.provider_updated_at,
        PullRequest.__table__.c.closed_at,
        PullRequest.__table__.c.merged_at,
        PrReview.__table__.c.submitted_at,
    )
    for column in aware:
        assert isinstance(column.type, DateTime)
        assert column.type.timezone is True
        assert column.nullable is True
    for column in (
        Repository.__table__.c.created_at,
        Repository.__table__.c.updated_at,
        Branch.__table__.c.created_at,
        Commit.__table__.c.created_at,
        PullRequest.__table__.c.created_at,
        PrChangedFile.__table__.c.created_at,
        PrReview.__table__.c.created_at,
    ):
        assert column.type.timezone is False


def test_sqlite_create_all_matches_metadata():
    memory = create_engine("sqlite://")
    Base.metadata.create_all(memory)
    inspector = inspect(memory)
    assert set(inspector.get_table_names()) == EXPECTED_TABLES
    repository_uniques = {
        tuple(constraint["column_names"])
        for constraint in inspector.get_unique_constraints("repository")
    }
    assert ("organization_id", "full_name") in repository_uniques
    assert ("full_name",) not in repository_uniques
    commit_uniques = {
        tuple(constraint["column_names"])
        for constraint in inspector.get_unique_constraints("commit")
    }
    assert ("repository_id", "sha") in commit_uniques
    assert ("sha",) not in commit_uniques
    memory.dispose()

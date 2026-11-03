import os

from sqlalchemy import DateTime, Integer, Numeric, String, Text, create_engine, inspect
from sqlalchemy.engine.url import make_url
from sqlalchemy.orm import configure_mappers
from sqlalchemy.schema import ForeignKeyConstraint, UniqueConstraint
from sqlalchemy.types import Uuid

from app.core.database import Base, SessionLocal, engine
from app.models import (
    ActualChangeScope,
    ChangeAnalysis,
    ChangeFinding,
    CodeComponent,
    Commit,
    CommitPrLink,
    ComponentDependency,
    PrChangedFile,
    PrMetrics,
    PrReview,
    PullRequest,
    Repository,
    ReviewMetrics,
    ScopeFinding,
    TaskPrLink,
)
from app.models.branch import Branch
from app.models.build import Build
from app.models.deployment import Deployment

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

EXCLUDED_TABLES = {"deployment_metrics", "incident_pr_link"}

TEAM3_FOREIGN_KEYS = {
    ("branch", "repository_id"): ("repository", "repository_id"),
    ("commit", "repository_id"): ("repository", "repository_id"),
    ("commit", "branch_id"): ("branch", "branch_id"),
    ("commit", "author_contributor_identity_id"): (
        "contributor_identity",
        "contributor_identity_id",
    ),
    ("commit", "committer_contributor_identity_id"): (
        "contributor_identity",
        "contributor_identity_id",
    ),
    ("pull_request", "author_contributor_identity_id"): (
        "contributor_identity",
        "contributor_identity_id",
    ),
    ("pr_review", "reviewer_contributor_identity_id"): (
        "contributor_identity",
        "contributor_identity_id",
    ),
    ("commit_branch", "commit_id"): ("commit", "commit_id"),
    ("commit_branch", "branch_id"): ("branch", "branch_id"),
    ("pull_request", "repository_id"): ("repository", "repository_id"),
    ("pr_changed_file", "pr_id"): ("pull_request", "pr_id"),
    ("pr_review", "pr_id"): ("pull_request", "pr_id"),
    ("task_pr_link", "pr_id"): ("pull_request", "pr_id"),
    ("commit_pr_link", "commit_id"): ("commit", "commit_id"),
    ("commit_pr_link", "pr_id"): ("pull_request", "pr_id"),
    ("code_component", "repository_id"): ("repository", "repository_id"),
    ("component_dependency", "component_id"): ("code_component", "component_id"),
    ("component_dependency", "depends_on_component_id"): ("code_component", "component_id"),
    ("pr_metrics", "pr_id"): ("pull_request", "pr_id"),
    ("review_metrics", "pr_id"): ("pull_request", "pr_id"),
    ("change_analysis", "pr_id"): ("pull_request", "pr_id"),
    ("change_finding", "analysis_id"): ("change_analysis", "analysis_id"),
    ("change_finding", "component_id"): ("code_component", "component_id"),
    ("expected_change_scope", "pr_id"): ("pull_request", "pr_id"),
    ("actual_change_scope", "pr_id"): ("pull_request", "pr_id"),
    ("scope_finding", "actual_scope_id"): ("actual_change_scope", "actual_scope_id"),
    ("build", "repository_id"): ("repository", "repository_id"),
    ("build_commit", "build_id"): ("build", "build_id"),
    ("build_commit", "commit_id"): ("commit", "commit_id"),
    ("build_pull_request", "build_id"): ("build", "build_id"),
    ("build_pull_request", "pr_id"): ("pull_request", "pr_id"),
    ("deployment", "repository_id"): ("repository", "repository_id"),
    ("deployment", "build_id"): ("build", "build_id"),
    ("deployment", "commit_id"): ("commit", "commit_id"),
}

EXTERNAL_REFERENCE_COLUMNS = {
    ("task_pr_link", "task_id"),
    ("task_pr_link", "created_by"),
    ("pull_request", "created_by"),
    ("pull_request", "merged_by"),
    ("pr_review", "reviewer_id"),
    ("review_metrics", "reviewer_id"),
    ("change_analysis", "analyzed_by"),
    ("repository", "organization_id"),
    ("contributor_identity", "organization_id"),
    ("contributor_identity", "employee_id"),
    ("contributor_identity", "department_id"),
    ("contributor_identity", "team_id"),
    ("ingestion_receipt", "organization_id"),
    ("ingestion_receipt", "canonical_id"),
}


def _foreign_keys():
    found = {}
    for table in Base.metadata.tables.values():
        for constraint in table.constraints:
            if isinstance(constraint, ForeignKeyConstraint):
                for element in constraint.elements:
                    found[(table.name, element.parent.name)] = (
                        element.column.table.name,
                        element.column.name,
                    )
    return found


def test_metadata_contains_only_agreed_eng001_tables():
    configure_mappers()
    assert set(Base.metadata.tables) == EXPECTED_TABLES
    assert EXCLUDED_TABLES.isdisjoint(Base.metadata.tables)


def test_team3_foreign_keys_match_the_erd():
    assert _foreign_keys() == TEAM3_FOREIGN_KEYS


def test_external_identifiers_are_not_foreign_keys():
    foreign_keys = _foreign_keys()
    for table_name, column_name in EXTERNAL_REFERENCE_COLUMNS:
        assert (table_name, column_name) not in foreign_keys
        column = Base.metadata.tables[table_name].c[column_name]
        assert not column.foreign_keys

    provider_user_columns = [
        PullRequest.__table__.c.author_external_id,
        PrReview.__table__.c.reviewer_external_id,
        Commit.__table__.c.author_provider_user_id,
    ]
    for column in provider_user_columns:
        assert not column.foreign_keys
        assert isinstance(column.type, String)

    for (_, _), (target_table, _) in foreign_keys.items():
        assert target_table in EXPECTED_TABLES


def _unique_constraints():
    found = {}
    for table in Base.metadata.tables.values():
        for constraint in table.constraints:
            if isinstance(constraint, UniqueConstraint):
                found[constraint.name] = tuple(column.name for column in constraint.columns)
    return found


def test_uniqueness_is_scoped_to_organization_or_repository():
    constraints = _unique_constraints()
    assert constraints == {
        "uq_repository_org_provider_external": (
            "organization_id",
            "provider",
            "provider_repository_id",
        ),
        "uq_repository_org_full_name": ("organization_id", "full_name"),
        "uq_commit_repository_sha": ("repository_id", "sha"),
        "uq_pull_request_repository_provider_pr": (
            "repository_id",
            "provider_pull_request_id",
        ),
        "uq_pr_review_pr_provider_review": ("pr_id", "provider_review_id"),
        "uq_commit_branch_commit_id_branch_id": ("commit_id", "branch_id"),
        "uq_commit_pr_link_commit_id_pr_id": ("commit_id", "pr_id"),
        "uq_ingestion_receipt_org_connection_delivery": (
            "organization_id",
            "connection_id",
            "delivery_id",
        ),
        "uq_build_commit_build_id_commit_id": ("build_id", "commit_id"),
        "uq_build_pull_request_build_id_pr_id": ("build_id", "pr_id"),
    }
    assert not Repository.__table__.c.full_name.unique
    assert not Repository.__table__.c.name.unique
    assert not Commit.__table__.c.sha.unique
    assert not Commit.__table__.c.repository_id.unique


def test_relationship_cardinality():
    configure_mappers()
    assert Repository.branches.property.uselist
    assert not Branch.repository.property.uselist
    assert Repository.pull_requests.property.uselist
    assert PullRequest.changed_files.property.uselist
    assert PullRequest.reviews.property.uselist
    assert not PrChangedFile.pull_request.property.uselist
    assert Commit.pull_request_links.property.uselist
    assert PullRequest.commit_links.property.uselist
    assert CodeComponent.dependencies.property.uselist
    assert not ComponentDependency.component.property.uselist
    assert not ComponentDependency.depends_on_component.property.uselist
    assert ChangeAnalysis.findings.property.uselist
    assert not ChangeFinding.analysis.property.uselist
    assert ActualChangeScope.findings.property.uselist
    assert not ScopeFinding.actual_scope.property.uselist
    assert Repository.builds.property.uselist
    assert Repository.deployments.property.uselist
    assert not Build.repository.property.uselist
    assert Build.commit_links.property.uselist
    assert Build.pull_request_links.property.uselist
    assert not Deployment.build.property.uselist
    assert not Deployment.commit.property.uselist


def test_erd_relationships_without_foreign_key_columns_were_not_invented():
    assert "expected_scope_id" not in ActualChangeScope.__table__.c
    assert "scope_id" not in ActualChangeScope.__table__.c
    assert "task_pr_link_id" not in CommitPrLink.__table__.c
    assert not PullRequest.__table__.c.source_branch.foreign_keys
    assert not PullRequest.__table__.c.target_branch.foreign_keys
    assert ChangeFinding.__table__.c.component_id.nullable


def test_external_reference_types():
    uuid_columns = [
        TaskPrLink.__table__.c.task_id,
        TaskPrLink.__table__.c.created_by,
        PullRequest.__table__.c.created_by,
        PullRequest.__table__.c.merged_by,
        PrReview.__table__.c.reviewer_id,
        ReviewMetrics.__table__.c.reviewer_id,
    ]
    for column in uuid_columns:
        assert isinstance(column.type, Uuid)
    assert isinstance(ChangeAnalysis.__table__.c.analyzed_by.type, String)
    assert ChangeAnalysis.__table__.c.analyzed_by.type.length == 50
    assert not TaskPrLink.__table__.c.task_id.nullable


def test_selected_column_types():
    assert isinstance(Repository.__table__.c.full_name.type, String)
    assert Repository.__table__.c.full_name.type.length == 255
    assert isinstance(Commit.__table__.c.sha.type, String)
    assert Commit.__table__.c.sha.type.length == 100
    assert isinstance(Commit.__table__.c.message.type, Text)
    assert isinstance(PrChangedFile.__table__.c.additions.type, Integer)
    assert isinstance(PrMetrics.__table__.c.time_to_first_review.type, Integer)
    assert isinstance(ReviewMetrics.__table__.c.review_time_minutes.type, Integer)
    percentage = ActualChangeScope.__table__.c.expansion_percentage
    assert isinstance(percentage.type, Numeric)
    assert percentage.type.precision == 5
    assert percentage.type.scale == 2
    aware = {
        ("repository", "provider_created_at"),
        ("repository", "provider_updated_at"),
        ("branch", "provider_updated_at"),
        ("commit", "authored_at"),
        ("commit", "committed_at"),
        ("pull_request", "provider_created_at"),
        ("pull_request", "provider_updated_at"),
        ("pull_request", "closed_at"),
        ("pull_request", "merged_at"),
        ("pr_review", "submitted_at"),
        ("ingestion_receipt", "observed_at"),
        ("ingestion_receipt", "sent_at"),
        ("build", "started_at"),
        ("build", "finished_at"),
        ("deployment", "started_at"),
        ("deployment", "finished_at"),
    }
    for table in Base.metadata.tables.values():
        for column in table.columns:
            if not (column.name.endswith("_at") or column.name == "committed_at"):
                continue
            assert isinstance(column.type, DateTime)
            assert column.type.timezone is ((table.name, column.name) in aware)


def test_primary_keys():
    expected = {
        "repository": "repository_id",
        "branch": "branch_id",
        "commit": "commit_id",
        "pull_request": "pr_id",
        "pr_changed_file": "pr_file_id",
        "pr_review": "review_id",
        "task_pr_link": "link_id",
        "commit_pr_link": "link_id",
        "code_component": "component_id",
        "component_dependency": "dependency_id",
        "pr_metrics": "pr_metric_id",
        "review_metrics": "review_metric_id",
        "change_analysis": "analysis_id",
        "change_finding": "finding_id",
        "expected_change_scope": "scope_id",
        "actual_change_scope": "actual_scope_id",
        "scope_finding": "scope_finding_id",
        "contributor_identity": "contributor_identity_id",
        "commit_branch": "commit_branch_id",
        "ingestion_receipt": "receipt_id",
        "build": "build_id",
        "build_commit": "build_commit_id",
        "build_pull_request": "build_pull_request_id",
        "deployment": "deployment_id",
    }
    for table_name, column_name in expected.items():
        primary_key = {column.name for column in Base.metadata.tables[table_name].primary_key}
        assert primary_key == {column_name}
        assert isinstance(Base.metadata.tables[table_name].c[column_name].type, Uuid)


def test_metadata_creates_tables_without_a_live_server():
    memory = create_engine("sqlite://")
    Base.metadata.create_all(memory)
    created = set(inspect(memory).get_table_names())
    assert created == EXPECTED_TABLES
    memory.dispose()


def test_session_factory_uses_the_shared_engine_without_connecting():
    assert SessionLocal.kw["bind"] is engine
    assert engine.url == make_url(os.environ["DATABASE_URL"])

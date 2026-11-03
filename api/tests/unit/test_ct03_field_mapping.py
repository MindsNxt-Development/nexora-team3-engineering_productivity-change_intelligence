"""Field placement for CT-03 version 0.1 draft fixtures.

The wire contract is a draft. These tests check column placement against the
current models. They do not open a session or choose an HTTP status.
"""

import json
import uuid
from pathlib import Path

import pytest
from sqlalchemy import JSON, DateTime, Integer, String, Text
from sqlalchemy.orm import RelationshipProperty, configure_mappers
from sqlalchemy.schema import UniqueConstraint
from sqlalchemy.types import Uuid

from app.core.database import Base
from app.models import (
    Branch,
    Commit,
    PrChangedFile,
    PrReview,
    PullRequest,
    Repository,
    TaskPrLink,
)

FIXTURE_ROOT = Path(__file__).resolve().parents[1] / "fixtures" / "ct03"
PAYLOAD_PATH = FIXTURE_ROOT / "ct03_v0_1_draft_payloads.json"
UNRESOLVED_PATH = FIXTURE_ROOT / "unresolved_cases.json"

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

MODELS = {
    "repository": Repository,
    "branch": Branch,
    "commit": Commit,
    "pull_request": PullRequest,
    "changed_file": PrChangedFile,
    "review": PrReview,
}

FIXTURE_KEYS = {
    "repository": "repository_import",
    "branch": "branch_import",
    "commit": "commit_import",
    "pull_request": "pull_request_import",
    "changed_file": "changed_file_import",
    "review": "review_import",
}

# Draft record path -> current column. Renames follow the mapping document.
RECORD_TO_COLUMN = {
    "repository": (
        ("provider_repository_id", "provider_repository_id"),
        ("owner_login", "owner_login"),
        ("name", "name"),
        ("full_name", "full_name"),
        ("html_url", "url"),
        ("default_branch", "default_branch"),
        ("visibility", "visibility"),
        ("archived", "archived"),
        ("disabled", "disabled"),
        ("provider_created_at", "provider_created_at"),
        ("provider_updated_at", "provider_updated_at"),
    ),
    "branch": (
        ("name", "name"),
        ("head_sha", "last_commit_sha"),
        ("is_default", "is_default"),
        ("protected", "protected"),
        ("provider_updated_at", "provider_updated_at"),
    ),
    "commit": (
        ("sha", "sha"),
        ("parent_shas", "parent_shas"),
        ("message", "message"),
        ("author.name", "author_name"),
        ("author.email", "author_email"),
        ("author.provider_user_id", "author_provider_user_id"),
        ("committer.name", "committer_name"),
        ("committer.email", "committer_email"),
        ("committer.provider_user_id", "committer_provider_user_id"),
        ("authored_at", "authored_at"),
        ("committed_at", "committed_at"),
        ("html_url", "html_url"),
    ),
    "pull_request": (
        ("provider_pull_request_id", "provider_pull_request_id"),
        ("number", "number"),
        ("title", "title"),
        ("body", "description"),
        ("state", "state"),
        ("draft", "draft"),
        ("source_branch", "source_branch"),
        ("target_branch", "target_branch"),
        ("head_sha", "head_sha"),
        ("base_sha", "base_sha"),
        ("author_external_id", "author_external_id"),
        ("created_at", "provider_created_at"),
        ("updated_at", "provider_updated_at"),
        ("closed_at", "closed_at"),
        ("merged_at", "merged_at"),
        ("merge_commit_sha", "merge_commit_sha"),
        ("html_url", "html_url"),
    ),
    "changed_file": (
        ("path", "file_path"),
        ("previous_path", "previous_path"),
        ("status", "status"),
        ("additions", "additions"),
        ("deletions", "deletions"),
        ("changes", "changes"),
        ("patch_availability", "patch_availability"),
    ),
    "review": (
        ("provider_review_id", "provider_review_id"),
        ("reviewer_external_id", "reviewer_external_id"),
        ("state", "state"),
        ("body", "comments"),
        ("commit_sha", "commit_sha"),
        ("submitted_at", "submitted_at"),
        ("html_url", "html_url"),
    ),
}

# Present on the draft record and reached through a parent, or absent as a column.
NOT_PERSISTED_RECORD_FIELDS = {
    "repository": set(),
    "branch": {"provider_repository_id"},
    "commit": {"provider_repository_id"},
    "pull_request": {"provider_repository_id"},
    "changed_file": {"provider_repository_id", "provider_pull_request_id", "patch"},
    "review": {"provider_repository_id", "provider_pull_request_id"},
}

ENVELOPE_FIELDS_WITHOUT_COLUMNS = (
    "schema_version",
    "connection_id",
    "delivery_id",
    "correlation_id",
    "entity_type",
    "operation",
    "observed_at",
    "sent_at",
)

SOURCE_FIELDS_WITHOUT_COLUMNS = (
    "account_id",
    "external_id",
    "parent_external_id",
    "revision",
)

PARENT_FOREIGN_KEYS = {
    ("branch", "repository_id"): ("repository", "repository_id"),
    ("commit", "repository_id"): ("repository", "repository_id"),
    ("commit", "branch_id"): ("branch", "branch_id"),
    ("pull_request", "repository_id"): ("repository", "repository_id"),
    ("pr_changed_file", "pr_id"): ("pull_request", "pr_id"),
    ("pr_review", "pr_id"): ("pull_request", "pr_id"),
}

PROVIDER_TIMESTAMP_COLUMNS = (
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

BOOKKEEPING_TIMESTAMP_COLUMNS = (
    Repository.__table__.c.created_at,
    Repository.__table__.c.updated_at,
    Branch.__table__.c.created_at,
    Branch.__table__.c.updated_at,
    Commit.__table__.c.created_at,
    PullRequest.__table__.c.created_at,
    PullRequest.__table__.c.updated_at,
    PrChangedFile.__table__.c.created_at,
    PrReview.__table__.c.created_at,
)

STRING_LINKS_WITHOUT_FOREIGN_KEYS = (
    Branch.__table__.c.last_commit_sha,
    PullRequest.__table__.c.source_branch,
    PullRequest.__table__.c.target_branch,
    PullRequest.__table__.c.head_sha,
    PullRequest.__table__.c.base_sha,
    PullRequest.__table__.c.merge_commit_sha,
    PrReview.__table__.c.commit_sha,
)


def _load(path):
    return json.loads(path.read_text())


def _payloads():
    return _load(PAYLOAD_PATH)


def _lookup(record, path):
    value = record
    for part in path.split("."):
        value = value[part]
    return value


def project_mapped_columns(entity, payload):
    """Copy draft values onto current column names. This is not an importer."""
    projected = {
        column: _lookup(payload["record"], source)
        for source, column in RECORD_TO_COLUMN[entity]
    }
    if entity == "repository":
        projected["organization_id"] = payload["organization_id"]
        projected["provider"] = payload["source"]["provider"]
    return projected


def _mapped_record_keys(entity):
    keys = set()
    for source, _column in RECORD_TO_COLUMN[entity]:
        keys.add(source.split(".", 1)[0])
    return keys


def _column_names():
    return {column.name for table in Base.metadata.tables.values() for column in table.c}


def _fixture_node(payloads, fixture_name):
    if "." not in fixture_name:
        return payloads["examples"][fixture_name]
    section, name = fixture_name.split(".", 1)
    return payloads[section][name]


def test_fixtures_mark_ct03_version_0_1_as_a_draft():
    payloads = _payloads()
    unresolved = _load(UNRESOLVED_PATH)
    for document in (payloads["document"], unresolved):
        assert document["version"] == "0.1"
        assert document["contract_status"] == "draft"
    assert payloads["document"]["requirement_status"] == "approved"
    assert payloads["document"]["implementation_status"] == "not_started"
    assert payloads["document"]["endpoint_availability"] == "not_available"
    assert payloads["proposed_endpoint"]["status"] == "proposed_not_implemented"
    assert set(FIXTURE_KEYS.values()) <= set(payloads["examples"])
    assert "changed_file_binary_example" in payloads["examples"]


def test_original_seventeen_tables_remain():
    added = {
        "contributor_identity",
        "commit_branch",
        "ingestion_receipt",
        "build",
        "build_commit",
        "build_pull_request",
        "deployment",
    }
    assert set(Base.metadata.tables) == EXPECTED_TABLES
    assert EXPECTED_TABLES - added
    assert len(EXPECTED_TABLES - added) == 17


def test_draft_record_values_project_onto_current_columns():
    payloads = _payloads()
    for entity, fixture_key in FIXTURE_KEYS.items():
        payload = payloads["examples"][fixture_key]
        projected = project_mapped_columns(entity, payload)
        table = MODELS[entity].__table__
        assert set(payload["record"]) == (
            _mapped_record_keys(entity) | NOT_PERSISTED_RECORD_FIELDS[entity]
        )
        for column_name in projected:
            assert column_name in table.c
        for source, column in RECORD_TO_COLUMN[entity]:
            assert projected[column] == _lookup(payload["record"], source)
    commit_record = payloads["examples"]["commit_import"]["record"]
    for person in ("author", "committer"):
        assert set(commit_record[person]) == {"name", "email", "provider_user_id"}


def test_repository_envelope_identity_is_stored_on_the_repository_row_only():
    payload = _payloads()["examples"]["repository_import"]
    projected = project_mapped_columns("repository", payload)
    assert projected["organization_id"] == payload["organization_id"]
    assert projected["provider"] == payload["source"]["provider"]
    assert projected["url"] == payload["record"]["html_url"]
    assert isinstance(Repository.__table__.c.organization_id.type, Uuid)
    with pytest.raises(ValueError):
        uuid.UUID(payload["organization_id"])
    assert isinstance(Repository.__table__.c.provider.type, String)
    assert not Repository.__table__.c.organization_id.foreign_keys
    assert not Repository.__table__.c.provider.foreign_keys
    for entity in ("branch", "commit", "pull_request", "changed_file", "review"):
        child = project_mapped_columns(entity, _payloads()["examples"][FIXTURE_KEYS[entity]])
        assert "organization_id" not in child
        assert "provider" not in child


def test_renamed_draft_fields_use_the_current_column_names():
    payloads = _payloads()["examples"]
    branch = project_mapped_columns("branch", payloads["branch_import"])
    pull_request = project_mapped_columns("pull_request", payloads["pull_request_import"])
    changed_file = project_mapped_columns("changed_file", payloads["changed_file_import"])
    review = project_mapped_columns("review", payloads["review_import"])
    assert branch["last_commit_sha"] == payloads["branch_import"]["record"]["head_sha"]
    assert "head_sha" not in branch
    assert pull_request["description"] == payloads["pull_request_import"]["record"]["body"]
    assert pull_request["provider_created_at"] == payloads["pull_request_import"]["record"]["created_at"]
    assert pull_request["provider_updated_at"] == payloads["pull_request_import"]["record"]["updated_at"]
    assert "created_at" not in pull_request
    assert "updated_at" not in pull_request
    assert changed_file["file_path"] == payloads["changed_file_import"]["record"]["path"]
    assert "path" not in changed_file
    assert review["comments"] == payloads["review_import"]["record"]["body"]
    assert "body" not in review


def test_fields_that_cannot_be_persisted_have_no_column():
    payloads = _payloads()
    column_names = _column_names()
    entity_tables = (
        Repository.__table__,
        Branch.__table__,
        Commit.__table__,
        PullRequest.__table__,
        PrChangedFile.__table__,
        PrReview.__table__,
    )
    receipt_only = {
        "connection_id",
        "delivery_id",
        "correlation_id",
        "entity_type",
        "operation",
        "observed_at",
        "sent_at",
    }
    for name in ENVELOPE_FIELDS_WITHOUT_COLUMNS:
        if name in receipt_only:
            assert name in Base.metadata.tables["ingestion_receipt"].c
        else:
            assert name not in column_names
        for table in entity_tables:
            assert name not in table.c
    for name in SOURCE_FIELDS_WITHOUT_COLUMNS:
        assert name not in column_names
    assert "project_id" not in column_names
    assert "patch" not in column_names
    assert "deleted_at" not in column_names
    assert "source_revision" not in column_names or "source_revision" in (
        Base.metadata.tables["ingestion_receipt"].c
    )
    assert "source_revision" in Base.metadata.tables["ingestion_receipt"].c
    assert "receipt_id" in Base.metadata.tables["ingestion_receipt"].c
    for table in entity_tables:
        assert "receipt_id" not in table.c
        assert "last_applied_source_revision" in table.c
    for payload in payloads["examples"].values():
        for name in ENVELOPE_FIELDS_WITHOUT_COLUMNS:
            assert name in payload
        assert payload["references"]["project_id"]
        assert "account_id" in payload["source"]
        assert "revision" in payload["source"]
    assert "task_id" in TaskPrLink.__table__.c
    repository = project_mapped_columns(
        "repository", payloads["examples"]["repository_import"]
    )
    assert "is_active" not in repository
    assert "is_active" in Repository.__table__.c
    assert payloads["examples"]["repository_import"]["observed_at"] not in repository.values()
    assert payloads["examples"]["repository_import"]["sent_at"] not in repository.values()


def test_patch_text_stays_out_of_the_changed_file_projection():
    payloads = _payloads()["examples"]
    for fixture_key in ("changed_file_import", "changed_file_binary_example"):
        payload = payloads[fixture_key]
        projected = project_mapped_columns("changed_file", payload)
        assert "patch" in payload["record"]
        assert "patch" not in projected
        assert projected["patch_availability"] == payload["record"]["patch_availability"]
        assert isinstance(PrChangedFile.__table__.c.patch_availability.type, String)
    assert payloads["changed_file_binary_example"]["record"]["patch"] is None
    assert payloads["changed_file_import"]["record"]["patch"]


def test_branch_and_changed_file_external_ids_are_not_stored_values():
    payloads = _payloads()["examples"]
    branch_external_id = payloads["branch_import"]["source"]["external_id"]
    file_external_id = payloads["changed_file_import"]["source"]["external_id"]
    branch = project_mapped_columns("branch", payloads["branch_import"])
    changed_file = project_mapped_columns("changed_file", payloads["changed_file_import"])
    assert branch_external_id not in branch.values()
    assert file_external_id not in changed_file.values()
    assert branch["name"] == payloads["branch_import"]["record"]["name"]
    assert changed_file["file_path"] == payloads["changed_file_import"]["record"]["path"]


def test_provider_ids_stay_separate_from_canonical_uuid_primary_keys():
    payloads = _payloads()["examples"]
    primary_keys = {
        "repository": Repository.__table__.c.repository_id,
        "branch": Branch.__table__.c.branch_id,
        "commit": Commit.__table__.c.commit_id,
        "pull_request": PullRequest.__table__.c.pr_id,
        "changed_file": PrChangedFile.__table__.c.pr_file_id,
        "review": PrReview.__table__.c.review_id,
    }
    provider_id_columns = (
        Repository.__table__.c.provider_repository_id,
        PullRequest.__table__.c.provider_pull_request_id,
        PrReview.__table__.c.provider_review_id,
        Commit.__table__.c.sha,
    )
    for column in primary_keys.values():
        assert column.primary_key is True
        assert isinstance(column.type, Uuid)
    for column in provider_id_columns:
        assert column.primary_key is False
        assert isinstance(column.type, String)
        assert not column.foreign_keys
    for entity, column in primary_keys.items():
        assert column.name not in project_mapped_columns(
            entity, payloads[FIXTURE_KEYS[entity]]
        )
    draft_references = (
        payloads["branch_import"]["references"]["repository_id"],
        payloads["changed_file_import"]["references"]["pull_request_id"],
        payloads["review_import"]["references"]["pull_request_id"],
        _payloads()["acknowledgments"]["applied"]["canonical"]["id"],
    )
    for value in draft_references:
        with pytest.raises(ValueError):
            uuid.UUID(value)
    provider_examples = (
        payloads["repository_import"]["record"]["provider_repository_id"],
        payloads["pull_request_import"]["record"]["provider_pull_request_id"],
        payloads["review_import"]["record"]["provider_review_id"],
    )
    for value in provider_examples:
        assert isinstance(value, str)
        with pytest.raises(ValueError):
            uuid.UUID(value)


def test_provider_user_ids_stay_separate_from_team1_employee_uuids():
    payloads = _payloads()["examples"]
    pull_request = project_mapped_columns("pull_request", payloads["pull_request_import"])
    review = project_mapped_columns("review", payloads["review_import"])
    commit = project_mapped_columns("commit", payloads["commit_import"])
    assert pull_request["author_external_id"] == payloads["pull_request_import"]["record"]["author_external_id"]
    assert review["reviewer_external_id"] == payloads["review_import"]["record"]["reviewer_external_id"]
    assert commit["author_provider_user_id"] == (
        payloads["commit_import"]["record"]["author"]["provider_user_id"]
    )
    assert commit["committer_provider_user_id"] == (
        payloads["commit_import"]["record"]["committer"]["provider_user_id"]
    )
    provider_user_columns = (
        PullRequest.__table__.c.author_external_id,
        PrReview.__table__.c.reviewer_external_id,
        Commit.__table__.c.author_provider_user_id,
        Commit.__table__.c.committer_provider_user_id,
    )
    team1_columns = (
        PullRequest.__table__.c.created_by,
        PullRequest.__table__.c.merged_by,
        PrReview.__table__.c.reviewer_id,
    )
    for column in provider_user_columns:
        assert isinstance(column.type, String)
        assert not column.foreign_keys
    for column in team1_columns:
        assert isinstance(column.type, Uuid)
        assert not column.foreign_keys
        assert column.name not in pull_request
        assert column.name not in review
        assert column.name not in commit
    assert PullRequest.__table__.c.created_by is not PullRequest.__table__.c.author_external_id
    assert PrReview.__table__.c.reviewer_id is not PrReview.__table__.c.reviewer_external_id


def test_parent_foreign_keys_match_the_current_models():
    configure_mappers()
    relationship_names = {
        Branch: "repository",
        Commit: "repository",
        PullRequest: "repository",
        PrChangedFile: "pull_request",
        PrReview: "pull_request",
    }
    for (table_name, column_name), (parent_table, parent_column) in PARENT_FOREIGN_KEYS.items():
        column = Base.metadata.tables[table_name].c[column_name]
        assert column.nullable is (column_name == "branch_id")
        assert {(fk.column.table.name, fk.column.name) for fk in column.foreign_keys} == {
            (parent_table, parent_column)
        }
    assert isinstance(Commit.branch.property, RelationshipProperty)
    for model, name in relationship_names.items():
        assert isinstance(getattr(model, name).property, RelationshipProperty)
    for column in STRING_LINKS_WITHOUT_FOREIGN_KEYS:
        assert isinstance(column.type, String)
        assert not column.foreign_keys
    commit_record = _payloads()["examples"]["commit_import"]["record"]
    assert "branch_id" not in commit_record
    assert "branch_id" not in project_mapped_columns(
        "commit", _payloads()["examples"]["commit_import"]
    )
    assert Commit.__table__.c.branch_id.nullable is True
    assert not Commit.__table__.c.branch_id.unique


def test_scoped_identity_constraints_match_the_current_models():
    def unique_names(model):
        return {
            constraint.name
            for constraint in model.__table__.constraints
            if isinstance(constraint, UniqueConstraint)
        }

    assert unique_names(Repository) == {
        "uq_repository_org_provider_external",
        "uq_repository_org_full_name",
    }
    assert unique_names(Commit) == {"uq_commit_repository_sha"}
    assert unique_names(PullRequest) == {"uq_pull_request_repository_provider_pr"}
    assert unique_names(PrReview) == {"uq_pr_review_pr_provider_review"}
    assert unique_names(Branch) == set()
    assert unique_names(PrChangedFile) == set()
    assert not PullRequest.__table__.c.number.unique
    assert isinstance(PullRequest.__table__.c.number.type, Integer)
    assert isinstance(Commit.__table__.c.parent_shas.type, JSON)
    assert isinstance(Repository.__table__.c.url.type, String)
    assert Repository.__table__.c.url.type.length == 500
    assert Repository.__table__.c.default_branch.type.length == 100
    assert Branch.__table__.c.name.type.length == 255
    assert isinstance(Commit.__table__.c.html_url.type, Text)
    assert isinstance(PullRequest.__table__.c.html_url.type, Text)
    assert isinstance(PrReview.__table__.c.html_url.type, Text)


def test_provider_timestamps_are_timezone_aware_and_bookkeeping_times_are_naive():
    payloads = _payloads()["examples"]
    projected_timestamp_columns = {
        "repository": ("provider_created_at", "provider_updated_at"),
        "branch": ("provider_updated_at",),
        "commit": ("authored_at", "committed_at"),
        "pull_request": (
            "provider_created_at",
            "provider_updated_at",
            "closed_at",
            "merged_at",
        ),
        "review": ("submitted_at",),
    }
    for column in PROVIDER_TIMESTAMP_COLUMNS:
        assert isinstance(column.type, DateTime)
        assert column.type.timezone is True
        assert column.nullable is True
    for column in BOOKKEEPING_TIMESTAMP_COLUMNS:
        assert isinstance(column.type, DateTime)
        assert column.type.timezone is False
    for entity, column_names in projected_timestamp_columns.items():
        projected = project_mapped_columns(entity, payloads[FIXTURE_KEYS[entity]])
        for column_name in column_names:
            assert column_name in projected
            assert column_name not in {"created_at", "updated_at", "observed_at", "sent_at"}
            assert isinstance(MODELS[entity].__table__.c[column_name].type, DateTime)
            assert MODELS[entity].__table__.c[column_name].type.timezone is True
    pull_request = project_mapped_columns("pull_request", payloads["pull_request_import"])
    assert pull_request["provider_created_at"] == payloads["pull_request_import"]["record"]["created_at"]
    assert "observed_at" not in pull_request
    assert "sent_at" not in pull_request


def test_unresolved_cases_do_not_declare_an_outcome():
    payloads = _payloads()
    document = _load(UNRESOLVED_PATH)
    assert document["cases"]
    for case in document["cases"]:
        assert case["expected_outcome"] == "unresolved"
        assert case["decision"]
        if case["fixture"] is None:
            assert case["example_value"] is None
            continue
        if case["id"] == "commit-branch-parent":
            record = payloads["examples"][case["fixture"]]["record"]
            assert case["record_omits"] not in record
            assert case["example_value"] is None
            continue
        node = _fixture_node(payloads, case["fixture"])
        assert _lookup(node, case["field"]) == case["example_value"]


@pytest.mark.skip(
    reason="CT03-D03 is unresolved. Draft reference ids are not current UUID primary keys."
)
def test_resolve_draft_canonical_parent_reference():
    raise AssertionError("unresolved")


def test_draft_commit_does_not_assign_a_single_branch():
    payload = _payloads()["examples"]["commit_import"]
    projected = project_mapped_columns("commit", payload)
    assert "branch_id" not in payload["record"]
    assert "branch_id" not in projected
    assert Commit.__table__.c.branch_id.nullable is True
    membership = Base.metadata.tables["commit_branch"]
    assert [column.name for column in membership.primary_key] == ["commit_branch_id"]
    assert not membership.c.commit_id.unique


@pytest.mark.skip(
    reason="CT03-D02 is unresolved. The draft fixtures contain one organization and no approved tenant proof."
)
def test_two_tenants_share_a_provider_repository_id():
    raise AssertionError("unresolved")


@pytest.mark.skip(reason="CT03-D08 is unresolved. Draft error codes are not approved HTTP behavior.")
def test_parent_not_ready_http_status():
    raise AssertionError("unresolved")


@pytest.mark.skip(
    reason="Receipt storage is implemented. HTTP acknowledgement is not an approved CT-03 contract."
)
def test_duplicate_delivery_returns_a_stored_receipt():
    raise AssertionError("unresolved")


@pytest.mark.skip(
    reason="source.revision is stored as text. Comparing revisions to ignore a stale delivery is not defined."
)
def test_ignore_stale_delivery():
    raise AssertionError("unresolved")


@pytest.mark.skip(
    reason="CT03-D06 is unresolved. Patch text has no column and storage rules are not approved."
)
def test_store_patch_text():
    raise AssertionError("unresolved")

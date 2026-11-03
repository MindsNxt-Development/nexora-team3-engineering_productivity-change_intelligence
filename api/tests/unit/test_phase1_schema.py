import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.types import Uuid
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from app.core.database import Base
from app.models import (
    Branch,
    Commit,
    CommitBranch,
    ContributorIdentity,
    IngestionReceipt,
    PrChangedFile,
    PullRequest,
    Repository,
)
from app.models.ingestion_receipt import record_delivery
from app.models.pr_metrics import PrMetrics


@pytest.fixture
def session():
    engine = create_engine("sqlite://")

    @event.listens_for(engine, "connect")
    def _foreign_keys(dbapi_connection, _connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with factory() as db_session:
        yield db_session
    engine.dispose()


def _repository(session, **kwargs):
    row = Repository(**kwargs)
    session.add(row)
    session.flush()
    return row


def test_organization_id_accepts_a_uuid_and_rejects_draft_text(session):
    organization_id = uuid.uuid4()
    row = _repository(session, organization_id=organization_id, provider="github")
    assert row.organization_id == organization_id
    with pytest.raises(ValueError):
        Repository(organization_id="org-example-01")


def test_two_organizations_can_store_the_same_provider_repository_id(session):
    first_org = uuid.uuid4()
    second_org = uuid.uuid4()
    _repository(
        session,
        organization_id=first_org,
        provider="github",
        provider_repository_id="101",
        full_name="alpha/service",
    )
    _repository(
        session,
        organization_id=second_org,
        provider="github",
        provider_repository_id="101",
        full_name="beta/service",
    )
    with pytest.raises(IntegrityError):
        _repository(
            session,
            organization_id=first_org,
            provider="github",
            provider_repository_id="101",
            full_name="alpha/other",
        )


def test_contributor_mapping_allows_a_null_employee_id(session):
    organization_id = uuid.uuid4()
    unmapped = ContributorIdentity(
        organization_id=organization_id,
        employee_id=None,
        department_id=None,
        team_id=None,
        provider="github",
        provider_user_id="gh-user-1",
    )
    mapped = ContributorIdentity(
        organization_id=organization_id,
        employee_id=uuid.uuid4(),
        department_id=uuid.uuid4(),
        team_id=uuid.uuid4(),
        provider="github",
        provider_user_id="gh-user-2",
    )
    session.add_all([unmapped, mapped])
    session.flush()
    assert unmapped.employee_id is None
    assert not ContributorIdentity.__table__.c.employee_id.foreign_keys
    assert not ContributorIdentity.__table__.c.department_id.foreign_keys
    assert not ContributorIdentity.__table__.c.team_id.foreign_keys
    with pytest.raises(ValueError):
        ContributorIdentity(
            organization_id=organization_id,
            employee_id="not-an-employee",
            provider="github",
        )
    with pytest.raises(IntegrityError):
        session.add(
            ContributorIdentity(
                organization_id=organization_id,
                provider="github",
                provider_user_id="gh-user-1",
            )
        )
        session.flush()


def test_provider_user_id_is_not_written_into_created_by(session):
    repository = _repository(session)
    pull_request = PullRequest(
        repository_id=repository.repository_id,
        author_external_id="MDQ6VXNlcjE",
    )
    session.add(pull_request)
    session.flush()
    assert pull_request.created_by is None
    assert pull_request.author_external_id == "MDQ6VXNlcjE"
    assert isinstance(PullRequest.__table__.c.created_by.type, Uuid)
    assert isinstance(PullRequest.__table__.c.author_external_id.type, type(Repository.__table__.c.provider.type))


def test_commit_can_omit_branch_and_belong_to_several_branches(session):
    repository = _repository(session)
    commit = Commit(repository_id=repository.repository_id, branch_id=None, sha="abc")
    main = Branch(repository_id=repository.repository_id, name="main")
    release = Branch(repository_id=repository.repository_id, name="release")
    session.add_all([commit, main, release])
    session.flush()
    session.add_all(
        [
            CommitBranch(commit_id=commit.commit_id, branch_id=main.branch_id),
            CommitBranch(commit_id=commit.commit_id, branch_id=release.branch_id),
        ]
    )
    session.flush()
    assert commit.branch_id is None
    assert len(commit.branch_memberships) == 2
    with pytest.raises(IntegrityError):
        session.add(Commit(repository_id=repository.repository_id, sha="abc"))
        session.flush()


def test_duplicate_commit_branch_membership_is_rejected(session):
    repository = _repository(session)
    commit = Commit(repository_id=repository.repository_id, sha="def")
    branch = Branch(repository_id=repository.repository_id, name="main")
    session.add_all([commit, branch])
    session.flush()
    session.add(CommitBranch(commit_id=commit.commit_id, branch_id=branch.branch_id))
    session.flush()
    with pytest.raises(IntegrityError):
        session.add(CommitBranch(commit_id=commit.commit_id, branch_id=branch.branch_id))
        session.flush()


def test_branch_name_is_unique_inside_one_repository_only(session):
    first = _repository(session)
    second = _repository(session)
    session.add(Branch(repository_id=first.repository_id, name="main"))
    session.add(Branch(repository_id=second.repository_id, name="main"))
    session.add(Branch(repository_id=first.repository_id, name=None))
    session.add(Branch(repository_id=first.repository_id, name=None))
    session.flush()
    with pytest.raises(IntegrityError):
        session.add(Branch(repository_id=first.repository_id, name="main"))
        session.flush()


def test_changed_file_path_is_unique_inside_one_pull_request(session):
    repository = _repository(session)
    first = PullRequest(repository_id=repository.repository_id)
    second = PullRequest(repository_id=repository.repository_id)
    session.add_all([first, second])
    session.flush()
    session.add(PrChangedFile(pr_id=first.pr_id, file_path="src/app.py", patch_availability=None))
    session.add(PrChangedFile(pr_id=second.pr_id, file_path="src/app.py"))
    session.flush()
    assert "patch" not in PrChangedFile.__table__.c
    with pytest.raises(IntegrityError):
        session.add(PrChangedFile(pr_id=first.pr_id, file_path="src/app.py"))
        session.flush()


def _receipt(organization_id, fingerprint, connection_id="connection-1", delivery_id="delivery-1"):
    return IngestionReceipt(
        organization_id=organization_id,
        connection_id=connection_id,
        delivery_id=delivery_id,
        fingerprint=fingerprint,
        entity_type="repository",
        operation="upsert",
        status="stored",
    )


def test_same_delivery_and_fingerprint_does_not_write_a_second_receipt(session):
    organization_id = uuid.uuid4()
    repository = _repository(session, organization_id=organization_id, name="service")
    first = _receipt(organization_id, "fingerprint-a")
    first.canonical_id = repository.repository_id
    inserted = record_delivery(session, first)
    replay = record_delivery(session, _receipt(organization_id, "fingerprint-a"))
    assert inserted.outcome == "inserted"
    assert replay.outcome == "duplicate"
    assert replay.receipt.receipt_id == first.receipt_id
    assert session.scalar(select(func.count()).select_from(IngestionReceipt)) == 1
    assert repository.name == "service"


def test_same_delivery_and_different_fingerprint_is_a_conflict(session):
    organization_id = uuid.uuid4()
    repository = _repository(session, organization_id=organization_id, name="service")
    first = _receipt(organization_id, "fingerprint-a")
    first.canonical_id = repository.repository_id
    record_delivery(session, first)
    conflict = record_delivery(session, _receipt(organization_id, "fingerprint-b"))
    assert conflict.outcome == "conflict"
    assert conflict.receipt.fingerprint == "fingerprint-a"
    assert conflict.receipt.canonical_id == repository.repository_id
    assert repository.name == "service"
    assert session.scalar(select(func.count()).select_from(IngestionReceipt)) == 1
    other_connection = record_delivery(
        session,
        _receipt(organization_id, "fingerprint-a", connection_id="connection-2"),
    )
    assert other_connection.outcome == "inserted"
    assert session.scalar(select(func.count()).select_from(IngestionReceipt)) == 2


def test_provider_timestamp_without_an_offset_is_rejected_before_insert():
    repository = Repository()
    with pytest.raises(ValueError):
        repository.provider_created_at = datetime(2026, 11, 2, 9, 0, 0)
    repository.provider_created_at = datetime(2026, 11, 2, 9, 0, tzinfo=timezone.utc)
    repository.created_at = datetime(2026, 11, 2, 9, 0, 0)


def test_task_and_project_references_stay_optional():
    column_names = {column.name for table in Base.metadata.tables.values() for column in table.c}
    assert "project_id" not in column_names
    assert "task_id" in Base.metadata.tables["task_pr_link"].c
    assert "task_id" not in PullRequest.__table__.c
    assert not PrMetrics.__table__.c.pr_id.unique


def test_delete_and_patch_text_are_not_added_to_the_schema():
    column_names = {column.name for table in Base.metadata.tables.values() for column in table.c}
    assert "deleted_at" not in column_names
    assert "patch" not in column_names
    assert "patch_availability" in PrChangedFile.__table__.c

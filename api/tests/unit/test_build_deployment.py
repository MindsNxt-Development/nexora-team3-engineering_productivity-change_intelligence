import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import CheckConstraint, create_engine, event
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from app.core.database import Base
from app.models import (
    Build,
    BuildCommit,
    BuildPullRequest,
    Commit,
    Deployment,
    PullRequest,
    Repository,
)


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


def _repository(session) -> Repository:
    row = Repository(organization_id=uuid.uuid4(), provider="github")
    session.add(row)
    session.flush()
    return row


def test_build_links_many_commits_and_pull_requests(session):
    repository = _repository(session)
    build = Build(
        repository_id=repository.repository_id,
        provider="github",
        provider_build_id="run-1",
        status="waiting-for-approval",
        started_at=datetime(2026, 11, 2, 9, 0, tzinfo=timezone.utc),
    )
    first = Commit(repository_id=repository.repository_id, sha="aaa")
    second = Commit(repository_id=repository.repository_id, sha="bbb")
    pull_request = PullRequest(
        repository_id=repository.repository_id,
        provider_pull_request_id="pr-1",
    )
    session.add_all([build, first, second, pull_request])
    session.flush()
    session.add_all(
        [
            BuildCommit(build_id=build.build_id, commit_id=first.commit_id),
            BuildCommit(build_id=build.build_id, commit_id=second.commit_id),
            BuildPullRequest(build_id=build.build_id, pr_id=pull_request.pr_id),
        ]
    )
    session.flush()
    assert build.build_id != build.provider_build_id
    assert len(build.commit_links) == 2
    assert len(build.pull_request_links) == 1


def test_duplicate_build_commit_pair_is_rejected(session):
    repository = _repository(session)
    build = Build(repository_id=repository.repository_id)
    commit = Commit(repository_id=repository.repository_id, sha="aaa")
    session.add_all([build, commit])
    session.flush()
    session.add(BuildCommit(build_id=build.build_id, commit_id=commit.commit_id))
    session.flush()
    session.add(BuildCommit(build_id=build.build_id, commit_id=commit.commit_id))
    with pytest.raises(IntegrityError):
        session.flush()


def test_provider_build_id_is_unique_per_repository_and_provider(session):
    first = _repository(session)
    second = _repository(session)
    session.add(
        Build(
            repository_id=first.repository_id,
            provider="github",
            provider_build_id="run-1",
        )
    )
    session.add(
        Build(
            repository_id=second.repository_id,
            provider="github",
            provider_build_id="run-1",
        )
    )
    session.add(Build(repository_id=first.repository_id, provider="github"))
    session.add(Build(repository_id=first.repository_id, provider="github"))
    session.flush()
    session.add(
        Build(
            repository_id=first.repository_id,
            provider="gitlab",
            provider_build_id="run-1",
        )
    )
    session.flush()
    session.add(
        Build(
            repository_id=first.repository_id,
            provider="github",
            provider_build_id="run-1",
        )
    )
    with pytest.raises(IntegrityError):
        session.flush()


def test_provider_build_id_requires_a_provider_name(session):
    repository = _repository(session)
    session.add(
        Build(repository_id=repository.repository_id, provider=None, provider_build_id="run-1")
    )
    with pytest.raises(IntegrityError):
        session.flush()


def test_status_accepts_a_value_outside_any_example_list(session):
    repository = _repository(session)
    build = Build(repository_id=repository.repository_id, status="custom-vendor-state")
    session.add(build)
    session.flush()
    checks = [
        constraint
        for constraint in Build.__table__.constraints
        if isinstance(constraint, CheckConstraint)
    ]
    assert len(checks) == 1
    assert "status" not in str(checks[0].sqltext)
    assert build.status == "custom-vendor-state"


def test_build_cannot_link_a_commit_from_another_repository(session):
    first = _repository(session)
    second = _repository(session)
    build = Build(repository_id=first.repository_id)
    commit = Commit(repository_id=second.repository_id, sha="aaa")
    session.add_all([build, commit])
    session.flush()
    session.add(BuildCommit(build_id=build.build_id, commit_id=commit.commit_id))
    with pytest.raises(ValueError, match="same repository"):
        session.flush()


def test_build_cannot_link_a_pull_request_from_another_repository(session):
    first = _repository(session)
    second = _repository(session)
    build = Build(repository_id=first.repository_id)
    pull_request = PullRequest(
        repository_id=second.repository_id,
        provider_pull_request_id="pr-9",
    )
    session.add_all([build, pull_request])
    session.flush()
    session.add(BuildPullRequest(build_id=build.build_id, pr_id=pull_request.pr_id))
    with pytest.raises(ValueError, match="same repository"):
        session.flush()


def test_one_build_can_be_deployed_twice(session):
    repository = _repository(session)
    build = Build(repository_id=repository.repository_id, status="succeeded")
    commit = Commit(repository_id=repository.repository_id, sha="abc")
    session.add_all([build, commit])
    session.flush()
    finished = datetime(2026, 11, 2, 12, 0, tzinfo=timezone.utc)
    session.add_all(
        [
            Deployment(
                repository_id=repository.repository_id,
                build_id=build.build_id,
                commit_id=commit.commit_id,
                provider="github",
                provider_deployment_id="dep-1",
                environment_name="staging",
                status="succeeded",
                finished_at=finished,
            ),
            Deployment(
                repository_id=repository.repository_id,
                build_id=build.build_id,
                provider="github",
                provider_deployment_id="dep-2",
                environment_name="production",
                status="in_progress",
            ),
        ]
    )
    session.flush()
    assert len(build.deployments) == 2


def test_deployment_rejects_a_build_from_another_repository(session):
    first = _repository(session)
    second = _repository(session)
    build = Build(repository_id=first.repository_id)
    session.add(build)
    session.flush()
    session.add(Deployment(repository_id=second.repository_id, build_id=build.build_id))
    with pytest.raises(ValueError, match="same repository"):
        session.flush()


def test_deployment_allows_a_row_with_no_build_and_no_commit(session):
    repository = _repository(session)
    row = Deployment(
        repository_id=repository.repository_id,
        environment_name="production",
        status="pending",
    )
    session.add(row)
    session.flush()
    assert row.build_id is None
    assert row.commit_id is None


def test_naive_lifecycle_timestamp_is_rejected():
    with pytest.raises(ValueError):
        Build(started_at=datetime(2026, 11, 2, 9, 0))


def test_repository_delete_is_refused_while_a_build_exists(session):
    repository = _repository(session)
    session.add(Build(repository_id=repository.repository_id, status="running"))
    session.flush()
    session.delete(repository)
    with pytest.raises(IntegrityError):
        session.flush()


def test_team4_and_vendor_payload_columns_are_absent():
    absent = {
        "service_id",
        "incident_id",
        "rca_id",
        "workflow_run_id",
        "logs",
        "artifact_url",
    }
    for table_name in ("build", "deployment", "build_commit", "build_pull_request"):
        assert absent.isdisjoint(Base.metadata.tables[table_name].c.keys())
    assert "service" not in Base.metadata.tables
    assert "incident" not in Base.metadata.tables

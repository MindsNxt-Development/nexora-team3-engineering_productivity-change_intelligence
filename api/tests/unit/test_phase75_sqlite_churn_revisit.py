"""Phase 7.5 — SQLite-backed Code Churn and File Revisit Rate."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import select

from app.clients.github_client import GitHubClient
from app.core.config import Settings
from app.db.base import Base
from app.db.models import PullRequest, PullRequestFile, Repository
from app.db.models.sync import SyncCheckpoint, SyncEntityStatus
from app.db.session import get_engine, get_session_factory, init_db, shutdown_db
from app.schemas.repository import CatalogueRepository, UnifiedRepositoryCatalogue
from app.services.analytics_sqlite_provider import AnalyticsSqliteDataProvider
from app.services.catalogue_persistence_service import CataloguePersistenceService
from app.services.churn_revisit_service import ChurnRevisitService
from app.services.credential_store import CredentialStore, StoredGitHubConnection


def _settings(tmp_path: Path, **overrides: Any) -> Settings:
    values = {
        "credentials_encryption_key": Fernet.generate_key().decode(),
        "credentials_file_path": str(tmp_path / "github_connection.enc"),
        "workflow_registry_file_path": str(tmp_path / "deployment_workflow_registry.enc"),
        "database_file_path": str(tmp_path / "nexora.db"),
        "workflow_registry_use_database": False,
        "analytics_read_from_sqlite": True,
        "metrics_revisit_window_days": 30,
        "metrics_churn_max_prs": 50,
        "metrics_revisit_max_file_prs": 50,
        "github_api_transient_retries": 0,
    }
    values.update(overrides)
    return Settings(**values)


def _naive(stamp: datetime) -> datetime:
    return stamp.replace(tzinfo=None) if stamp.tzinfo else stamp


def _mark_entity(
    repo_id: int,
    full_name: str,
    entity: str,
    *,
    completeness: str = "complete",
    incomplete_cursor: bool = False,
) -> None:
    session = get_session_factory()()
    try:
        existing = session.scalar(
            select(SyncEntityStatus).where(
                SyncEntityStatus.repository_id == repo_id,
                SyncEntityStatus.entity_type == entity,
            )
        )
        if existing is None:
            session.add(
                SyncEntityStatus(
                    repository_id=repo_id,
                    entity_type=entity,
                    completeness=completeness,
                    last_success_at=datetime.now(timezone.utc),
                    last_attempt_at=datetime.now(timezone.utc),
                    rows_upserted=1,
                )
            )
        else:
            existing.completeness = completeness
        cp = session.scalar(
            select(SyncCheckpoint).where(
                SyncCheckpoint.scope_type == "repository",
                SyncCheckpoint.scope_key == full_name.lower(),
                SyncCheckpoint.entity_type == entity,
            )
        )
        cursor = {"incomplete": incomplete_cursor}
        if cp is None:
            session.add(
                SyncCheckpoint(
                    scope_type="repository",
                    scope_key=full_name.lower(),
                    entity_type=entity,
                    cursor_json=cursor,
                    watermark_at=datetime.now(timezone.utc),
                    updated_at=datetime.now(timezone.utc),
                )
            )
        else:
            cp.cursor_json = cursor
        session.commit()
    finally:
        session.close()


@pytest.fixture
def prepared(tmp_path: Path):
    settings = _settings(tmp_path)
    init_db(settings)
    Base.metadata.create_all(bind=get_engine())
    store = CredentialStore(settings)
    connection = store.add_connection(
        StoredGitHubConnection(
            organisation="acme",
            personal_access_token="github_pat_phase75_do_not_leak",
            account_login="octocat",
            membership_verified=True,
        )
    )
    owner, name = "acme", "widgets"
    full_name = f"{owner}/{name}"
    session = get_session_factory()()
    try:
        CataloguePersistenceService().persist_discovered_catalogue(
            session,
            UnifiedRepositoryCatalogue(
                repositories=[
                    CatalogueRepository(
                        id=7501,
                        name=name,
                        full_name=full_name,
                        owner_login=owner,
                        accessible_via=[connection.connection_id],
                        organisations=[owner],
                    )
                ],
                total_repositories=1,
            ),
            [connection],
        )
        session.commit()
        repo = session.scalar(select(Repository).where(Repository.full_name == full_name))
        assert repo is not None
        repo_id = repo.id
    finally:
        session.close()

    _mark_entity(repo_id, full_name, "pull_requests")
    _mark_entity(repo_id, full_name, "pull_request_files")

    # Lookback PR (same path) + in-window PR (revisit).
    session = get_session_factory()()
    try:
        lookback = PullRequest(
            repository_id=repo_id,
            number=10,
            title="Lookback",
            state="closed",
            draft=False,
            user_login="alice",
            created_at=_naive(datetime(2024, 5, 1, 10, 0, tzinfo=timezone.utc)),
            merged_at=_naive(datetime(2024, 5, 20, 12, 0, tzinfo=timezone.utc)),
            closed_at=_naive(datetime(2024, 5, 20, 12, 0, tzinfo=timezone.utc)),
            merged=True,
            additions=4,
            deletions=1,
            changed_files=1,
            detail_synced_at=datetime.now(timezone.utc),
            files_synced_at=datetime.now(timezone.utc),
            files_complete=True,
            reviews_complete=True,
            timeline_complete=True,
        )
        in_window = PullRequest(
            repository_id=repo_id,
            number=11,
            title="In window",
            state="closed",
            draft=False,
            user_login="bob",
            created_at=_naive(datetime(2024, 6, 1, 10, 0, tzinfo=timezone.utc)),
            merged_at=_naive(datetime(2024, 6, 5, 12, 0, tzinfo=timezone.utc)),
            closed_at=_naive(datetime(2024, 6, 5, 12, 0, tzinfo=timezone.utc)),
            merged=True,
            additions=10,
            deletions=2,
            changed_files=2,
            detail_synced_at=datetime.now(timezone.utc),
            files_synced_at=datetime.now(timezone.utc),
            files_complete=True,
            reviews_complete=True,
            timeline_complete=True,
        )
        session.add_all([lookback, in_window])
        session.flush()
        session.add(
            PullRequestFile(
                pull_request_id=lookback.id,
                filename="src/app.py",
                status="modified",
                additions=4,
                deletions=1,
                changes=5,
            )
        )
        session.add(
            PullRequestFile(
                pull_request_id=in_window.id,
                filename="src/app.py",
                status="modified",
                additions=8,
                deletions=1,
                changes=9,
            )
        )
        session.add(
            PullRequestFile(
                pull_request_id=in_window.id,
                filename="src/new.py",
                status="added",
                additions=2,
                deletions=0,
                changes=2,
            )
        )
        session.commit()
    finally:
        session.close()

    github = MagicMock(spec=GitHubClient)
    github.list_pull_requests = AsyncMock(
        side_effect=AssertionError("GitHub must not be called in SQLite churn mode")
    )
    github.get_pull_request = AsyncMock(
        side_effect=AssertionError("GitHub must not be called in SQLite churn mode")
    )
    github.list_pull_request_files = AsyncMock(
        side_effect=AssertionError("GitHub must not be called in SQLite churn mode")
    )
    provider = AnalyticsSqliteDataProvider(settings)
    service = ChurnRevisitService(github, settings, sqlite_provider=provider)
    try:
        yield {
            "service": service,
            "github": github,
            "provider": provider,
            "owner": owner,
            "name": name,
            "full_name": full_name,
            "repo_id": repo_id,
            "settings": settings,
        }
    finally:
        shutdown_db()


@pytest.mark.asyncio
async def test_sqlite_churn_and_revisit_happy_path(prepared) -> None:
    result = await prepared["service"].compute(
        prepared["owner"],
        prepared["name"],
        range_from=datetime(2024, 6, 1, tzinfo=timezone.utc),
        range_to=datetime(2024, 6, 8, tzinfo=timezone.utc),
    )
    prepared["github"].list_pull_requests.assert_not_called()
    prepared["github"].get_pull_request.assert_not_called()
    prepared["github"].list_pull_request_files.assert_not_called()

    churn = result.code_churn
    assert churn.available is True
    assert churn.value == pytest.approx(12.0)  # 10+2
    assert churn.eligible_pr_count == 1
    assert churn.measured_pr_count == 1
    assert churn.sample_complete is True
    assert result.requests_used == 0

    revisit = result.file_revisit_rate
    assert revisit.available is True
    assert revisit.unique_files_touched == 2  # app.py + new.py in window
    assert revisit.unique_files_revisited == 1  # app.py
    assert revisit.value == pytest.approx(50.0)
    assert revisit.sample_complete is True
    assert any("Phase 7.5" in w for w in result.warnings)


@pytest.mark.asyncio
async def test_sqlite_date_boundary_excludes_range_to(prepared) -> None:
    session = get_session_factory()()
    try:
        session.add(
            PullRequest(
                repository_id=prepared["repo_id"],
                number=99,
                title="On to boundary",
                state="closed",
                draft=False,
                merged_at=_naive(datetime(2024, 6, 8, 0, 0, tzinfo=timezone.utc)),
                closed_at=_naive(datetime(2024, 6, 8, 0, 0, tzinfo=timezone.utc)),
                additions=100,
                deletions=0,
                detail_synced_at=datetime.now(timezone.utc),
                files_complete=True,
                files_synced_at=datetime.now(timezone.utc),
            )
        )
        session.commit()
    finally:
        session.close()

    result = await prepared["service"].compute(
        prepared["owner"],
        prepared["name"],
        range_from=datetime(2024, 6, 1, tzinfo=timezone.utc),
        range_to=datetime(2024, 6, 8, tzinfo=timezone.utc),
    )
    assert result.code_churn.eligible_pr_count == 1
    assert result.code_churn.value == pytest.approx(12.0)


@pytest.mark.asyncio
async def test_sqlite_incomplete_pr_sync(prepared) -> None:
    _mark_entity(
        prepared["repo_id"],
        prepared["full_name"],
        "pull_requests",
        completeness="partial",
        incomplete_cursor=True,
    )
    result = await prepared["service"].compute(
        prepared["owner"],
        prepared["name"],
        range_from=datetime(2024, 6, 1, tzinfo=timezone.utc),
        range_to=datetime(2024, 6, 8, tzinfo=timezone.utc),
    )
    assert result.code_churn.available is False
    assert result.code_churn.sample_complete is False
    assert result.file_revisit_rate.sample_complete is False


@pytest.mark.asyncio
async def test_sqlite_incomplete_files_affects_revisit_not_churn_alone(prepared) -> None:
    _mark_entity(
        prepared["repo_id"],
        prepared["full_name"],
        "pull_request_files",
        completeness="partial",
        incomplete_cursor=True,
    )
    session = get_session_factory()()
    try:
        for pr in session.scalars(select(PullRequest)).all():
            pr.files_complete = False
        session.commit()
    finally:
        session.close()

    result = await prepared["service"].compute(
        prepared["owner"],
        prepared["name"],
        range_from=datetime(2024, 6, 1, tzinfo=timezone.utc),
        range_to=datetime(2024, 6, 8, tzinfo=timezone.utc),
    )
    # Churn uses PR detail sizes; still complete if PR sync complete.
    assert result.code_churn.available is True
    assert result.code_churn.sample_complete is True
    assert result.file_revisit_rate.sample_complete is False


@pytest.mark.asyncio
async def test_sqlite_empty_complete_vs_missing_catalogue(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    init_db(settings)
    Base.metadata.create_all(bind=get_engine())
    github = MagicMock(spec=GitHubClient)
    github.list_pull_requests = AsyncMock(
        side_effect=AssertionError("no github")
    )
    service = ChurnRevisitService(
        github, settings, sqlite_provider=AnalyticsSqliteDataProvider(settings)
    )
    try:
        result = await service.compute(
            "missing",
            "repo",
            range_from=datetime(2024, 6, 1, tzinfo=timezone.utc),
            range_to=datetime(2024, 6, 8, tzinfo=timezone.utc),
        )
        assert result.code_churn.available is False
        assert result.code_churn.sample_complete is False
        github.list_pull_requests.assert_not_called()
    finally:
        shutdown_db()


@pytest.mark.asyncio
async def test_sqlite_empty_repo_with_complete_sync(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    init_db(settings)
    Base.metadata.create_all(bind=get_engine())
    store = CredentialStore(settings)
    connection = store.add_connection(
        StoredGitHubConnection(
            organisation="acme",
            personal_access_token="github_pat_phase75_empty",
            account_login="octocat",
            membership_verified=True,
        )
    )
    owner, name = "acme", "empty"
    full_name = f"{owner}/{name}"
    session = get_session_factory()()
    try:
        CataloguePersistenceService().persist_discovered_catalogue(
            session,
            UnifiedRepositoryCatalogue(
                repositories=[
                    CatalogueRepository(
                        id=7502,
                        name=name,
                        full_name=full_name,
                        owner_login=owner,
                        accessible_via=[connection.connection_id],
                        organisations=[owner],
                    )
                ],
                total_repositories=1,
            ),
            [connection],
        )
        session.commit()
        repo = session.scalar(select(Repository).where(Repository.full_name == full_name))
        assert repo is not None
        repo_id = repo.id
    finally:
        session.close()
    _mark_entity(repo_id, full_name, "pull_requests")
    _mark_entity(repo_id, full_name, "pull_request_files")

    github = MagicMock(spec=GitHubClient)
    github.list_pull_requests = AsyncMock(
        side_effect=AssertionError("no github")
    )
    service = ChurnRevisitService(
        github, settings, sqlite_provider=AnalyticsSqliteDataProvider(settings)
    )
    try:
        result = await service.compute(
            owner,
            name,
            range_from=datetime(2024, 6, 1, tzinfo=timezone.utc),
            range_to=datetime(2024, 6, 8, tzinfo=timezone.utc),
        )
        assert result.code_churn.available is True
        assert result.code_churn.value == 0.0
        assert result.code_churn.sample_complete is True
        assert result.file_revisit_rate.available is True
        assert result.file_revisit_rate.unique_files_touched == 0
    finally:
        shutdown_db()


@pytest.mark.asyncio
async def test_flag_off_still_calls_github(tmp_path: Path) -> None:
    settings = _settings(tmp_path, analytics_read_from_sqlite=False)
    github = MagicMock(spec=GitHubClient)
    github.list_pull_requests = AsyncMock(return_value=([], False))
    github.ensure_http_ready = MagicMock()
    service = ChurnRevisitService(github, settings)
    result = await service.compute(
        "acme",
        "widgets",
        range_from=datetime(2024, 6, 1, tzinfo=timezone.utc),
        range_to=datetime(2024, 6, 8, tzinfo=timezone.utc),
    )
    assert github.list_pull_requests.await_count >= 1
    assert result.code_churn.available is True
    assert result.code_churn.value == 0.0


@pytest.mark.asyncio
async def test_provider_org_filter(prepared) -> None:
    repos = prepared["provider"].list_repositories_for_organisation("acme")
    assert any(r.full_name == prepared["full_name"] for r in repos)

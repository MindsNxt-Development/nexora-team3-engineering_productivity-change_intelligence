"""Phase 5 — pull request graph SQLite synchronisation tests."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import pytest
from alembic import command
from alembic.config import Config
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, inspect, select, text

from app.core.config import Settings
from app.core.exceptions import GitHubAuthError, GitHubRateLimitError
from app.db.base import Base
from app.db.models import (
    GitHubConnectionMeta,
    PullRequest,
    PullRequestFile,
    PullRequestReview,
    PullRequestTimelineEvent,
    Repository,
    RepositoryConnection,
)
from app.db.models.sync import SyncCheckpoint, SyncEntityStatus, SyncJob
from app.db.session import get_engine, get_session_factory, init_db, shutdown_db
from app.dependencies import settings_dependency
from app.main import app
from app.schemas.repository import CatalogueRepository, UnifiedRepositoryCatalogue
from app.services.catalogue_persistence_service import CataloguePersistenceService
from app.services.credential_store import CredentialStore, StoredGitHubConnection
from app.services.github_integration_service import GitHubIntegrationService
from app.services.pr_graph_sync_service import PullRequestGraphSyncService


def _settings(tmp_path: Path, **overrides: Any) -> Settings:
    values = {
        "credentials_encryption_key": Fernet.generate_key().decode(),
        "credentials_file_path": str(tmp_path / "github_connection.enc"),
        "workflow_registry_file_path": str(tmp_path / "deployment_workflow_registry.enc"),
        "database_file_path": str(tmp_path / "nexora.db"),
        "workflow_registry_use_database": False,
        "sync_pull_requests_initial_days": 180,
        "sync_pull_requests_overlap_days": 2,
        "sync_pull_requests_max_pages": 3,
        "sync_pull_requests_per_page": 2,
        "sync_pull_request_reviews_max_pages": 3,
        "sync_pull_request_files_max_pages": 3,
        "sync_pull_request_timeline_max_pages": 3,
        "sync_pull_request_child_per_page": 2,
    }
    values.update(overrides)
    return Settings(**values)


def _iso(days_ago: float = 0) -> str:
    stamp = datetime.now(timezone.utc) - timedelta(days=days_ago)
    return stamp.replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _raw_pr(
    *,
    number: int,
    state: str = "open",
    draft: bool = False,
    updated_days_ago: float = 1,
    title: str | None = None,
    merged_at: str | None = None,
    closed_at: str | None = None,
) -> dict[str, Any]:
    updated = _iso(updated_days_ago)
    created = _iso(updated_days_ago + 2)
    return {
        "number": number,
        "title": title or f"PR {number}",
        "body": f"Body for {number}",
        "state": state,
        "draft": draft,
        "user": {"login": "octocat", "avatar_url": "https://example.com/a.png"},
        "html_url": f"https://github.com/acme/demo/pull/{number}",
        "created_at": created,
        "updated_at": updated,
        "closed_at": closed_at,
        "merged_at": merged_at,
        "base": {"ref": "main", "sha": "b" * 40},
        "head": {"ref": f"feature/{number}", "sha": "a" * 40},
    }


def _raw_detail(number: int, **overrides: Any) -> dict[str, Any]:
    payload = _raw_pr(number=number)
    payload.update(
        {
            "merged": False,
            "mergeable": True,
            "comments": 1,
            "review_comments": 2,
            "commits": 3,
            "additions": 10,
            "deletions": 4,
            "changed_files": 2,
        }
    )
    payload.update(overrides)
    return payload


def _raw_review(review_id: int, *, login: str = "reviewer") -> dict[str, Any]:
    return {
        "id": review_id,
        "user": {"login": login, "avatar_url": "https://example.com/r.png"},
        "state": "APPROVED",
        "body": "LGTM",
        "submitted_at": _iso(0.5),
        "commit_id": "c" * 40,
        "html_url": f"https://github.com/acme/demo/pull/1#pullrequestreview-{review_id}",
    }


def _raw_file(filename: str, *, patch: str = "@@ -1 +1 @@\n-a\n+b") -> dict[str, Any]:
    return {
        "filename": filename,
        "status": "modified",
        "additions": 1,
        "deletions": 1,
        "changes": 2,
        "previous_filename": None,
        "patch": patch,
        "blob_url": "https://example.com/blob",
        "raw_url": "https://example.com/raw",
        "contents_url": "https://example.com/contents",
    }


def _raw_timeline(
    event: str,
    *,
    event_id: int,
    created_days_ago: float = 0.2,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "id": event_id,
        "node_id": f"TL_{event_id}",
        "event": event,
        "created_at": _iso(created_days_ago),
        "actor": {"login": "octocat"},
    }
    if event in {"review_requested", "review_request_removed"}:
        payload["requested_reviewer"] = {"login": "reviewer"}
    return payload


@pytest.fixture
def prepared(tmp_path: Path):
    settings = _settings(tmp_path)
    init_db(settings)
    Base.metadata.create_all(bind=get_engine())

    store = CredentialStore(settings)
    connection = store.add_connection(
        StoredGitHubConnection(
            organisation="acme",
            personal_access_token="github_pat_pr_sync_one_do_not_leak",
            account_login="octocat",
            membership_verified=True,
        )
    )
    persistence = CataloguePersistenceService()
    session = get_session_factory()()
    try:
        persistence.persist_discovered_catalogue(
            session,
            UnifiedRepositoryCatalogue(
                repositories=[
                    CatalogueRepository(
                        id=2001,
                        name="demo",
                        full_name="acme/demo",
                        owner_login="acme",
                        accessible_via=[connection.connection_id],
                        organisations=["acme"],
                    )
                ],
                total_repositories=1,
            ),
            [connection],
        )
        session.commit()
    finally:
        session.close()

    integration = GitHubIntegrationService(settings, store)
    service = PullRequestGraphSyncService(settings, integration)
    try:
        yield settings, service, connection.connection_id
    finally:
        shutdown_db()


def _install_happy_path(
    mp: pytest.MonkeyPatch,
    *,
    open_prs: list[dict[str, Any]] | None = None,
    closed_prs: list[dict[str, Any]] | None = None,
    reviews: list[dict[str, Any]] | None = None,
    files: list[dict[str, Any]] | None = None,
    timeline: list[dict[str, Any]] | None = None,
    detail_overrides: dict[int, dict[str, Any]] | None = None,
) -> None:
    open_prs = open_prs if open_prs is not None else [_raw_pr(number=1)]
    closed_prs = closed_prs if closed_prs is not None else []
    reviews = reviews if reviews is not None else [_raw_review(501)]
    files = files if files is not None else [_raw_file("src/app.py")]
    timeline = (
        timeline
        if timeline is not None
        else [
            _raw_timeline("ready_for_review", event_id=11),
            _raw_timeline("commented", event_id=12),  # filtered out
            _raw_timeline("review_requested", event_id=13),
        ]
    )
    detail_overrides = detail_overrides or {}

    async def list_prs(owner, repo, **kwargs):
        state = kwargs.get("state", "open")
        page = kwargs.get("page", 1)
        if page > 1:
            return [], False
        if state == "open":
            return open_prs, False
        if state == "closed":
            return closed_prs, False
        return open_prs + closed_prs, False

    async def get_pr(owner, repo, pull_number):
        if pull_number in detail_overrides:
            return detail_overrides[pull_number]
        return _raw_detail(pull_number)

    async def list_reviews(owner, repo, pull_number, **kwargs):
        page = kwargs.get("page", 1)
        if page > 1:
            return [], False
        return reviews, False

    async def list_files(owner, repo, pull_number, **kwargs):
        page = kwargs.get("page", 1)
        if page > 1:
            return [], False
        return files, False

    async def list_timeline(owner, repo, issue_number, **kwargs):
        page = kwargs.get("page", 1)
        if page > 1:
            return [], False
        return timeline, False

    mp.setattr(
        "app.clients.github_client.GitHubClient.list_pull_requests",
        AsyncMock(side_effect=list_prs),
    )
    mp.setattr(
        "app.clients.github_client.GitHubClient.get_pull_request",
        AsyncMock(side_effect=get_pr),
    )
    mp.setattr(
        "app.clients.github_client.GitHubClient.list_pull_request_reviews",
        AsyncMock(side_effect=list_reviews),
    )
    mp.setattr(
        "app.clients.github_client.GitHubClient.list_pull_request_files",
        AsyncMock(side_effect=list_files),
    )
    mp.setattr(
        "app.clients.github_client.GitHubClient.list_issue_timeline",
        AsyncMock(side_effect=list_timeline),
    )


@pytest.mark.asyncio
async def test_pr_upsert_identity_and_children(prepared) -> None:
    _settings_obj, service, _connection_id = prepared
    with pytest.MonkeyPatch.context() as mp:
        _install_happy_path(
            mp,
            open_prs=[_raw_pr(number=7)],
            closed_prs=[],
            reviews=[_raw_review(701), _raw_review(701)],  # duplicate in page
            files=[_raw_file("a.py", patch="SECRET_PATCH"), _raw_file("b.py")],
            timeline=[
                _raw_timeline("ready_for_review", event_id=21),
                _raw_timeline("labeled", event_id=22),
                _raw_timeline("convert_to_draft", event_id=23),
                _raw_timeline("reopened", event_id=24),
                _raw_timeline("review_requested", event_id=25),
                _raw_timeline("review_request_removed", event_id=26),
            ],
        )
        result = await service.sync_pull_request_graph(mode="initial")

    assert result.status == "succeeded"
    assert result.entity_type == "pull_requests"
    assert result.collection_scope == "all_mapped_repositories"
    session = get_session_factory()()
    try:
        assert session.scalar(select(func.count()).select_from(PullRequest)) == 1
        pr = session.scalar(select(PullRequest).where(PullRequest.number == 7))
        assert pr is not None
        assert pr.title == "PR 7"
        assert pr.additions == 10
        assert pr.reviews_complete is True
        assert pr.files_complete is True
        assert pr.timeline_complete is True
        assert session.scalar(select(func.count()).select_from(PullRequestReview)) == 1
        review = session.scalar(select(PullRequestReview))
        assert review is not None
        assert review.github_review_id == 701
        assert review.user_login == "reviewer"
        assert review.state == "APPROVED"
        assert review.commit_id == "c" * 40
        files = list(session.scalars(select(PullRequestFile)).all())
        assert {item.filename for item in files} == {"a.py", "b.py"}
        assert not any(hasattr(item, "patch") and getattr(item, "patch", None) for item in files)
        # Ensure ORM model has no patch column.
        assert not hasattr(PullRequestFile, "patch")
        events = list(session.scalars(select(PullRequestTimelineEvent)).all())
        assert {item.event for item in events} == {
            "ready_for_review",
            "convert_to_draft",
            "reopened",
            "review_requested",
            "review_request_removed",
        }
        assert all(item.event_key for item in events)
    finally:
        session.close()


@pytest.mark.asyncio
async def test_open_and_closed_history_and_180_day_window(prepared) -> None:
    _settings_obj, service, _connection_id = prepared
    open_prs = [_raw_pr(number=1, state="open", updated_days_ago=200)]
    closed_in = [
        _raw_pr(
            number=2,
            state="closed",
            updated_days_ago=10,
            closed_at=_iso(10),
            merged_at=_iso(10),
        )
    ]
    closed_out = [
        _raw_pr(
            number=3,
            state="closed",
            updated_days_ago=250,
            closed_at=_iso(250),
        )
    ]

    with pytest.MonkeyPatch.context() as mp:
        _install_happy_path(
            mp,
            open_prs=open_prs,
            closed_prs=closed_in + closed_out,
        )
        result = await service.sync_pull_request_graph(mode="initial")

    assert result.repository_results
    assert result.repository_results[0].range_from is not None
    span = (
        result.repository_results[0].range_to - result.repository_results[0].range_from
    ).days
    assert 178 <= span <= 181

    session = get_session_factory()()
    try:
        numbers = set(session.scalars(select(PullRequest.number)).all())
        # Open PR included even if older than 180d; closed outside window skipped.
        assert 1 in numbers
        assert 2 in numbers
        assert 3 not in numbers
    finally:
        session.close()


@pytest.mark.asyncio
async def test_incremental_updated_time_and_checkpoint(prepared) -> None:
    _settings_obj, service, _connection_id = prepared
    with pytest.MonkeyPatch.context() as mp:
        _install_happy_path(mp, open_prs=[_raw_pr(number=1, updated_days_ago=1)])
        first = await service.sync_pull_request_graph(mode="initial")
    assert first.repository_results[0].watermark_advanced is True

    session = get_session_factory()()
    try:
        watermark = session.scalar(
            select(SyncCheckpoint).where(SyncCheckpoint.entity_type == "pull_requests")
        ).watermark_at
    finally:
        session.close()

    with pytest.MonkeyPatch.context() as mp:
        updated = _raw_pr(number=1, title="Updated title", updated_days_ago=0)
        _install_happy_path(
            mp,
            open_prs=[updated],
            closed_prs=[],
            detail_overrides={
                1: _raw_detail(1, title="Updated title", updated_at=updated["updated_at"]),
            },
        )
        second = await service.sync_pull_request_graph(mode="incremental")

    assert second.records_updated >= 1 or second.records_fetched >= 1
    session = get_session_factory()()
    try:
        pr = session.scalar(select(PullRequest).where(PullRequest.number == 1))
        assert pr is not None
        assert pr.title == "Updated title"
        new_watermark = session.scalar(
            select(SyncCheckpoint).where(SyncCheckpoint.entity_type == "pull_requests")
        ).watermark_at
        assert new_watermark is not None
        if watermark.tzinfo is None:
            watermark = watermark.replace(tzinfo=timezone.utc)
        if new_watermark.tzinfo is None:
            new_watermark = new_watermark.replace(tzinfo=timezone.utc)
        assert new_watermark >= watermark
    finally:
        session.close()


@pytest.mark.asyncio
async def test_review_and_pr_list_pagination(prepared) -> None:
    settings, service, _connection_id = prepared
    # per_page=2, max_pages=3 from fixture settings.
    open_page1 = [_raw_pr(number=1), _raw_pr(number=2)]
    open_page2 = [_raw_pr(number=3), _raw_pr(number=4)]
    reviews_page1 = [_raw_review(1), _raw_review(2)]
    reviews_page2 = [_raw_review(3)]

    async def list_prs(owner, repo, **kwargs):
        state = kwargs.get("state", "open")
        page = kwargs.get("page", 1)
        if state != "open":
            return [], False
        if page == 1:
            return open_page1, True
        if page == 2:
            return open_page2, False
        return [], False

    async def list_reviews(owner, repo, pull_number, **kwargs):
        page = kwargs.get("page", 1)
        if pull_number != 1:
            return [], False
        if page == 1:
            return reviews_page1, True
        if page == 2:
            return reviews_page2, False
        return [], False

    with pytest.MonkeyPatch.context() as mp:
        _install_happy_path(mp)
        mp.setattr(
            "app.clients.github_client.GitHubClient.list_pull_requests",
            AsyncMock(side_effect=list_prs),
        )
        mp.setattr(
            "app.clients.github_client.GitHubClient.list_pull_request_reviews",
            AsyncMock(side_effect=list_reviews),
        )
        result = await service.sync_pull_request_graph(mode="initial")

    assert result.records_fetched == 4
    session = get_session_factory()()
    try:
        assert session.scalar(select(func.count()).select_from(PullRequest)) == 4
        assert session.scalar(select(func.count()).select_from(PullRequestReview)) == 3
    finally:
        session.close()
    assert settings.sync_pull_requests_per_page == 2


@pytest.mark.asyncio
async def test_child_completeness_and_partial_recovery(prepared) -> None:
    _settings_obj, service, _connection_id = prepared

    async def list_reviews_truncated(owner, repo, pull_number, **kwargs):
        page = kwargs.get("page", 1)
        if page < 3:
            return [_raw_review(1000 + page)], True
        return [_raw_review(1003)], True  # still has_next at max page → truncated

    with pytest.MonkeyPatch.context() as mp:
        _install_happy_path(mp, open_prs=[_raw_pr(number=9)])
        mp.setattr(
            "app.clients.github_client.GitHubClient.list_pull_request_reviews",
            AsyncMock(side_effect=list_reviews_truncated),
        )
        result = await service.sync_pull_request_graph(mode="initial")

    assert result.status == "partial"
    session = get_session_factory()()
    try:
        pr = session.scalar(select(PullRequest).where(PullRequest.number == 9))
        assert pr is not None
        assert pr.reviews_complete is False
        assert pr.files_complete is True
        checkpoint = session.scalar(
            select(SyncCheckpoint).where(SyncCheckpoint.entity_type == "pull_requests")
        )
        assert checkpoint.watermark_at is None or (
            checkpoint.cursor_json or {}
        ).get("incomplete") is True
        assert result.repository_results[0].watermark_advanced is False
        review_status = session.scalar(
            select(SyncEntityStatus).where(
                SyncEntityStatus.entity_type == "pull_request_reviews"
            )
        )
        assert review_status is not None
        assert review_status.completeness == "partial"
        preserved_count = session.scalar(select(func.count()).select_from(PullRequestReview))
    finally:
        session.close()

    # Recovery: complete reviews on next sync without wiping PR.
    with pytest.MonkeyPatch.context() as mp:
        _install_happy_path(
            mp,
            open_prs=[_raw_pr(number=9)],
            reviews=[_raw_review(2001), _raw_review(2002)],
        )
        recovered = await service.sync_pull_request_graph(mode="incremental")

    assert recovered.status == "succeeded"
    session = get_session_factory()()
    try:
        pr = session.scalar(select(PullRequest).where(PullRequest.number == 9))
        assert pr is not None
        assert pr.reviews_complete is True
        assert session.scalar(select(func.count()).select_from(PullRequest)) == 1
        assert session.scalar(select(func.count()).select_from(PullRequestReview)) == 2
        assert preserved_count >= 1
    finally:
        session.close()


@pytest.mark.asyncio
async def test_rate_limit_preserves_data_and_watermark(prepared) -> None:
    _settings_obj, service, _connection_id = prepared
    with pytest.MonkeyPatch.context() as mp:
        _install_happy_path(mp, open_prs=[_raw_pr(number=5)])
        await service.sync_pull_request_graph(mode="initial")

    session = get_session_factory()()
    try:
        watermark = session.scalar(
            select(SyncCheckpoint).where(SyncCheckpoint.entity_type == "pull_requests")
        ).watermark_at
        assert session.scalar(select(func.count()).select_from(PullRequest)) == 1
    finally:
        session.close()

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(
            "app.clients.github_client.GitHubClient.list_pull_requests",
            AsyncMock(side_effect=GitHubRateLimitError("rate limited", retry_after=60)),
        )
        result = await service.sync_pull_request_graph(mode="incremental")

    assert result.status in {"failed", "partial"}
    session = get_session_factory()()
    try:
        assert session.scalar(select(func.count()).select_from(PullRequest)) == 1
        checkpoint = session.scalar(
            select(SyncCheckpoint).where(SyncCheckpoint.entity_type == "pull_requests")
        )
        assert checkpoint.watermark_at == watermark
        assert (checkpoint.cursor_json or {}).get("incomplete") is True
    finally:
        session.close()


@pytest.mark.asyncio
async def test_multi_pat_failover_without_duplicate_repo_work(prepared) -> None:
    settings, service, connection_a = prepared
    store = CredentialStore(settings)
    connection_b = store.add_connection(
        StoredGitHubConnection(
            organisation="acme",
            personal_access_token="github_pat_pr_sync_two_do_not_leak",
            account_login="hubot",
            membership_verified=True,
        )
    )
    session = get_session_factory()()
    try:
        repo = session.scalar(select(Repository))
        assert repo is not None
        if session.get(GitHubConnectionMeta, connection_b.connection_id) is None:
            session.add(
                GitHubConnectionMeta(
                    connection_id=connection_b.connection_id,
                    organisation="acme",
                    status="connected",
                )
            )
        session.add(
            RepositoryConnection(
                repository_id=repo.id,
                connection_id=connection_b.connection_id,
            )
        )
        session.commit()
    finally:
        session.close()

    calls: list[str] = []
    first_connection_id: str | None = None
    original_build = service._integration.build_client_for

    def tracking_build(connection_id: str):
        nonlocal first_connection_id
        calls.append(connection_id)
        client = original_build(connection_id)
        if first_connection_id is None:
            first_connection_id = connection_id
        if connection_id == first_connection_id:
            client.list_pull_requests = AsyncMock(
                side_effect=GitHubAuthError("bad token")
            )
        else:

            async def list_prs(*_a, **kwargs):
                if kwargs.get("state", "open") == "open":
                    return [_raw_pr(number=42)], False
                return [], False

            async def get_pr(*_a, **_k):
                return _raw_detail(42)

            async def empty_page(*_a, **_k):
                return [], False

            client.list_pull_requests = AsyncMock(side_effect=list_prs)
            client.get_pull_request = AsyncMock(side_effect=get_pr)
            client.list_pull_request_reviews = AsyncMock(side_effect=empty_page)
            client.list_pull_request_files = AsyncMock(side_effect=empty_page)
            client.list_issue_timeline = AsyncMock(side_effect=empty_page)
        return client

    service._integration.build_client_for = tracking_build  # type: ignore[method-assign]
    result = await service.sync_pull_request_graph(mode="initial")
    assert len(calls) >= 2
    assert result.repositories_selected == 1
    assert result.repository_results[0].connection_id != first_connection_id
    session = get_session_factory()()
    try:
        assert session.scalar(select(func.count()).select_from(PullRequest)) == 1
        # Access mappings preserved for both PATs.
        links = session.scalars(select(RepositoryConnection)).all()
        assert {link.connection_id for link in links} >= {
            connection_a,
            connection_b.connection_id,
        }
    finally:
        session.close()


@pytest.mark.asyncio
async def test_duplicate_prevention_same_repo_number(prepared) -> None:
    _settings_obj, service, _connection_id = prepared
    with pytest.MonkeyPatch.context() as mp:
        _install_happy_path(
            mp,
            open_prs=[_raw_pr(number=3), _raw_pr(number=3)],
        )
        await service.sync_pull_request_graph(mode="initial")
        await service.sync_pull_request_graph(mode="incremental")

    session = get_session_factory()()
    try:
        assert session.scalar(select(func.count()).select_from(PullRequest)) == 1
        jobs = session.scalars(select(SyncJob).where(SyncJob.job_type == "pull_requests_sync")).all()
        assert len(jobs) >= 2
    finally:
        session.close()


def test_alembic_phase5_upgrade_downgrade(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    settings = _settings(tmp_path)
    monkeypatch.setattr("app.core.config.get_settings", lambda: settings)
    api_root = Path(__file__).resolve().parents[2]
    config = Config(str(api_root / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", settings.database_url)
    command.upgrade(config, "head")
    engine = create_engine(settings.database_url)
    tables = set(inspect(engine).get_table_names())
    assert "pull_requests" in tables
    assert "pull_request_reviews" in tables
    assert "pull_request_files" in tables
    assert "pull_request_timeline_events" in tables
    assert "workflow_runs" in tables

    command.downgrade(config, "20261116_0004")
    tables = set(inspect(engine).get_table_names())
    assert "pull_requests" not in tables
    assert "pull_request_reviews" not in tables
    assert "workflow_runs" in tables
    with engine.connect() as conn:
        assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == (
            "20261116_0004"
        )
    command.upgrade(config, "head")


def test_manual_sync_endpoint_exists(prepared, monkeypatch: pytest.MonkeyPatch) -> None:
    settings, service, _connection_id = prepared

    async def empty(*_a, **_k):
        return [], False

    async def detail(*_a, **_k):
        return _raw_detail(1)

    monkeypatch.setattr(
        "app.clients.github_client.GitHubClient.list_pull_requests",
        AsyncMock(side_effect=empty),
    )
    monkeypatch.setattr(
        "app.clients.github_client.GitHubClient.get_pull_request",
        AsyncMock(side_effect=detail),
    )
    monkeypatch.setattr("app.core.config.get_settings", lambda: settings)
    monkeypatch.setattr("app.main.get_settings", lambda: settings)
    app.dependency_overrides[settings_dependency] = lambda: settings
    from app.dependencies import pr_graph_sync_service

    app.dependency_overrides[pr_graph_sync_service] = lambda: service
    with TestClient(app) as client:
        response = client.post("/api/v1/sync/pull-requests?mode=initial")
    app.dependency_overrides.clear()
    assert response.status_code == 200
    body = response.json()
    assert body["entity_type"] == "pull_requests"
    assert body["collection_scope"] == "all_mapped_repositories"
    assert "job_id" in body
    assert "reviews_fetched" in body

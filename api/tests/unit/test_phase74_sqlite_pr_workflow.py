"""Phase 7.4 — SQLite-backed PR workflow analytics (eight migrated metrics)."""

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
from app.db.models import (
    PullRequest,
    PullRequestReview,
    PullRequestTimelineEvent,
    Repository,
)
from app.db.models.sync import SyncCheckpoint, SyncEntityStatus
from app.db.session import get_engine, get_session_factory, init_db, shutdown_db
from app.schemas.repository import CatalogueRepository, UnifiedRepositoryCatalogue
from app.services.analytics_service import AnalyticsService
from app.services.analytics_sqlite_provider import AnalyticsSqliteDataProvider
from app.services.catalogue_persistence_service import CataloguePersistenceService
from app.services.credential_store import CredentialStore, StoredGitHubConnection
from app.services.workflow_registry_store import WorkflowRegistryStore


def _settings(tmp_path: Path, **overrides: Any) -> Settings:
    values = {
        "credentials_encryption_key": Fernet.generate_key().decode(),
        "credentials_file_path": str(tmp_path / "github_connection.enc"),
        "workflow_registry_file_path": str(tmp_path / "deployment_workflow_registry.enc"),
        "database_file_path": str(tmp_path / "nexora.db"),
        "workflow_registry_use_database": False,
        "analytics_read_from_sqlite": True,
        "analytics_sqlite_parity_compare": False,
        "analytics_max_timeline_prs": 50,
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
            existing.last_attempt_at = datetime.now(timezone.utc)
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
            cp.updated_at = datetime.now(timezone.utc)
        session.commit()
    finally:
        session.close()


def _mark_all_complete(repo_id: int, full_name: str) -> None:
    for entity in (
        "pull_requests",
        "pull_request_reviews",
        "pull_request_files",
        "pull_request_timeline_events",
    ):
        _mark_entity(repo_id, full_name, entity)


@pytest.fixture
def prepared(tmp_path: Path):
    settings = _settings(tmp_path)
    init_db(settings)
    Base.metadata.create_all(bind=get_engine())
    store = CredentialStore(settings)
    connection = store.add_connection(
        StoredGitHubConnection(
            organisation="acme-org",
            personal_access_token="github_pat_phase74_do_not_leak",
            account_login="octocat",
            membership_verified=True,
        )
    )
    WorkflowRegistryStore(settings)  # ensure path exists
    owner, name = "acme-org", "alpha"
    full_name = f"{owner}/{name}"
    session = get_session_factory()()
    try:
        CataloguePersistenceService().persist_discovered_catalogue(
            session,
            UnifiedRepositoryCatalogue(
                repositories=[
                    CatalogueRepository(
                        id=7401,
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

    _mark_all_complete(repo_id, full_name)

    # Open PRs (one draft, one ready) + merged in window.
    session = get_session_factory()()
    try:
        open_ready = PullRequest(
            repository_id=repo_id,
            number=1,
            title="Open ready",
            state="open",
            draft=False,
            user_login="alice",
            created_at=_naive(datetime(2024, 5, 20, 10, 0, tzinfo=timezone.utc)),
            updated_at=_naive(datetime(2024, 6, 1, 10, 0, tzinfo=timezone.utc)),
            html_url=f"https://github.com/{full_name}/pull/1",
            base_ref="main",
            head_ref="feat/1",
            reviews_complete=True,
            files_complete=True,
            timeline_complete=True,
            timeline_synced_at=datetime.now(timezone.utc),
            reviews_synced_at=datetime.now(timezone.utc),
            detail_synced_at=datetime.now(timezone.utc),
            additions=5,
            deletions=1,
            changed_files=2,
        )
        open_draft = PullRequest(
            repository_id=repo_id,
            number=2,
            title="Open draft",
            state="open",
            draft=True,
            user_login="bob",
            created_at=_naive(datetime(2024, 5, 28, 10, 0, tzinfo=timezone.utc)),
            updated_at=_naive(datetime(2024, 6, 2, 10, 0, tzinfo=timezone.utc)),
            reviews_complete=True,
            files_complete=True,
            timeline_complete=True,
            timeline_synced_at=datetime.now(timezone.utc),
            additions=1,
            deletions=0,
            changed_files=1,
        )
        merged = PullRequest(
            repository_id=repo_id,
            number=3,
            title="Merged",
            state="closed",
            draft=False,
            user_login="alice",
            created_at=_naive(datetime(2024, 6, 1, 8, 0, tzinfo=timezone.utc)),
            updated_at=_naive(datetime(2024, 6, 5, 12, 0, tzinfo=timezone.utc)),
            closed_at=_naive(datetime(2024, 6, 5, 12, 0, tzinfo=timezone.utc)),
            merged_at=_naive(datetime(2024, 6, 5, 12, 0, tzinfo=timezone.utc)),
            merged=True,
            reviews_complete=True,
            files_complete=True,
            timeline_complete=True,
            timeline_synced_at=datetime.now(timezone.utc),
            reviews_synced_at=datetime.now(timezone.utc),
            detail_synced_at=datetime.now(timezone.utc),
            additions=10,
            deletions=2,
            changed_files=3,
            commits_count=2,
        )
        session.add_all([open_ready, open_draft, merged])
        session.flush()

        session.add(
            PullRequestReview(
                github_review_id=9001,
                pull_request_id=merged.id,
                user_login="reviewer",
                state="APPROVED",
                submitted_at=_naive(datetime(2024, 6, 2, 12, 0, tzinfo=timezone.utc)),
            )
        )
        session.add(
            PullRequestReview(
                github_review_id=9002,
                pull_request_id=merged.id,
                user_login="alice",  # self-review — excluded by formula
                state="COMMENTED",
                submitted_at=_naive(datetime(2024, 6, 2, 11, 0, tzinfo=timezone.utc)),
            )
        )
        session.add(
            PullRequestTimelineEvent(
                pull_request_id=merged.id,
                event_key=f"{merged.id}:ready:1",
                event="ready_for_review",
                created_at=_naive(datetime(2024, 6, 1, 10, 0, tzinfo=timezone.utc)),
                actor_login="alice",
            )
        )
        session.add(
            PullRequestTimelineEvent(
                pull_request_id=merged.id,
                event_key=f"{merged.id}:req:1",
                event="review_requested",
                created_at=_naive(datetime(2024, 6, 1, 11, 0, tzinfo=timezone.utc)),
                actor_login="alice",
                requested_reviewer_login="reviewer",
            )
        )
        session.add(
            PullRequestTimelineEvent(
                pull_request_id=merged.id,
                event_key=f"{merged.id}:reopen:1",
                event="reopened",
                created_at=_naive(datetime(2024, 6, 3, 9, 0, tzinfo=timezone.utc)),
                actor_login="alice",
            )
        )
        session.commit()
    finally:
        session.close()

    github = MagicMock(spec=GitHubClient)
    github.list_pull_requests = AsyncMock(
        side_effect=AssertionError("GitHub PR list must not be called in SQLite mode")
    )
    github.get_pull_request = AsyncMock(
        side_effect=AssertionError("GitHub get PR must not be called in SQLite mode")
    )
    github.list_pull_request_reviews = AsyncMock(
        side_effect=AssertionError("GitHub reviews must not be called in SQLite mode")
    )
    github.list_issue_timeline = AsyncMock(
        side_effect=AssertionError("GitHub timeline must not be called in SQLite mode")
    )
    provider = AnalyticsSqliteDataProvider(settings)
    service = AnalyticsService(github, settings, sqlite_provider=provider)
    try:
        yield {
            "settings": settings,
            "service": service,
            "github": github,
            "provider": provider,
            "owner": owner,
            "name": name,
            "full_name": full_name,
            "repo_id": repo_id,
        }
    finally:
        shutdown_db()


@pytest.mark.asyncio
async def test_sqlite_eight_metrics_happy_path(prepared) -> None:
    result = await prepared["service"].get_pr_workflow_analytics(
        prepared["owner"],
        prepared["name"],
        from_raw="2024-06-01",
        to_raw="2024-06-08",
        as_of=datetime(2024, 6, 8, 12, 0, tzinfo=timezone.utc),
    )
    prepared["github"].list_pull_requests.assert_not_called()
    prepared["github"].get_pull_request.assert_not_called()
    prepared["github"].list_pull_request_reviews.assert_not_called()
    prepared["github"].list_issue_timeline.assert_not_called()

    assert result.data_freshness == "sqlite"
    assert result.open_pr_age.open_count == 2
    assert result.open_pr_age.draft_count == 1
    assert result.open_pr_age.ready_count == 1
    assert result.throughput.count == 1
    assert result.throughput.meta.available is True
    assert result.cycle_time.meta.available is True
    # ready_at 2024-06-01 10:00 → merged 2024-06-05 12:00 = 98h
    assert result.cycle_time.median_hours == pytest.approx(98.0)
    assert result.pr_size.average_additions == pytest.approx((5 + 1 + 10) / 3)
    assert result.time_to_first_review.meta.available is True
    assert result.time_to_first_review.median_hours == pytest.approx(26.0)  # ready 10:00 → review 12:00 next day
    # Activity counts all qualifying submitted reviews (self-reviews included here).
    assert result.review_activity.submitted_review_count == 2
    assert result.review_activity.approved_review_count == 1
    assert result.reopen_summary.available is True
    assert result.reopen_summary.prs_reopened >= 1
    assert result.review_request_wait.meta.available is True
    assert result.limits.github_requests_used == 0


@pytest.mark.asyncio
async def test_sqlite_date_boundaries_exclusive_end(prepared) -> None:
    # Merge at exactly range_to must be excluded.
    session = get_session_factory()()
    try:
        session.add(
            PullRequest(
                repository_id=prepared["repo_id"],
                number=99,
                title="On boundary",
                state="closed",
                draft=False,
                merged_at=_naive(datetime(2024, 6, 8, 0, 0, tzinfo=timezone.utc)),
                closed_at=_naive(datetime(2024, 6, 8, 0, 0, tzinfo=timezone.utc)),
                created_at=_naive(datetime(2024, 6, 7, 0, 0, tzinfo=timezone.utc)),
                reviews_complete=True,
                files_complete=True,
                timeline_complete=True,
                timeline_synced_at=datetime.now(timezone.utc),
            )
        )
        session.commit()
    finally:
        session.close()

    result = await prepared["service"].get_pr_workflow_analytics(
        prepared["owner"],
        prepared["name"],
        from_raw="2024-06-01",
        to_raw="2024-06-08",
    )
    assert result.throughput.count == 1  # only PR #3


@pytest.mark.asyncio
async def test_sqlite_timeline_incomplete_marks_dependent_metrics(prepared) -> None:
    session = get_session_factory()()
    try:
        pr = session.scalar(select(PullRequest).where(PullRequest.number == 3))
        pr.timeline_complete = False
        session.commit()
    finally:
        session.close()
    _mark_entity(
        prepared["repo_id"],
        prepared["full_name"],
        "pull_request_timeline_events",
        completeness="partial",
        incomplete_cursor=True,
    )

    result = await prepared["service"].get_pr_workflow_analytics(
        prepared["owner"],
        prepared["name"],
        from_raw="2024-06-01",
        to_raw="2024-06-08",
    )
    assert result.cycle_time.meta.sample_complete is False
    assert result.time_to_first_review.meta.sample_complete is False
    assert result.reopen_summary.sample_complete is False
    assert result.review_request_wait.meta.sample_complete is False


@pytest.mark.asyncio
async def test_sqlite_partial_pr_sync(prepared) -> None:
    _mark_entity(
        prepared["repo_id"],
        prepared["full_name"],
        "pull_requests",
        completeness="partial",
        incomplete_cursor=True,
    )
    result = await prepared["service"].get_pr_workflow_analytics(
        prepared["owner"],
        prepared["name"],
        from_raw="2024-06-01",
        to_raw="2024-06-08",
    )
    assert result.open_pr_age.meta.sample_complete is False
    assert result.throughput.meta.sample_complete is False
    assert result.limits.truncated is True


@pytest.mark.asyncio
async def test_sqlite_empty_catalogue_no_github(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    init_db(settings)
    Base.metadata.create_all(bind=get_engine())
    github = MagicMock(spec=GitHubClient)
    github.list_pull_requests = AsyncMock(
        side_effect=AssertionError("no github")
    )
    service = AnalyticsService(
        github, settings, sqlite_provider=AnalyticsSqliteDataProvider(settings)
    )
    try:
        result = await service.get_pr_workflow_analytics(
            "missing", "repo", from_raw="2024-06-01", to_raw="2024-06-08"
        )
        assert result.data_freshness == "sqlite"
        assert result.open_pr_age.open_count == 0
        assert result.throughput.count == 0
        assert result.open_pr_age.meta.sample_complete is False
        github.list_pull_requests.assert_not_called()
    finally:
        shutdown_db()


@pytest.mark.asyncio
async def test_flag_off_uses_live_github(tmp_path: Path) -> None:
    settings = _settings(tmp_path, analytics_read_from_sqlite=False)
    github = MagicMock(spec=GitHubClient)
    github.list_pull_requests = AsyncMock(return_value=([], False))
    github.get_pull_request = AsyncMock(return_value={})
    github.list_pull_request_reviews = AsyncMock(return_value=([], False))
    github.list_issue_timeline = AsyncMock(return_value=([], False))
    service = AnalyticsService(github, settings)
    result = await service.get_pr_workflow_analytics(
        "acme-org",
        "alpha",
        from_raw="2024-06-01",
        to_raw="2024-06-08",
    )
    assert result.data_freshness == "live_github"
    assert github.list_pull_requests.await_count >= 1


@pytest.mark.asyncio
async def test_provider_org_scoping(prepared) -> None:
    repos = prepared["provider"].list_repositories_for_organisation(prepared["owner"])
    assert any(r.full_name == prepared["full_name"] for r in repos)
    assert prepared["provider"].list_repositories_for_organisation("nope") == []


@pytest.mark.asyncio
async def test_nullable_timestamps_excluded_from_durations(prepared) -> None:
    session = get_session_factory()()
    try:
        session.add(
            PullRequest(
                repository_id=prepared["repo_id"],
                number=50,
                title="No merge stamp",
                state="closed",
                draft=False,
                created_at=_naive(datetime(2024, 6, 2, 10, 0, tzinfo=timezone.utc)),
                closed_at=_naive(datetime(2024, 6, 4, 10, 0, tzinfo=timezone.utc)),
                merged_at=None,
                reviews_complete=True,
                files_complete=True,
                timeline_complete=True,
            )
        )
        session.commit()
    finally:
        session.close()
    result = await prepared["service"].get_pr_workflow_analytics(
        prepared["owner"],
        prepared["name"],
        from_raw="2024-06-01",
        to_raw="2024-06-08",
    )
    assert result.throughput.count == 1


@pytest.mark.asyncio
async def test_missing_timeline_not_treated_as_empty_success(prepared) -> None:
    session = get_session_factory()()
    try:
        pr = session.scalar(select(PullRequest).where(PullRequest.number == 3))
        assert pr is not None
        for ev in session.scalars(
            select(PullRequestTimelineEvent).where(
                PullRequestTimelineEvent.pull_request_id == pr.id
            )
        ).all():
            session.delete(ev)
        pr.timeline_complete = False
        pr.timeline_synced_at = None
        session.commit()
    finally:
        session.close()

    result = await prepared["service"].get_pr_workflow_analytics(
        prepared["owner"],
        prepared["name"],
        from_raw="2024-06-01",
        to_raw="2024-06-08",
        as_of=datetime(2024, 6, 8, tzinfo=timezone.utc),
    )
    # Falls back to created_at; sample marked incomplete.
    assert result.cycle_time.meta.sample_complete is False
    bundle_note = result.timeline_enrichment
    assert bundle_note is not None
    assert bundle_note.complete is False

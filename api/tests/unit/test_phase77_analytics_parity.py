"""Phase 7.7 — Live vs SQLite analytics parity harness and fixture comparisons."""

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
from app.core.deployment_workflows import list_all_deployment_workflows
from app.db.base import Base
from app.db.models import (
    PullRequest,
    PullRequestReview,
    PullRequestTimelineEvent,
    Repository,
    WorkflowRun,
)
from app.db.models.sync import SyncCheckpoint, SyncEntityStatus
from app.db.session import get_engine, get_session_factory, init_db, shutdown_db
from app.schemas.repository import (
    CatalogueRepository,
    RepositorySummary,
    UnifiedRepositoryCatalogue,
)
from app.services.analytics_parity_harness import (
    DiscrepancyClass,
    classify_incomplete_sync_notes,
    compare_engineering_metrics,
    compare_pr_workflow,
    compare_repository_scopes,
    redact_secrets,
    scope_from_repository_summaries,
)
from app.services.analytics_service import AnalyticsService
from app.services.analytics_sqlite_deployment_adapter import (
    sqlite_query_to_deployment_collection,
)
from app.services.analytics_sqlite_provider import AnalyticsSqliteDataProvider
from app.services.catalogue_persistence_service import CataloguePersistenceService
from app.services.churn_revisit_service import ChurnRevisitService
from app.services.credential_store import CredentialStore, StoredGitHubConnection
from app.services.deployment_service import DeploymentService
from app.services.dora_workflow_config import seed_icp_entries
from app.services.engineering_metrics_service import EngineeringMetricsService
from app.services.organisation_metrics_service import OrganisationMetricsService
from app.services.workflow_registry_store import WorkflowRegistryStore


def _settings(tmp_path: Path, **overrides: Any) -> Settings:
    values = {
        "credentials_encryption_key": Fernet.generate_key().decode(),
        "credentials_file_path": str(tmp_path / "github_connection.enc"),
        "workflow_registry_file_path": str(tmp_path / "deployment_workflow_registry.enc"),
        "database_file_path": str(tmp_path / "nexora.db"),
        "workflow_registry_use_database": False,
        "analytics_read_from_sqlite": False,
        "analytics_sqlite_parity_compare": False,
        "metrics_baseline_lookback_days": 90,
        "metrics_recovery_lookahead_days": 90,
        "metrics_max_compares_per_request": 5,
        "metrics_max_commit_pr_lookups": 0,
        "metrics_churn_max_prs": 50,
        "analytics_max_timeline_prs": 50,
        "github_api_transient_retries": 0,
    }
    values.update(overrides)
    return Settings(**values)


def _naive(stamp: datetime) -> datetime:
    return stamp.replace(tzinfo=None) if stamp.tzinfo else stamp


def _seed_empty_compare_pairs(
    full_name: str,
    repo_id: int,
    *,
    pairs: list[tuple[str, str]],
    component: str = "frontend",
) -> None:
    """Persist v2 empty complete compare pairs (membership known, zero commits)."""
    session = get_session_factory()()
    try:
        pair_rows = [
            {
                "previous_sha": prev,
                "head_sha": head,
                "component": component,
                "status": "complete",
                "comparison_complete": True,
                "commits_returned": 0,
                "commits_total_reported": 0,
                "commit_shas": [],
                "membership_known": True,
            }
            for prev, head in pairs
        ]
        cursor = {
            "version": 2,
            "incomplete": False,
            "compare_pairs": pair_rows,
            "incomplete_pairs": [],
        }
        existing = session.scalar(
            select(SyncCheckpoint).where(
                SyncCheckpoint.scope_type == "repository",
                SyncCheckpoint.scope_key == full_name.lower(),
                SyncCheckpoint.entity_type == "commit_snapshots",
            )
        )
        if existing is None:
            session.add(
                SyncCheckpoint(
                    scope_type="repository",
                    scope_key=full_name.lower(),
                    entity_type="commit_snapshots",
                    cursor_json=cursor,
                    watermark_at=datetime.now(timezone.utc),
                    updated_at=datetime.now(timezone.utc),
                )
            )
        else:
            existing.cursor_json = cursor
            existing.updated_at = datetime.now(timezone.utc)
        status = session.scalar(
            select(SyncEntityStatus).where(
                SyncEntityStatus.repository_id == repo_id,
                SyncEntityStatus.entity_type == "commit_snapshots",
            )
        )
        if status is None:
            session.add(
                SyncEntityStatus(
                    repository_id=repo_id,
                    entity_type="commit_snapshots",
                    completeness="complete",
                    last_success_at=datetime.now(timezone.utc),
                    last_attempt_at=datetime.now(timezone.utc),
                    rows_upserted=0,
                )
            )
        else:
            status.completeness = "complete"
        session.commit()
    finally:
        session.close()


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


@pytest.fixture
def dora_parity_db(tmp_path: Path):
    """Shared SQLite catalogue + production workflow runs for dual-path DORA parity."""
    settings_sqlite = _settings(tmp_path, analytics_read_from_sqlite=True)
    settings_live = _settings(tmp_path, analytics_read_from_sqlite=False)
    # Same DB file for both settings objects.
    settings_live.database_file_path = settings_sqlite.database_file_path
    settings_live.workflow_registry_file_path = settings_sqlite.workflow_registry_file_path
    settings_live.credentials_file_path = settings_sqlite.credentials_file_path
    settings_live.credentials_encryption_key = settings_sqlite.credentials_encryption_key

    init_db(settings_sqlite)
    Base.metadata.create_all(bind=get_engine())
    store = CredentialStore(settings_sqlite)
    connection = store.add_connection(
        StoredGitHubConnection(
            organisation="indiacollab",
            personal_access_token="github_pat_phase77_do_not_leak",
            account_login="octocat",
            membership_verified=True,
        )
    )
    registry = WorkflowRegistryStore(settings_sqlite)
    registry.save_entries(
        seed_icp_entries([], now=datetime.now(timezone.utc).isoformat())
    )
    prod_fe = next(
        wf
        for wf in list_all_deployment_workflows()
        if wf.environment == "production" and wf.component == "frontend"
    )
    owner, _, name = prod_fe.repository_full_name.partition("/")
    full_name = prod_fe.repository_full_name

    t0 = datetime(2026, 9, 20, 12, 0, 0, tzinfo=timezone.utc)
    t1 = datetime(2026, 10, 2, 12, 0, 0, tzinfo=timezone.utc)
    t_fail = datetime(2026, 10, 3, 12, 0, 0, tzinfo=timezone.utc)
    t_recover = datetime(2026, 10, 4, 18, 0, 0, tzinfo=timezone.utc)
    t2 = datetime(2026, 10, 5, 12, 0, 0, tzinfo=timezone.utc)

    session = get_session_factory()()
    try:
        CataloguePersistenceService().persist_discovered_catalogue(
            session,
            UnifiedRepositoryCatalogue(
                repositories=[
                    CatalogueRepository(
                        id=7701,
                        name=name,
                        full_name=full_name,
                        owner_login=owner,
                        accessible_via=[connection.connection_id],
                        organisations=[owner],
                    )
                ],
                total_repositories=1,
                discovery_complete=True,
            ),
            [connection],
        )
        session.commit()
        repo = session.scalar(select(Repository).where(Repository.full_name == full_name))
        assert repo is not None

        def add_run(
            run_id: int,
            *,
            sha: str,
            when: datetime,
            conclusion: str = "success",
        ) -> None:
            stamp = _naive(when)
            session.add(
                WorkflowRun(
                    github_run_id=run_id,
                    repository_id=repo.id,
                    head_sha=sha,
                    head_branch=prod_fe.expected_branch,
                    status="completed",
                    conclusion=conclusion,
                    name=prod_fe.workflow_name,
                    path=prod_fe.workflow_path,
                    created_at=stamp,
                    run_started_at=stamp,
                    updated_at=stamp,
                    completed_at=stamp,
                    synced_at=datetime.now(timezone.utc),
                )
            )

        add_run(1, sha="a" * 40, when=t0)
        add_run(2, sha="b" * 40, when=t1)
        add_run(3, sha="c" * 40, when=t_fail, conclusion="failure")
        add_run(4, sha="d" * 40, when=t_recover)
        add_run(5, sha="e" * 40, when=t2)
        session.commit()
        repo_id = repo.id
    finally:
        session.close()

    _mark_entity(repo_id, full_name, "workflow_runs")
    # Empty complete PR sync so churn/revisit stay empty-complete on both sides.
    _mark_entity(repo_id, full_name, "pull_requests")
    _mark_entity(repo_id, full_name, "pull_request_files")
    # Durable empty compare pairs (membership known) so LT matches live empty compares.
    _seed_empty_compare_pairs(
        full_name,
        repo_id,
        pairs=[
            ("a" * 40, "b" * 40),
            ("b" * 40, "d" * 40),
            ("d" * 40, "e" * 40),
            ("a" * 40, "d" * 40),
            ("a" * 40, "e" * 40),
            ("b" * 40, "e" * 40),
            ("c" * 40, "d" * 40),
            ("c" * 40, "e" * 40),
        ],
        component="frontend",
    )

    provider = AnalyticsSqliteDataProvider(settings_sqlite, registry)
    try:
        yield {
            "settings_sqlite": settings_sqlite,
            "settings_live": settings_live,
            "registry": registry,
            "provider": provider,
            "owner": owner,
            "name": name,
            "full_name": full_name,
            "prod_fe": prod_fe,
            "repo_id": repo_id,
            "connection": connection,
        }
    finally:
        shutdown_db()


@pytest.mark.asyncio
async def test_dora_parity_identical_event_inputs(dora_parity_db) -> None:
    """When live receives the same normalized events as SQLite, DORA metrics match."""
    owner = dora_parity_db["owner"]
    name = dora_parity_db["name"]
    provider = dora_parity_db["provider"]
    registry = dora_parity_db["registry"]

    # Extended fetch window mirrors EngineeringMetricsService lookback/lookahead.
    range_from = datetime(2026, 10, 1, tzinfo=timezone.utc)
    range_to = datetime(2026, 10, 8, tzinfo=timezone.utc)
    fetch_from = datetime(2026, 7, 3, tzinfo=timezone.utc)  # ~90d lookback
    fetch_to = datetime(2027, 1, 6, tzinfo=timezone.utc)

    query = provider.collect_normalized_deployments(
        owner=owner,
        repo=name,
        range_from=fetch_from,
        range_to=fetch_to,
        environment="production",
    )
    assert query.data_incomplete is False
    collection = sqlite_query_to_deployment_collection(query, environment="production")
    assert collection.completeness.sample_complete is True
    assert len(collection.events) >= 3

    github_live = MagicMock(spec=GitHubClient)
    github_live.compare_commits = AsyncMock(
        return_value={"commits": [], "total_commits": 0, "ahead_by": 0}
    )
    github_live.list_commit_pull_requests = AsyncMock(return_value=([], False))
    github_live.list_pull_requests = AsyncMock(return_value=([], False))
    github_live.get_pull_request = AsyncMock(return_value={})
    github_live.list_pull_request_files = AsyncMock(return_value=([], False))
    github_live.aclose = AsyncMock()

    live_deployments = MagicMock(spec=DeploymentService)
    live_deployments.collect_deployment_events = AsyncMock(return_value=collection)

    live_service = EngineeringMetricsService(
        github_live,
        dora_parity_db["settings_live"],
        deployment_service=live_deployments,
        sqlite_provider=provider,
    )
    live = await live_service.get_engineering_metrics(
        owner, name, from_raw="2026-10-01", to_raw="2026-10-08"
    )

    github_sqlite = MagicMock(spec=GitHubClient)
    github_sqlite.compare_commits = AsyncMock(
        side_effect=AssertionError("SQLite LT must not call compare_commits")
    )
    github_sqlite.list_pull_requests = AsyncMock(
        side_effect=AssertionError("SQLite churn must not list PRs from GitHub")
    )
    github_sqlite.aclose = AsyncMock()
    sqlite_service = EngineeringMetricsService(
        github_sqlite,
        dora_parity_db["settings_sqlite"],
        deployment_service=MagicMock(spec=DeploymentService),
        sqlite_provider=provider,
    )
    sqlite = await sqlite_service.get_engineering_metrics(
        owner, name, from_raw="2026-10-01", to_raw="2026-10-08"
    )

    report = compare_engineering_metrics(live, sqlite)
    unexpected = [
        d
        for d in report.diffs
        if d.classification
        in {
            DiscrepancyClass.A_CALCULATION,
            DiscrepancyClass.B_SOURCE_DATA,
            DiscrepancyClass.C_MISSING_SYNC,
            DiscrepancyClass.D_REPOSITORY_SCOPE,
        }
    ]
    assert unexpected == [], report.summary()
    assert live.deployment_frequency.value == sqlite.deployment_frequency.value
    assert (
        live.production_deployment_failure_rate.value
        == sqlite.production_deployment_failure_rate.value
    )
    assert live.deployment_recovery_time.value == sqlite.deployment_recovery_time.value
    assert live.deployment_frequency.sample_complete is True
    assert sqlite.deployment_frequency.sample_complete is True
    assert live.data_freshness == "live_github_actions"
    assert sqlite.data_freshness == "sqlite"
    assert any(d.classification == DiscrepancyClass.E_FRESHNESS for d in report.diffs)
    assert report.parity_confirmed is True
    assert report.scope_live.full_names == (dora_parity_db["full_name"],)
    assert report.scope_sqlite.full_names == (dora_parity_db["full_name"],)
    live_deployments.collect_deployment_events.assert_awaited()
    github_sqlite.compare_commits.assert_not_called()


@pytest.mark.asyncio
async def test_incomplete_sync_classified_as_c(dora_parity_db) -> None:
    owner = dora_parity_db["owner"]
    name = dora_parity_db["name"]
    full_name = dora_parity_db["full_name"]
    repo_id = dora_parity_db["repo_id"]
    provider = dora_parity_db["provider"]

    _mark_entity(
        repo_id, full_name, "workflow_runs", completeness="partial", incomplete_cursor=True
    )
    query = provider.collect_normalized_deployments(
        owner=owner,
        repo=name,
        environment="production",
    )
    notes = classify_incomplete_sync_notes(query.notes)
    assert notes, "partial sync must surface incompleteness notes"

    github = MagicMock(spec=GitHubClient)
    github.list_pull_requests = AsyncMock(return_value=([], False))
    github.get_pull_request = AsyncMock(return_value={})
    github.list_pull_request_files = AsyncMock(return_value=([], False))
    github.compare_commits = AsyncMock(
        return_value={"commits": [], "total_commits": 0, "ahead_by": 0}
    )
    github.aclose = AsyncMock()
    # Live path: complete collection.
    from app.schemas.deployments import DeploymentCompleteness

    complete = sqlite_query_to_deployment_collection(
        # Rebuild as complete by temporarily using original events with forced complete.
        type(query)(
            repository=query.repository,
            configured=True,
            configuration_message=None,
            events=list(query.events),
            eligible_workflows=list(query.eligible_workflows),
            workflow_runs_loaded=query.workflow_runs_loaded,
            sync_status=query.sync_status,
            notes=[],
            data_incomplete=False,
            data_missing=False,
        ),
        environment="production",
    )
    # Force complete for the live side only.
    complete.completeness = DeploymentCompleteness(
        sample_complete=True,
        production_sample_complete=True,
        development_sample_complete=True,
        timestamp_classification_complete=True,
        workflows_attempted=1,
        workflows_succeeded=1,
        production_workflows_attempted=1,
        production_workflows_succeeded=1,
    )
    complete.truncated = False
    complete.retrieval_succeeded = True
    complete.events = list(query.events)

    live_deployments = MagicMock(spec=DeploymentService)
    live_deployments.collect_deployment_events = AsyncMock(return_value=complete)
    live_service = EngineeringMetricsService(
        github,
        dora_parity_db["settings_live"],
        deployment_service=live_deployments,
        sqlite_provider=provider,
    )
    live = await live_service.get_engineering_metrics(
        owner, name, from_raw="2026-10-01", to_raw="2026-10-08"
    )
    sqlite_service = EngineeringMetricsService(
        github,
        dora_parity_db["settings_sqlite"],
        deployment_service=MagicMock(spec=DeploymentService),
        sqlite_provider=provider,
    )
    sqlite = await sqlite_service.get_engineering_metrics(
        owner, name, from_raw="2026-10-01", to_raw="2026-10-08"
    )
    report = compare_engineering_metrics(
        live, sqlite, incomplete_sqlite_notes=notes
    )
    assert any(d.classification == DiscrepancyClass.C_MISSING_SYNC for d in report.diffs)
    assert sqlite.deployment_frequency.sample_complete is False
    assert report.parity_confirmed is False


@pytest.fixture
def pr_parity_db(tmp_path: Path):
    settings_sqlite = _settings(tmp_path, analytics_read_from_sqlite=True)
    settings_live = _settings(tmp_path, analytics_read_from_sqlite=False)
    settings_live.database_file_path = settings_sqlite.database_file_path
    settings_live.credentials_file_path = settings_sqlite.credentials_file_path
    settings_live.credentials_encryption_key = settings_sqlite.credentials_encryption_key
    settings_live.workflow_registry_file_path = settings_sqlite.workflow_registry_file_path

    init_db(settings_sqlite)
    Base.metadata.create_all(bind=get_engine())
    store = CredentialStore(settings_sqlite)
    connection = store.add_connection(
        StoredGitHubConnection(
            organisation="acme",
            personal_access_token="github_pat_phase77_pr_do_not_leak",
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
                        id=7702,
                        name=name,
                        full_name=full_name,
                        owner_login=owner,
                        accessible_via=[connection.connection_id],
                        organisations=[owner],
                    )
                ],
                total_repositories=1,
                discovery_complete=True,
            ),
            [connection],
        )
        session.commit()
        repo = session.scalar(select(Repository).where(Repository.full_name == full_name))
        assert repo is not None
        repo_id = repo.id

        open_pr = PullRequest(
            repository_id=repo_id,
            number=1,
            title="Open",
            state="open",
            draft=False,
            user_login="alice",
            created_at=_naive(datetime(2024, 6, 1, 10, 0, tzinfo=timezone.utc)),
            additions=5,
            deletions=1,
            changed_files=1,
            detail_synced_at=datetime.now(timezone.utc),
            reviews_complete=True,
            files_complete=True,
            timeline_complete=True,
            timeline_synced_at=datetime.now(timezone.utc),
        )
        merged = PullRequest(
            repository_id=repo_id,
            number=2,
            title="Merged",
            state="closed",
            draft=False,
            user_login="bob",
            created_at=_naive(datetime(2024, 6, 1, 8, 0, tzinfo=timezone.utc)),
            merged_at=_naive(datetime(2024, 6, 5, 12, 0, tzinfo=timezone.utc)),
            closed_at=_naive(datetime(2024, 6, 5, 12, 0, tzinfo=timezone.utc)),
            merged=True,
            additions=10,
            deletions=2,
            changed_files=1,
            detail_synced_at=datetime.now(timezone.utc),
            reviews_complete=True,
            files_complete=True,
            timeline_complete=True,
            timeline_synced_at=datetime.now(timezone.utc),
        )
        session.add_all([open_pr, merged])
        session.flush()
        session.add(
            PullRequestReview(
                pull_request_id=merged.id,
                github_review_id=9001,
                user_login="carol",
                state="APPROVED",
                submitted_at=_naive(datetime(2024, 6, 2, 12, 0, tzinfo=timezone.utc)),
                commit_id="f" * 40,
            )
        )
        session.add(
            PullRequestTimelineEvent(
                pull_request_id=merged.id,
                event_key=f"{merged.id}:ready:1",
                event="ready_for_review",
                created_at=_naive(datetime(2024, 6, 1, 10, 0, tzinfo=timezone.utc)),
                actor_login="bob",
            )
        )
        session.add(
            PullRequestTimelineEvent(
                pull_request_id=merged.id,
                event_key=f"{merged.id}:req:1",
                event="review_requested",
                created_at=_naive(datetime(2024, 6, 1, 11, 0, tzinfo=timezone.utc)),
                actor_login="bob",
                requested_reviewer_login="carol",
            )
        )
        session.commit()
    finally:
        session.close()

    for entity in (
        "pull_requests",
        "pull_request_reviews",
        "pull_request_timeline_events",
        "pull_request_files",
    ):
        _mark_entity(repo_id, full_name, entity)

    provider = AnalyticsSqliteDataProvider(settings_sqlite)
    try:
        yield {
            "settings_sqlite": settings_sqlite,
            "settings_live": settings_live,
            "provider": provider,
            "owner": owner,
            "name": name,
            "full_name": full_name,
            "repo_id": repo_id,
        }
    finally:
        shutdown_db()


@pytest.mark.asyncio
async def test_pr_workflow_parity_identical_graph(pr_parity_db) -> None:
    """SQLite PR path vs live path fed equivalent GitHub payloads → parity."""
    owner = pr_parity_db["owner"]
    name = pr_parity_db["name"]
    provider = pr_parity_db["provider"]
    as_of = datetime(2024, 6, 8, 12, 0, tzinfo=timezone.utc)

    sqlite_service = AnalyticsService(
        None, pr_parity_db["settings_sqlite"], sqlite_provider=provider
    )
    sqlite = await sqlite_service.get_pr_workflow_analytics(
        owner, name, from_raw="2024-06-01", to_raw="2024-06-08", as_of=as_of
    )

    # Build live GitHub mocks from the same persisted graph semantics.
    github = MagicMock(spec=GitHubClient)
    github.list_pull_requests = AsyncMock(
        side_effect=[
            # open page
            (
                [
                    {
                        "number": 1,
                        "title": "Open",
                        "state": "open",
                        "draft": False,
                        "user": {"login": "alice"},
                        "created_at": "2024-06-01T10:00:00Z",
                        "html_url": None,
                    }
                ],
                False,
            ),
            # closed page
            (
                [
                    {
                        "number": 2,
                        "title": "Merged",
                        "state": "closed",
                        "draft": False,
                        "user": {"login": "bob"},
                        "created_at": "2024-06-01T08:00:00Z",
                        "merged_at": "2024-06-05T12:00:00Z",
                        "closed_at": "2024-06-05T12:00:00Z",
                        "html_url": None,
                    }
                ],
                False,
            ),
        ]
    )
    github.get_pull_request = AsyncMock(
        side_effect=lambda _o, _r, number: {
            1: {
                "number": 1,
                "title": "Open",
                "state": "open",
                "draft": False,
                "user": {"login": "alice"},
                "created_at": "2024-06-01T10:00:00Z",
                "additions": 5,
                "deletions": 1,
                "changed_files": 1,
            },
            2: {
                "number": 2,
                "title": "Merged",
                "state": "closed",
                "draft": False,
                "user": {"login": "bob"},
                "created_at": "2024-06-01T08:00:00Z",
                "merged_at": "2024-06-05T12:00:00Z",
                "closed_at": "2024-06-05T12:00:00Z",
                "additions": 10,
                "deletions": 2,
                "changed_files": 1,
            },
        }[number]
    )
    async def _reviews(_o: str, _r: str, number: int, **_: Any):
        if number != 2:
            return ([], False)
        return (
            [
                {
                    "id": 9001,
                    "user": {"login": "carol"},
                    "state": "APPROVED",
                    "submitted_at": "2024-06-02T12:00:00Z",
                    "commit_id": "f" * 40,
                }
            ],
            False,
        )

    github.list_pull_request_reviews = AsyncMock(side_effect=_reviews)
    async def _timeline(_o: str, _r: str, number: int, **_: Any):
        if number != 2:
            return ([], False)
        return (
            [
                {
                    "event": "ready_for_review",
                    "created_at": "2024-06-01T10:00:00Z",
                    "actor": {"login": "bob"},
                },
                {
                    "event": "review_requested",
                    "created_at": "2024-06-01T11:00:00Z",
                    "actor": {"login": "bob"},
                    "requested_reviewer": {"login": "carol"},
                },
            ],
            False,
        )

    github.list_issue_timeline = AsyncMock(side_effect=_timeline)
    github.aclose = AsyncMock()

    live_service = AnalyticsService(
        github, pr_parity_db["settings_live"], sqlite_provider=provider
    )
    live = await live_service.get_pr_workflow_analytics(
        owner, name, from_raw="2024-06-01", to_raw="2024-06-08", as_of=as_of
    )

    report = compare_pr_workflow(live, sqlite)
    unexpected = [
        d
        for d in report.diffs
        if d.classification
        in {
            DiscrepancyClass.A_CALCULATION,
            DiscrepancyClass.B_SOURCE_DATA,
            DiscrepancyClass.C_MISSING_SYNC,
            DiscrepancyClass.D_REPOSITORY_SCOPE,
        }
    ]
    assert unexpected == [], report.summary()
    assert report.parity_confirmed is True
    assert live.throughput.count == sqlite.throughput.count == 1
    assert live.open_pr_age.open_count == sqlite.open_pr_age.open_count == 1
    assert live.cycle_time.median_hours == sqlite.cycle_time.median_hours
    assert (
        live.review_activity.approved_review_count
        == sqlite.review_activity.approved_review_count
    )
    assert live.data_freshness == "live_github"
    assert sqlite.data_freshness == "sqlite"


def test_org_vs_unified_inclusion_rules_documented() -> None:
    """Org excludes archived; unified keeps them — expected class G, not a bug."""
    live_org = [
        RepositorySummary(
            id=1, name="a", full_name="acme/a", owner_login="acme", archived=False
        )
    ]
    sqlite_org = list(live_org)
    org_report = compare_repository_scopes(
        live_org,
        sqlite_org,
        metric_family="organisation_scope",
        organisation="acme",
        live_discovery_complete=True,
        sqlite_discovery_complete=True,
    )
    assert org_report.diffs == []

    unified_live = live_org + [
        RepositorySummary(
            id=2,
            name="old",
            full_name="acme/old",
            owner_login="acme",
            archived=True,
        )
    ]
    # Org SQLite excludes archived; unified SQLite includes it.
    cross = compare_repository_scopes(
        live_org,
        unified_live,
        metric_family="org_vs_unified_inclusion",
        organisation="acme",
        expect_org_exclusion_rules=True,
    )
    assert cross.diffs
    assert all(
        d.classification
        in {DiscrepancyClass.G_EXPECTED_DOCUMENTED, DiscrepancyClass.D_REPOSITORY_SCOPE}
        for d in cross.diffs
    )


def test_multi_pat_scope_dedupe_recorded() -> None:
    repos = [
        CatalogueRepository(
            id=1,
            name="widgets",
            full_name="acme/widgets",
            owner_login="acme",
            accessible_via=["pat-a", "pat-b"],
            organisations=["acme"],
        )
    ]
    scope = scope_from_repository_summaries("sqlite", repos, organisation="acme")
    assert scope.full_names == ("acme/widgets",)
    assert len(scope.full_names) == 1


def test_redact_secrets_never_leaks_pat() -> None:
    payload = {
        "token": "github_pat_phase77_do_not_leak",
        "nested": ["ghp_ABCDEFG1234567890", "safe"],
    }
    redacted = redact_secrets(payload)
    assert "github_pat_" not in str(redacted)
    assert "ghp_" not in str(redacted)
    assert redacted["nested"][1] == "safe"


def test_flag_defaults_unchanged() -> None:
    assert Settings.model_fields["analytics_read_from_sqlite"].default is False
    assert Settings.model_fields["analytics_sqlite_parity_compare"].default is False


@pytest.mark.asyncio
async def test_empty_complete_org_scope_parity(tmp_path: Path) -> None:
    settings = _settings(tmp_path, analytics_read_from_sqlite=True)
    init_db(settings)
    Base.metadata.create_all(bind=get_engine())
    try:
        github = MagicMock(spec=GitHubClient)
        github.organisation = "empty-org"
        service = OrganisationMetricsService(
            github,
            settings,
            repository_service=MagicMock(),
            engineering_metrics_service=MagicMock(),
            deployment_service=MagicMock(spec=DeploymentService),
        )
        result = await service.get_organisation_engineering_metrics(
            from_raw="2024-06-01", to_raw="2024-06-30"
        )
        assert result.scope.repo_list_complete is True
        assert result.eligible_repositories == []
        # Empty-complete is distinguishable from incomplete catalogue.
        assert result.data_freshness == "sqlite"
    finally:
        shutdown_db()


@pytest.mark.asyncio
async def test_churn_parity_empty_complete(dora_parity_db) -> None:
    """Empty PR graph with complete sync: both sides report available empty churn."""
    owner = dora_parity_db["owner"]
    name = dora_parity_db["name"]
    provider = dora_parity_db["provider"]
    range_from = datetime(2026, 10, 1, tzinfo=timezone.utc)
    range_to = datetime(2026, 10, 8, tzinfo=timezone.utc)

    sqlite_churn = ChurnRevisitService(
        None, dora_parity_db["settings_sqlite"], sqlite_provider=provider
    )
    sqlite_result = await sqlite_churn.compute(
        owner, name, range_from=range_from, range_to=range_to
    )

    github = MagicMock(spec=GitHubClient)
    github.list_pull_requests = AsyncMock(return_value=([], False))
    github.get_pull_request = AsyncMock(return_value={})
    github.list_pull_request_files = AsyncMock(return_value=([], False))
    live_churn = ChurnRevisitService(
        github, dora_parity_db["settings_live"], sqlite_provider=provider
    )
    live_result = await live_churn.compute(
        owner, name, range_from=range_from, range_to=range_to
    )

    assert live_result.code_churn.available is True
    assert sqlite_result.code_churn.available is True
    assert live_result.code_churn.value == sqlite_result.code_churn.value == 0.0
    assert live_result.code_churn.sample_complete is True
    assert sqlite_result.code_churn.sample_complete is True
    assert live_result.file_revisit_rate.value == sqlite_result.file_revisit_rate.value

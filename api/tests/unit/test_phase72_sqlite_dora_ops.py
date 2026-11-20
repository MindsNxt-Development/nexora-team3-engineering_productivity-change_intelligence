"""Phase 7.2/7.3 — SQLite-backed DF / failure rate / recovery / Lead Time."""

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
from app.db.models import Repository, WorkflowRun
from app.db.models.sync import SyncCheckpoint, SyncEntityStatus
from app.db.session import get_engine, get_session_factory, init_db, shutdown_db
from app.schemas.repository import CatalogueRepository, UnifiedRepositoryCatalogue
from app.services.analytics_sqlite_provider import AnalyticsSqliteDataProvider
from app.services.catalogue_persistence_service import CataloguePersistenceService
from app.services.credential_store import CredentialStore, StoredGitHubConnection
from app.services.deployment_service import DeploymentCollectionResult, DeploymentService
from app.services.dora_workflow_config import seed_icp_entries
from app.services.engineering_metrics_service import EngineeringMetricsService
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
        "github_api_transient_retries": 0,
    }
    values.update(overrides)
    return Settings(**values)


def _naive_utc(stamp: datetime) -> datetime:
    return stamp.replace(tzinfo=None) if stamp.tzinfo else stamp


@pytest.fixture
def prepared(tmp_path: Path):
    settings = _settings(tmp_path, analytics_read_from_sqlite=True)
    init_db(settings)
    Base.metadata.create_all(bind=get_engine())

    store = CredentialStore(settings)
    connection = store.add_connection(
        StoredGitHubConnection(
            organisation="indiacollab",
            personal_access_token="github_pat_phase72_do_not_leak",
            account_login="octocat",
            membership_verified=True,
        )
    )
    registry = WorkflowRegistryStore(settings)
    registry.save_entries(
        seed_icp_entries([], now=datetime.now(timezone.utc).isoformat())
    )
    prod_fe = next(
        wf
        for wf in list_all_deployment_workflows()
        if wf.environment == "production" and wf.component == "frontend"
    )
    owner, _, name = prod_fe.repository_full_name.partition("/")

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
                        id=7201,
                        name=name,
                        full_name=prod_fe.repository_full_name,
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
        repo = session.scalar(
            select(Repository).where(
                Repository.full_name == prod_fe.repository_full_name
            )
        )
        assert repo is not None

        def add_run(
            run_id: int,
            *,
            sha: str,
            when: datetime,
            conclusion: str = "success",
            branch: str | None = None,
        ) -> None:
            stamp = _naive_utc(when)
            session.add(
                WorkflowRun(
                    github_run_id=run_id,
                    repository_id=repo.id,
                    head_sha=sha,
                    head_branch=branch or prod_fe.expected_branch,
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

        session.add(
            SyncEntityStatus(
                repository_id=repo.id,
                entity_type="workflow_runs",
                completeness="complete",
                last_success_at=datetime.now(timezone.utc),
                last_attempt_at=datetime.now(timezone.utc),
                rows_upserted=5,
            )
        )
        session.add(
            SyncCheckpoint(
                scope_type="repository",
                scope_key=repo.full_name.lower(),
                entity_type="workflow_runs",
                watermark_at=t2,
                cursor_json={"incomplete": False},
                updated_at=datetime.now(timezone.utc),
            )
        )
        session.commit()
        repo_id = repo.id
    finally:
        session.close()

    provider = AnalyticsSqliteDataProvider(settings, registry)
    github = MagicMock(spec=GitHubClient)
    github.compare_commits = AsyncMock(
        return_value={"commits": [], "total_commits": 0, "ahead_by": 0}
    )
    github.list_commit_pull_requests = AsyncMock(return_value=([], False))
    github.list_pull_requests = AsyncMock(return_value=([], False))
    github.get_pull_request = AsyncMock(return_value={})
    github.list_pull_request_files = AsyncMock(return_value=([], False))
    github.aclose = AsyncMock()

    live_deployments = MagicMock(spec=DeploymentService)
    live_deployments.collect_deployment_events = AsyncMock(
        return_value=DeploymentCollectionResult(
            configured=True,
            configuration_message=None,
            events=[],
            retrieval_succeeded=True,
            requests_used=2,
        )
    )

    service = EngineeringMetricsService(
        github,
        settings,
        deployment_service=live_deployments,
        sqlite_provider=provider,
    )
    try:
        yield {
            "settings": settings,
            "service": service,
            "live_deployments": live_deployments,
            "github": github,
            "prod_fe": prod_fe,
            "owner": owner,
            "name": name,
            "provider": provider,
            "repo_id": repo_id,
        }
    finally:
        shutdown_db()


@pytest.mark.asyncio
async def test_sqlite_df_failure_recovery(prepared) -> None:
    service = prepared["service"]
    live_deployments = prepared["live_deployments"]
    result = await service.get_engineering_metrics(
        prepared["owner"],
        prepared["name"],
        from_raw="2026-10-01",
        to_raw="2026-10-08",
    )

    # Phase 7.3: SQLite mode must not call live deployment collection.
    live_deployments.collect_deployment_events.assert_not_awaited()
    prepared["github"].compare_commits.assert_not_called()
    assert result.deployment_frequency.available is True
    assert result.deployment_frequency.value == 3
    assert result.deployment_frequency.sample_complete is True

    cfr = result.production_deployment_failure_rate
    assert cfr.available is True
    assert cfr.failed_deployments == 1
    assert cfr.successful_deployments == 3
    assert cfr.value == 25.0
    assert result.change_failure_rate.value == cfr.value

    recovery = result.deployment_recovery_time
    assert recovery.available is True
    assert recovery.matched_failures == 1
    assert recovery.unmatched_failures == 0
    assert recovery.sample_complete is True
    assert any("SQLite-persisted" in w for w in result.warnings)


@pytest.mark.asyncio
async def test_flags_off_uses_live_only(tmp_path: Path) -> None:
    settings = _settings(tmp_path, analytics_read_from_sqlite=False)
    init_db(settings)
    Base.metadata.create_all(bind=get_engine())
    registry = WorkflowRegistryStore(settings)
    registry.save_entries(
        seed_icp_entries([], now=datetime.now(timezone.utc).isoformat())
    )
    provider = AnalyticsSqliteDataProvider(settings, registry)
    github = MagicMock(spec=GitHubClient)
    github.list_pull_requests = AsyncMock(return_value=([], False))
    live = MagicMock(spec=DeploymentService)
    live.collect_deployment_events = AsyncMock(
        return_value=DeploymentCollectionResult(
            configured=False,
            configuration_message="not configured",
            events=[],
            retrieval_succeeded=False,
            requests_used=1,
        )
    )
    service = EngineeringMetricsService(
        github, settings, deployment_service=live, sqlite_provider=provider
    )
    try:
        await service.get_engineering_metrics(
            "acme", "x", from_raw="2026-10-01", to_raw="2026-10-08"
        )
        assert live.collect_deployment_events.await_count == 1
    finally:
        shutdown_db()


@pytest.mark.asyncio
async def test_partial_sync_marks_ops_incomplete(prepared) -> None:
    session = get_session_factory()()
    try:
        status = session.scalar(select(SyncEntityStatus))
        status.completeness = "partial"
        checkpoint = session.scalar(select(SyncCheckpoint))
        checkpoint.cursor_json = {"incomplete": True}
        session.commit()
    finally:
        session.close()

    result = await prepared["service"].get_engineering_metrics(
        prepared["owner"],
        prepared["name"],
        from_raw="2026-10-01",
        to_raw="2026-10-08",
    )
    assert result.deployment_frequency.available is False
    assert result.production_deployment_failure_rate.available is False
    assert result.deployment_recovery_time.available is False
    assert result.deployment_completeness.production_sample_complete is False


@pytest.mark.asyncio
async def test_empty_catalogue_no_github_fallback_for_ops(tmp_path: Path) -> None:
    settings = _settings(tmp_path, analytics_read_from_sqlite=True)
    init_db(settings)
    Base.metadata.create_all(bind=get_engine())
    registry = WorkflowRegistryStore(settings)
    registry.save_entries(
        seed_icp_entries([], now=datetime.now(timezone.utc).isoformat())
    )
    provider = AnalyticsSqliteDataProvider(settings, registry)
    github = MagicMock(spec=GitHubClient)
    github.list_pull_requests = AsyncMock(return_value=([], False))
    live = MagicMock(spec=DeploymentService)
    live.collect_deployment_events = AsyncMock(
        return_value=DeploymentCollectionResult(
            configured=False,
            configuration_message="live not configured",
            events=[],
            retrieval_succeeded=False,
            requests_used=0,
        )
    )
    service = EngineeringMetricsService(
        github, settings, deployment_service=live, sqlite_provider=provider
    )
    try:
        result = await service.get_engineering_metrics(
            "missing", "repo", from_raw="2026-10-01", to_raw="2026-10-08"
        )
        assert result.deployment_frequency.available is False
        assert "SQLite catalogue" in (result.deployment_frequency.reason or "")
        assert result.production_deployment_failure_rate.available is False
    finally:
        shutdown_db()


@pytest.mark.asyncio
async def test_branch_mismatch_excluded(prepared) -> None:
    session = get_session_factory()()
    try:
        repo = session.scalar(
            select(Repository).where(
                Repository.full_name == prepared["prod_fe"].repository_full_name
            )
        )
        stamp = _naive_utc(datetime(2026, 10, 6, 12, 0, 0, tzinfo=timezone.utc))
        session.add(
            WorkflowRun(
                github_run_id=99,
                repository_id=repo.id,
                head_sha="f" * 40,
                head_branch="wrong-branch",
                status="completed",
                conclusion="success",
                path=prepared["prod_fe"].workflow_path,
                completed_at=stamp,
                created_at=stamp,
            )
        )
        session.commit()
    finally:
        session.close()

    result = await prepared["service"].get_engineering_metrics(
        prepared["owner"],
        prepared["name"],
        from_raw="2026-10-01",
        to_raw="2026-10-08",
    )
    assert result.deployment_frequency.value == 3


@pytest.mark.asyncio
async def test_inclusive_exclusive_boundaries(prepared) -> None:
    result = await prepared["service"].get_engineering_metrics(
        prepared["owner"],
        prepared["name"],
        from_raw="2026-10-05",
        to_raw="2026-10-06",
    )
    assert result.deployment_frequency.available is True
    assert result.deployment_frequency.value == 1


@pytest.mark.asyncio
async def test_event_run_id_dedupe(prepared) -> None:
    """Provider dedupes by run_id even if duplicate normalized events appear."""
    provider = prepared["provider"]
    result = provider.collect_normalized_deployments(
        owner=prepared["owner"],
        repo=prepared["name"],
        environment="production",
    )
    run_ids = [e.run_id for e in result.events]
    assert len(run_ids) == len(set(run_ids))


@pytest.mark.asyncio
async def test_unmatched_recovery_when_no_later_success(prepared) -> None:
    session = get_session_factory()()
    try:
        # Remove all successes after the failure so it cannot recover.
        for run_id in (4, 5):
            row = session.scalar(
                select(WorkflowRun).where(WorkflowRun.github_run_id == run_id)
            )
            if row is not None:
                session.delete(row)
        session.commit()
    finally:
        session.close()

    result = await prepared["service"].get_engineering_metrics(
        prepared["owner"],
        prepared["name"],
        from_raw="2026-10-01",
        to_raw="2026-10-08",
    )
    recovery = result.deployment_recovery_time
    assert recovery.unmatched_failures >= 1
    assert recovery.sample_complete is False

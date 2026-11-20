"""Phase 7.8 — controlled SQLite analytics cutover support."""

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
from app.db.models import Repository
from app.db.models.sync import SyncCheckpoint, SyncEntityStatus
from app.db.session import get_engine, get_session_factory, init_db, shutdown_db
from app.schemas.repository import CatalogueRepository, UnifiedRepositoryCatalogue
from app.services.analytics_cutover_readiness import (
    PROPOSED_MAX_STALENESS_HOURS,
    AnalyticsCutoverReadinessService,
)
from app.services.analytics_service import AnalyticsService
from app.services.analytics_sqlite_cutover import (
    MIXED_SOURCE_WARNING,
    describe_cutover_scope,
    uses_sqlite_catalogue_fully,
    uses_sqlite_for_repository,
    uses_sqlite_org_discovery,
)
from app.services.analytics_sqlite_provider import AnalyticsSqliteDataProvider
from app.services.catalogue_persistence_service import CataloguePersistenceService
from app.services.credential_store import CredentialStore, StoredGitHubConnection
from app.services.deployment_service import DeploymentCollectionResult, DeploymentService
from app.services.engineering_metrics_service import EngineeringMetricsService
from app.services.organisation_metrics_service import OrganisationMetricsService
from app.services.unified_catalogue_service import UnifiedCatalogueService
from app.services.unified_engineering_metrics_service import (
    UnifiedEngineeringMetricsService,
)
from app.services.unified_pr_analytics_service import UnifiedPrAnalyticsService
from app.schemas.unified_engineering_metrics import UnifiedRepositoryMetricResult
from app.schemas.engineering_metrics import (
    CodeChurnMetric,
    ComponentDeploymentCounts,
    DeploymentFrequencyMetric,
    DeploymentRecoveryTimeMetric,
    EngineeringMetricsLimits,
    EngineeringMetricsResponse,
    FileRevisitRateMetric,
    LeadTimeForChangesMetric,
    ProductionDeploymentFailureRateMetric,
)
from app.schemas.deployments import DeploymentCompleteness, DeploymentRequestLimits


def _settings(tmp_path: Path, **overrides: Any) -> Settings:
    values = {
        "credentials_encryption_key": Fernet.generate_key().decode(),
        "credentials_file_path": str(tmp_path / "github_connection.enc"),
        "workflow_registry_file_path": str(tmp_path / "deployment_workflow_registry.enc"),
        "database_file_path": str(tmp_path / "nexora.db"),
        "workflow_registry_use_database": False,
        "analytics_read_from_sqlite": False,
        "analytics_sqlite_parity_compare": False,
        "analytics_sqlite_repository_allowlist": "",
        "analytics_sqlite_organisation_allowlist": "",
        "github_api_transient_retries": 0,
    }
    values.update(overrides)
    return Settings(**values)


def test_defaults_remain_safe() -> None:
    assert Settings.model_fields["analytics_read_from_sqlite"].default is False
    assert Settings.model_fields["analytics_sqlite_parity_compare"].default is False
    assert Settings.model_fields["analytics_sqlite_repository_allowlist"].default == ""
    assert Settings.model_fields["analytics_sqlite_organisation_allowlist"].default == ""
    assert Settings.model_fields["analytics_sqlite_max_staleness_hours"].default is None
    assert PROPOSED_MAX_STALENESS_HOURS == 72


def test_flag_off_ignores_allowlist(tmp_path: Path) -> None:
    settings = _settings(
        tmp_path,
        analytics_read_from_sqlite=False,
        analytics_sqlite_repository_allowlist="acme/widgets",
    )
    assert uses_sqlite_for_repository(settings, "acme", "widgets") is False
    assert uses_sqlite_catalogue_fully(settings) is False
    assert describe_cutover_scope(settings).mode == "off"


def test_flag_on_empty_allowlist_is_full_mode(tmp_path: Path) -> None:
    settings = _settings(tmp_path, analytics_read_from_sqlite=True)
    assert uses_sqlite_for_repository(settings, "acme", "widgets") is True
    assert uses_sqlite_for_repository(settings, "other", "repo") is True
    assert uses_sqlite_catalogue_fully(settings) is True
    assert describe_cutover_scope(settings).mode == "all"


def test_scoped_repository_allowlist(tmp_path: Path) -> None:
    settings = _settings(
        tmp_path,
        analytics_read_from_sqlite=True,
        analytics_sqlite_repository_allowlist="Acme/Widgets, beta/tools",
    )
    assert uses_sqlite_for_repository(settings, "acme", "widgets") is True
    assert uses_sqlite_for_repository(settings, "beta", "tools") is True
    assert uses_sqlite_for_repository(settings, "acme", "other") is False
    assert uses_sqlite_catalogue_fully(settings) is False
    assert describe_cutover_scope(settings).mode == "scoped"


def test_organisation_allowlist(tmp_path: Path) -> None:
    settings = _settings(
        tmp_path,
        analytics_read_from_sqlite=True,
        analytics_sqlite_organisation_allowlist="acme",
    )
    assert uses_sqlite_for_repository(settings, "acme", "widgets") is True
    assert uses_sqlite_for_repository(settings, "other", "x") is False
    assert uses_sqlite_org_discovery(settings, "acme") is True
    assert uses_sqlite_org_discovery(settings, "other") is False


def test_rollback_hint_preserves_data_message(tmp_path: Path) -> None:
    settings = _settings(tmp_path, analytics_read_from_sqlite=True)
    hint = describe_cutover_scope(settings).rollback_hint
    assert "false" in hint.lower()
    assert "deleting" in hint.lower() or "without deleting" in hint.lower()


@pytest.mark.asyncio
async def test_unselected_repo_uses_live_path(tmp_path: Path) -> None:
    settings = _settings(
        tmp_path,
        analytics_read_from_sqlite=True,
        analytics_sqlite_repository_allowlist="acme/selected",
    )
    github = MagicMock(spec=GitHubClient)
    github.list_pull_requests = AsyncMock(return_value=([], False))
    github.get_pull_request = AsyncMock(return_value={})
    github.list_pull_request_reviews = AsyncMock(return_value=([], False))
    github.list_issue_timeline = AsyncMock(return_value=([], False))
    github.aclose = AsyncMock()
    service = AnalyticsService(github, settings)
    result = await service.get_pr_workflow_analytics(
        "acme",
        "live-only",
        from_raw="2024-06-01",
        to_raw="2024-06-08",
        as_of=datetime(2024, 6, 8, tzinfo=timezone.utc),
    )
    assert result.data_freshness == "live_github"
    github.list_pull_requests.assert_awaited()


@pytest.mark.asyncio
async def test_selected_repo_uses_sqlite_without_github(tmp_path: Path) -> None:
    settings = _settings(
        tmp_path,
        analytics_read_from_sqlite=True,
        analytics_sqlite_repository_allowlist="acme/widgets",
    )
    init_db(settings)
    Base.metadata.create_all(bind=get_engine())
    store = CredentialStore(settings)
    connection = store.add_connection(
        StoredGitHubConnection(
            organisation="acme",
            personal_access_token="github_pat_phase78_do_not_leak",
            account_login="octocat",
            membership_verified=True,
        )
    )
    session = get_session_factory()()
    try:
        CataloguePersistenceService().persist_discovered_catalogue(
            session,
            UnifiedRepositoryCatalogue(
                repositories=[
                    CatalogueRepository(
                        id=7801,
                        name="widgets",
                        full_name="acme/widgets",
                        owner_login="acme",
                        accessible_via=[connection.connection_id],
                        organisations=["acme"],
                    )
                ],
                total_repositories=1,
                discovery_complete=True,
            ),
            [connection],
        )
        session.commit()
        repo = session.scalar(
            select(Repository).where(Repository.full_name == "acme/widgets")
        )
        assert repo is not None
        repo_id = repo.id
        session.add(
            SyncEntityStatus(
                repository_id=repo_id,
                entity_type="pull_requests",
                completeness="complete",
                last_success_at=datetime.now(timezone.utc),
                last_attempt_at=datetime.now(timezone.utc),
                rows_upserted=0,
            )
        )
        session.add(
            SyncCheckpoint(
                scope_type="repository",
                scope_key="acme/widgets",
                entity_type="pull_requests",
                cursor_json={"incomplete": False},
                watermark_at=datetime.now(timezone.utc),
                updated_at=datetime.now(timezone.utc),
            )
        )
        for entity in (
            "pull_request_reviews",
            "pull_request_timeline_events",
            "pull_request_files",
        ):
            session.add(
                SyncEntityStatus(
                    repository_id=repo_id,
                    entity_type=entity,
                    completeness="complete",
                    last_success_at=datetime.now(timezone.utc),
                    last_attempt_at=datetime.now(timezone.utc),
                    rows_upserted=0,
                )
            )
            session.add(
                SyncCheckpoint(
                    scope_type="repository",
                    scope_key="acme/widgets",
                    entity_type=entity,
                    cursor_json={"incomplete": False},
                    watermark_at=datetime.now(timezone.utc),
                    updated_at=datetime.now(timezone.utc),
                )
            )
        session.commit()
    finally:
        session.close()

    github = MagicMock(spec=GitHubClient)
    github.list_pull_requests = AsyncMock(
        side_effect=AssertionError("selected repo must not call GitHub")
    )
    provider = AnalyticsSqliteDataProvider(settings)
    service = AnalyticsService(github, settings, sqlite_provider=provider)
    try:
        result = await service.get_pr_workflow_analytics(
            "acme",
            "widgets",
            from_raw="2024-06-01",
            to_raw="2024-06-08",
            as_of=datetime(2024, 6, 8, tzinfo=timezone.utc),
        )
        assert result.data_freshness == "sqlite"
        github.list_pull_requests.assert_not_called()
    finally:
        shutdown_db()


@pytest.mark.asyncio
async def test_sqlite_catalogue_miss_does_not_fallback(tmp_path: Path) -> None:
    settings = _settings(
        tmp_path,
        analytics_read_from_sqlite=True,
        analytics_sqlite_repository_allowlist="missing/repo",
    )
    init_db(settings)
    Base.metadata.create_all(bind=get_engine())
    github = MagicMock(spec=GitHubClient)
    live = MagicMock(spec=DeploymentService)
    live.collect_deployment_events = AsyncMock(
        side_effect=AssertionError("must not fall back to live deployments")
    )
    provider = AnalyticsSqliteDataProvider(settings)
    service = EngineeringMetricsService(
        github, settings, deployment_service=live, sqlite_provider=provider
    )
    try:
        result = await service.get_engineering_metrics(
            "missing", "repo", from_raw="2024-06-01", to_raw="2024-06-08"
        )
        assert result.data_freshness == "sqlite"
        assert result.deployment_frequency.available is False
        live.collect_deployment_events.assert_not_awaited()
    finally:
        shutdown_db()


def test_readiness_incomplete_blocks_family(tmp_path: Path) -> None:
    settings = _settings(tmp_path, analytics_read_from_sqlite=True)
    init_db(settings)
    Base.metadata.create_all(bind=get_engine())
    store = CredentialStore(settings)
    connection = store.add_connection(
        StoredGitHubConnection(
            organisation="acme",
            personal_access_token="github_pat_phase78_ready_do_not_leak",
            account_login="octocat",
            membership_verified=True,
        )
    )
    session = get_session_factory()()
    try:
        CataloguePersistenceService().persist_discovered_catalogue(
            session,
            UnifiedRepositoryCatalogue(
                repositories=[
                    CatalogueRepository(
                        id=7802,
                        name="widgets",
                        full_name="acme/widgets",
                        owner_login="acme",
                        accessible_via=[connection.connection_id],
                        organisations=["acme"],
                    )
                ],
                total_repositories=1,
                discovery_complete=True,
            ),
            [connection],
        )
        session.commit()
    finally:
        session.close()

    readiness = AnalyticsCutoverReadinessService(settings)
    try:
        report = readiness.assess_repository(
            "acme",
            "widgets",
            metric_families=["throughput", "cycle_time"],
        )
        assert report.in_catalogue is True
        assert report.has_connection_mapping is True
        throughput = next(f for f in report.families if f.metric_family == "throughput")
        cycle = next(f for f in report.families if f.metric_family == "cycle_time")
        assert throughput.ready is False  # missing pull_requests sync
        assert cycle.ready is False
        assert "pull_requests" in throughput.blocking_entities
        assert "pull_request_timeline_events" in cycle.blocking_entities
        # File revisit not requested — must not appear as a blocker for throughput.
        assert "pull_request_files" not in throughput.blocking_entities
    finally:
        shutdown_db()


def test_readiness_empty_complete_distinct_from_missing(tmp_path: Path) -> None:
    settings = _settings(tmp_path, analytics_read_from_sqlite=True)
    init_db(settings)
    Base.metadata.create_all(bind=get_engine())
    store = CredentialStore(settings)
    connection = store.add_connection(
        StoredGitHubConnection(
            organisation="acme",
            personal_access_token="github_pat_phase78_empty_do_not_leak",
            account_login="octocat",
            membership_verified=True,
        )
    )
    session = get_session_factory()()
    try:
        CataloguePersistenceService().persist_discovered_catalogue(
            session,
            UnifiedRepositoryCatalogue(
                repositories=[
                    CatalogueRepository(
                        id=7803,
                        name="empty",
                        full_name="acme/empty",
                        owner_login="acme",
                        accessible_via=[connection.connection_id],
                        organisations=["acme"],
                    )
                ],
                total_repositories=1,
                discovery_complete=True,
            ),
            [connection],
        )
        session.commit()
        repo = session.scalar(
            select(Repository).where(Repository.full_name == "acme/empty")
        )
        assert repo is not None
        session.add(
            SyncEntityStatus(
                repository_id=repo.id,
                entity_type="pull_requests",
                completeness="complete",
                last_success_at=datetime.now(timezone.utc),
                last_attempt_at=datetime.now(timezone.utc),
                rows_upserted=0,
            )
        )
        session.add(
            SyncCheckpoint(
                scope_type="repository",
                scope_key="acme/empty",
                entity_type="pull_requests",
                cursor_json={"incomplete": False},
                watermark_at=datetime.now(timezone.utc),
                updated_at=datetime.now(timezone.utc),
            )
        )
        session.commit()
    finally:
        session.close()

    readiness = AnalyticsCutoverReadinessService(settings)
    try:
        missing = readiness.assess_repository(
            "nope", "missing", metric_families=["throughput"]
        )
        assert missing.in_catalogue is False
        assert missing.ready_for_requested_families is False

        empty_complete = readiness.assess_repository(
            "acme", "empty", metric_families=["throughput"]
        )
        assert empty_complete.in_catalogue is True
        family = empty_complete.families[0]
        assert family.ready is True
        assert empty_complete.ready_for_requested_families is True
    finally:
        shutdown_db()


def _metrics(full_name: str) -> EngineeringMetricsResponse:
    owner, _, name = full_name.partition("/")
    range_from = datetime(2024, 6, 1, tzinfo=timezone.utc)
    range_to = datetime(2024, 6, 30, tzinfo=timezone.utc)
    return EngineeringMetricsResponse(
        owner=owner,
        repo=name,
        repository_full_name=full_name,
        configured=True,
        range_from=range_from,
        range_to=range_to,
        as_of=range_to,
        data_freshness="sqlite",
        deployment_frequency=DeploymentFrequencyMetric(
            available=True,
            value=1.0,
            period_from=range_from,
            period_to=range_to,
            period_days=29.0,
            by_component=ComponentDeploymentCounts(frontend=1, backend=0, total=1),
            sample_complete=True,
        ),
        lead_time_for_changes=LeadTimeForChangesMetric(
            available=False, value=None, sample_count=0, sample_complete=True
        ),
        production_deployment_failure_rate=ProductionDeploymentFailureRateMetric(
            available=False, value=None, sample_complete=True
        ),
        deployment_recovery_time=DeploymentRecoveryTimeMetric(
            available=False, value=None, sample_complete=True
        ),
        code_churn=CodeChurnMetric(
            available=True,
            value=0.0,
            total_churn=0.0,
            eligible_pr_count=0,
            measured_pr_count=0,
            sample_complete=True,
        ),
        file_revisit_rate=FileRevisitRateMetric(
            available=True,
            value=0.0,
            unique_files_touched=0,
            unique_files_revisited=0,
            revisit_window_days=30,
            sample_complete=True,
        ),
        deployment_limits=DeploymentRequestLimits(
            max_pages_per_workflow=5,
            max_runs_per_workflow=500,
            github_per_page=100,
            github_requests_used=0,
        ),
        deployment_completeness=DeploymentCompleteness(sample_complete=True),
        limits=EngineeringMetricsLimits(
            baseline_lookback_days=90,
            max_compares_per_request=20,
            max_supporting_commits=50,
            max_commit_pr_lookups=10,
            github_requests_used=0,
        ),
    )


@pytest.mark.asyncio
async def test_unified_mixed_sources_reported(tmp_path: Path) -> None:
    settings = _settings(
        tmp_path,
        analytics_read_from_sqlite=True,
        analytics_sqlite_repository_allowlist="acme/sqlite-repo",
    )
    integration = MagicMock()
    catalogue = MagicMock(spec=UnifiedCatalogueService)
    catalogue.resolve_catalogue_for_analytics = AsyncMock(
        return_value=UnifiedRepositoryCatalogue(
            repositories=[
                CatalogueRepository(
                    id=1,
                    name="sqlite-repo",
                    full_name="acme/sqlite-repo",
                    owner_login="acme",
                    accessible_via=["c1"],
                    organisations=["acme"],
                ),
                CatalogueRepository(
                    id=2,
                    name="live-repo",
                    full_name="acme/live-repo",
                    owner_login="acme",
                    accessible_via=["c1"],
                    organisations=["acme"],
                ),
            ],
            total_repositories=2,
            discovery_complete=True,
        )
    )
    service = UnifiedEngineeringMetricsService(
        settings, integration, catalogue, max_concurrency=2
    )

    async def _failover(repo: CatalogueRepository, **_: Any) -> UnifiedRepositoryMetricResult:
        return UnifiedRepositoryMetricResult(
            full_name=repo.full_name,
            owner_login=repo.owner_login,
            name=repo.name,
            configured=True,
            status="success",
            connection_id="c1" if repo.name == "live-repo" else None,
            metrics=_metrics(repo.full_name),
        )

    service._analyse_repository_with_failover = _failover  # type: ignore[method-assign]
    result = await service.get_unified_engineering_metrics(
        from_raw="2024-06-01",
        to_raw="2024-06-30",
        organisation="acme",
    )
    assert result.data_freshness == "mixed"
    assert any(MIXED_SOURCE_WARNING in w for w in result.warnings)


@pytest.mark.asyncio
async def test_rollback_restores_live_mode(tmp_path: Path) -> None:
    settings_on = _settings(
        tmp_path,
        analytics_read_from_sqlite=True,
        analytics_sqlite_repository_allowlist="acme/widgets",
    )
    settings_off = _settings(
        tmp_path,
        analytics_read_from_sqlite=False,
        analytics_sqlite_repository_allowlist="acme/widgets",
    )
    assert uses_sqlite_for_repository(settings_on, "acme", "widgets") is True
    assert uses_sqlite_for_repository(settings_off, "acme", "widgets") is False

    github = MagicMock(spec=GitHubClient)
    github.list_pull_requests = AsyncMock(return_value=([], False))
    github.get_pull_request = AsyncMock(return_value={})
    github.list_pull_request_reviews = AsyncMock(return_value=([], False))
    github.list_issue_timeline = AsyncMock(return_value=([], False))
    service = AnalyticsService(github, settings_off)
    result = await service.get_pr_workflow_analytics(
        "acme",
        "widgets",
        from_raw="2024-06-01",
        to_raw="2024-06-08",
        as_of=datetime(2024, 6, 8, tzinfo=timezone.utc),
    )
    assert result.data_freshness == "live_github"
    github.list_pull_requests.assert_awaited()


@pytest.mark.asyncio
async def test_scoped_catalogue_uses_live_discovery(tmp_path: Path) -> None:
    settings = _settings(
        tmp_path,
        analytics_read_from_sqlite=True,
        analytics_sqlite_repository_allowlist="acme/widgets",
    )
    integration = MagicMock()
    service = UnifiedCatalogueService(settings, integration)
    service.get_persisted_catalogue_for_analytics = AsyncMock(  # type: ignore[method-assign]
        side_effect=AssertionError("scoped mode must not use full SQLite catalogue")
    )
    service.get_catalogue = AsyncMock(  # type: ignore[method-assign]
        return_value=UnifiedRepositoryCatalogue(
            repositories=[],
            total_repositories=0,
            discovery_complete=True,
        )
    )
    await service.resolve_catalogue_for_analytics()
    service.get_catalogue.assert_awaited_once()

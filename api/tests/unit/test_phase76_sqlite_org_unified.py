"""Phase 7.6 — Organisation and unified analytics SQLite orchestration."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from cryptography.fernet import Fernet

from app.clients.github_client import GitHubClient
from app.core.config import Settings
from app.db.base import Base
from app.db.session import get_engine, get_session_factory, init_db, shutdown_db
from app.schemas.deployments import (
    DeploymentCompleteness,
    DeploymentRequestLimits,
    NormalizedDeploymentEvent,
)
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
from app.schemas.repository import (
    CatalogueRepository,
    OrganisationRepositoryDiscovery,
    RepositoryExclusionCounts,
    RepositorySummary,
    UnifiedRepositoryCatalogue,
)
from app.services.analytics_sqlite_provider import AnalyticsSqliteDataProvider
from app.services.catalogue_persistence_service import CataloguePersistenceService
from app.services.credential_store import CredentialStore, StoredGitHubConnection
from app.services.deployment_service import DeploymentService
from app.services.github_integration_service import GitHubIntegrationService
from app.services.organisation_metrics_service import OrganisationMetricsService
from app.services.unified_catalogue_service import UnifiedCatalogueService
from app.services.unified_engineering_metrics_service import (
    UnifiedEngineeringMetricsService,
)
from app.services.unified_pr_analytics_service import UnifiedPrAnalyticsService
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
        "github_api_transient_retries": 0,
    }
    values.update(overrides)
    return Settings(**values)


def _naive(stamp: datetime) -> datetime:
    return stamp.replace(tzinfo=None) if stamp.tzinfo else stamp


def _repo_summary(
    full_name: str,
    *,
    repo_id: int = 1,
    archived: bool = False,
    fork: bool = False,
    disabled: bool = False,
) -> RepositorySummary:
    owner, _, name = full_name.partition("/")
    return RepositorySummary(
        id=repo_id,
        name=name,
        full_name=full_name,
        owner_login=owner,
        archived=archived,
        fork=fork,
        disabled=disabled,
    )


def _catalogue_repo(
    full_name: str,
    *,
    repo_id: int,
    accessible_via: list[str],
    organisations: list[str] | None = None,
    archived: bool = False,
    fork: bool = False,
) -> CatalogueRepository:
    owner, _, name = full_name.partition("/")
    return CatalogueRepository(
        id=repo_id,
        name=name,
        full_name=full_name,
        owner_login=owner,
        archived=archived,
        fork=fork,
        disabled=False,
        accessible_via=accessible_via,
        organisations=organisations or [owner],
    )


def _limits() -> EngineeringMetricsLimits:
    return EngineeringMetricsLimits(
        baseline_lookback_days=90,
        max_compares_per_request=20,
        max_supporting_commits=50,
        max_commit_pr_lookups=10,
        github_requests_used=0,
        truncated=False,
    )


def _metrics(
    full_name: str,
    *,
    configured: bool = True,
    df_complete: bool = True,
    df_value: float = 1.0,
    churn_complete: bool = True,
) -> EngineeringMetricsResponse:
    owner, _, name = full_name.partition("/")
    range_from = datetime(2024, 6, 1, tzinfo=timezone.utc)
    range_to = datetime(2024, 6, 30, tzinfo=timezone.utc)
    return EngineeringMetricsResponse(
        owner=owner,
        repo=name,
        repository_full_name=full_name,
        configured=configured,
        range_from=range_from,
        range_to=range_to,
        as_of=range_to,
        deployment_frequency=DeploymentFrequencyMetric(
            available=configured,
            value=df_value if configured else None,
            period_from=range_from,
            period_to=range_to,
            period_days=29.0,
            frequency_per_day=(df_value / 29.0) if configured else None,
            by_component=ComponentDeploymentCounts(
                frontend=int(df_value), backend=0, total=int(df_value)
            ),
            deployment_ids=[f"{full_name}/actions/{int(df_value)}"] if configured else [],
            sample_complete=df_complete,
        ),
        lead_time_for_changes=LeadTimeForChangesMetric(
            available=False,
            value=None,
            sample_count=0,
            sample_complete=True,
            reason="No qualifying lead-time hours.",
        ),
        production_deployment_failure_rate=ProductionDeploymentFailureRateMetric(
            available=False,
            value=None,
            sample_complete=True,
            reason="No completed production deployments.",
        ),
        deployment_recovery_time=DeploymentRecoveryTimeMetric(
            available=False,
            value=None,
            sample_complete=True,
            reason="No failed production deployments in the reporting period.",
        ),
        change_failure_rate=ProductionDeploymentFailureRateMetric(
            available=False,
            value=None,
            sample_complete=True,
        ),
        failed_deployment_recovery_time=DeploymentRecoveryTimeMetric(
            available=False,
            value=None,
            sample_complete=True,
        ),
        code_churn=CodeChurnMetric(
            available=True,
            value=0.0,
            total_churn=0.0,
            eligible_pr_count=0,
            measured_pr_count=0,
            missing_size_pr_count=0,
            sample_complete=churn_complete,
        ),
        file_revisit_rate=FileRevisitRateMetric(
            available=True,
            value=0.0,
            unique_files_touched=0,
            unique_files_revisited=0,
            revisit_window_days=30,
            sample_complete=True,
        ),
        production_deployments=[],
        deployment_limits=DeploymentRequestLimits(
            max_pages_per_workflow=5,
            max_runs_per_workflow=500,
            github_per_page=100,
            github_requests_used=0,
        ),
        deployment_completeness=DeploymentCompleteness(sample_complete=df_complete),
        limits=_limits(),
        warnings=[],
        data_freshness="sqlite",
    )


@pytest.fixture
def multi_pat_catalogue(tmp_path: Path):
    """Two PATs map to the same repository; catalogue stores it once."""
    settings = _settings(tmp_path)
    init_db(settings)
    Base.metadata.create_all(bind=get_engine())
    store = CredentialStore(settings)
    c1 = store.add_connection(
        StoredGitHubConnection(
            organisation="acme",
            personal_access_token="github_pat_phase76_a_do_not_leak",
            account_login="alice",
            membership_verified=True,
        )
    )
    c2 = store.add_connection(
        StoredGitHubConnection(
            organisation="acme",
            personal_access_token="github_pat_phase76_b_do_not_leak",
            account_login="bob",
            membership_verified=True,
        )
    )
    session = get_session_factory()()
    try:
        CataloguePersistenceService().persist_discovered_catalogue(
            session,
            UnifiedRepositoryCatalogue(
                repositories=[
                    _catalogue_repo(
                        "acme/widgets",
                        repo_id=7601,
                        accessible_via=[c1.connection_id, c2.connection_id],
                        organisations=["acme"],
                    ),
                    _catalogue_repo(
                        "acme/gadgets",
                        repo_id=7602,
                        accessible_via=[c1.connection_id],
                        organisations=["acme"],
                    ),
                    _catalogue_repo(
                        "other/ignore-me",
                        repo_id=7603,
                        accessible_via=[c2.connection_id],
                        organisations=["other"],
                    ),
                    _catalogue_repo(
                        "acme/archived-repo",
                        repo_id=7604,
                        accessible_via=[c1.connection_id],
                        organisations=["acme"],
                        archived=True,
                    ),
                ],
                total_repositories=4,
                discovery_complete=True,
            ),
            [c1, c2],
        )
        session.commit()
    finally:
        session.close()

    integration = MagicMock(spec=GitHubIntegrationService)
    catalogue = UnifiedCatalogueService(settings, integration)
    try:
        yield {
            "settings": settings,
            "catalogue": catalogue,
            "c1": c1.connection_id,
            "c2": c2.connection_id,
        }
    finally:
        shutdown_db()


@pytest.mark.asyncio
async def test_persisted_catalogue_dedupes_and_skips_github(multi_pat_catalogue) -> None:
    catalogue: UnifiedCatalogueService = multi_pat_catalogue["catalogue"]
    integration = catalogue._integration
    integration._load_connections = MagicMock(
        side_effect=AssertionError("live connections must not load in SQLite analytics")
    )

    result = await catalogue.get_persisted_catalogue_for_analytics()
    assert result.discovery_complete is True
    assert result.truncated is False
    names = [r.full_name for r in result.repositories]
    assert names.count("acme/widgets") == 1
    widgets = next(r for r in result.repositories if r.full_name == "acme/widgets")
    assert set(widgets.accessible_via) == {
        multi_pat_catalogue["c1"],
        multi_pat_catalogue["c2"],
    }
    assert len(result.repositories) == 4


@pytest.mark.asyncio
async def test_org_scoping_excludes_other_org_and_archived(multi_pat_catalogue) -> None:
    settings = multi_pat_catalogue["settings"]
    github = MagicMock(spec=GitHubClient)
    github.organisation = "acme"
    github.list_organisation_repositories = AsyncMock(
        side_effect=AssertionError("live org discovery must not run in SQLite mode")
    )
    repos = MagicMock()
    repos.discover_organisation_repositories = AsyncMock(
        side_effect=AssertionError("live discover must not run in SQLite mode")
    )
    metrics = MagicMock()
    metrics.get_engineering_metrics = AsyncMock(
        side_effect=lambda owner, name, **_: _metrics(f"{owner}/{name}")
    )
    service = OrganisationMetricsService(
        github,
        settings,
        repository_service=repos,
        engineering_metrics_service=metrics,
        deployment_service=MagicMock(spec=DeploymentService),
        max_concurrency=2,
    )
    result = await service.get_organisation_engineering_metrics(
        from_raw="2024-06-01",
        to_raw="2024-06-30",
    )
    assert result.data_freshness == "sqlite"
    assert result.organisation == "acme"
    assert result.scope.repo_list_complete is True
    eligible = {r.full_name for r in result.eligible_repositories}
    assert eligible == {"acme/widgets", "acme/gadgets"}
    assert "other/ignore-me" not in eligible
    assert "acme/archived-repo" not in eligible
    assert result.scope.repos_succeeded == 2
    repos.discover_organisation_repositories.assert_not_called()
    github.list_organisation_repositories.assert_not_called()


@pytest.mark.asyncio
async def test_org_empty_complete_catalogue_vs_incomplete(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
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
            from_raw="2024-06-01",
            to_raw="2024-06-30",
        )
        assert result.scope.repo_list_complete is True
        assert result.scope.eligible_count == 0
        assert result.eligible_repositories == []
        assert result.data_freshness == "sqlite"
        assert result.deployment_frequency.available is False
    finally:
        shutdown_db()

    # Incomplete when database is not initialised.
    settings_no_db = _settings(tmp_path / "nodb")
    github = MagicMock(spec=GitHubClient)
    github.organisation = "acme"
    service = OrganisationMetricsService(
        github,
        settings_no_db,
        repository_service=MagicMock(),
        engineering_metrics_service=MagicMock(),
        deployment_service=MagicMock(spec=DeploymentService),
    )
    incomplete = await service.get_organisation_engineering_metrics(
        from_raw="2024-06-01",
        to_raw="2024-06-30",
    )
    assert incomplete.scope.repo_list_complete is False
    assert incomplete.data_freshness == "sqlite"
    assert any("must not fall back" in w for w in incomplete.warnings)


@pytest.mark.asyncio
async def test_org_partial_repo_keeps_org_incomplete(multi_pat_catalogue) -> None:
    settings = multi_pat_catalogue["settings"]
    github = MagicMock(spec=GitHubClient)
    github.organisation = "acme"

    async def _metrics_side_effect(owner: str, name: str, **_: Any):
        full = f"{owner}/{name}"
        if name == "gadgets":
            return _metrics(full, df_complete=False, churn_complete=False)
        return _metrics(full)

    metrics = MagicMock()
    metrics.get_engineering_metrics = AsyncMock(side_effect=_metrics_side_effect)
    service = OrganisationMetricsService(
        github,
        settings,
        repository_service=MagicMock(),
        engineering_metrics_service=metrics,
        deployment_service=MagicMock(spec=DeploymentService),
        max_concurrency=2,
    )
    result = await service.get_organisation_engineering_metrics(
        from_raw="2024-06-01",
        to_raw="2024-06-30",
    )
    statuses = {item.full_name: item.status for item in result.repositories}
    assert statuses["acme/widgets"] == "success"
    assert statuses["acme/gadgets"] == "partial"
    assert result.scope.repos_partial == 1
    assert result.deployment_frequency.sample_complete is False


@pytest.mark.asyncio
async def test_org_deployments_sqlite_no_github(multi_pat_catalogue) -> None:
    settings = multi_pat_catalogue["settings"]
    registry = WorkflowRegistryStore(settings)
    github = MagicMock(spec=GitHubClient)
    github.organisation = "acme"
    deployments = MagicMock(spec=DeploymentService)
    deployments.collect_deployment_events = AsyncMock(
        side_effect=AssertionError("live deployment collect must not run in SQLite mode")
    )
    provider = MagicMock(spec=AnalyticsSqliteDataProvider)
    stamp = datetime(2024, 6, 10, 12, 0, tzinfo=timezone.utc)
    from app.core.deployment_workflows import DeploymentWorkflowConfig
    from app.services.analytics_sqlite_provider import (
        EntitySyncFreshness,
        SqliteDeploymentQueryResult,
    )

    provider.collect_normalized_deployments = MagicMock(
        return_value=SqliteDeploymentQueryResult(
            repository=MagicMock(),
            configured=True,
            configuration_message=None,
            events=[
                NormalizedDeploymentEvent(
                    deployment_id="acme/widgets/actions/76001",
                    repository_full_name="acme/widgets",
                    repository_owner="acme",
                    repository_name="widgets",
                    workflow_name="Deploy",
                    workflow_path=".github/workflows/deploy.yml",
                    run_id=76001,
                    environment="production",
                    component="frontend",
                    status="success",
                    head_sha="a" * 40,
                    head_branch="main",
                    completed_at=stamp,
                    created_at=stamp,
                    updated_at=stamp,
                    run_started_at=stamp,
                )
            ],
            eligible_workflows=[
                DeploymentWorkflowConfig(
                    repository_full_name="acme/widgets",
                    workflow_path=".github/workflows/deploy.yml",
                    workflow_filename="deploy.yml",
                    workflow_name="Deploy",
                    environment="production",
                    component="frontend",
                    expected_branch="main",
                )
            ],
            workflow_runs_loaded=1,
            sync_status=EntitySyncFreshness(
                entity_type="workflow_runs",
                completeness="complete",
                cursor_incomplete=False,
                last_success_at=stamp,
                last_attempt_at=stamp,
            ),
            notes=[],
            data_incomplete=False,
            data_missing=False,
        )
    )

    service = OrganisationMetricsService(
        github,
        settings,
        repository_service=MagicMock(),
        engineering_metrics_service=MagicMock(),
        deployment_service=deployments,
        registry_store=registry,
        sqlite_provider=provider,
        max_concurrency=2,
    )
    service._is_repository_configured = MagicMock(  # type: ignore[method-assign]
        side_effect=lambda owner, name: f"{owner}/{name}" == "acme/widgets"
    )

    result = await service.get_organisation_deployment_history(
        from_raw="2024-06-01",
        to_raw="2024-06-30",
    )
    assert result.data_freshness == "sqlite"
    assert result.rate_limited is False
    deployments.collect_deployment_events.assert_not_called()
    provider.collect_normalized_deployments.assert_called()
    widgets = next(r for r in result.repositories if r.full_name == "acme/widgets")
    assert widgets.status == "success"
    assert widgets.event_count == 1
    assert result.total_matched == 1
    # Unconfigured eligible repos are recorded without GitHub calls.
    assert any(r.status == "unconfigured" for r in result.repositories)


@pytest.mark.asyncio
async def test_unified_engineering_sqlite_dedupe_and_no_pat(
    multi_pat_catalogue,
) -> None:
    settings = multi_pat_catalogue["settings"]
    catalogue = multi_pat_catalogue["catalogue"]
    integration = MagicMock(spec=GitHubIntegrationService)
    integration.build_client_for = MagicMock(
        side_effect=AssertionError("PAT fan-out must not run in SQLite mode")
    )
    service = UnifiedEngineeringMetricsService(
        settings, integration, catalogue, max_concurrency=2
    )

    from app.schemas.unified_engineering_metrics import UnifiedRepositoryMetricResult

    async def _analyse(repo: CatalogueRepository, **_: Any) -> UnifiedRepositoryMetricResult:
        return UnifiedRepositoryMetricResult(
            full_name=repo.full_name,
            owner_login=repo.owner_login,
            name=repo.name,
            configured=True,
            status="success",
            connection_id=None,
            metrics=_metrics(repo.full_name),
            warnings=[],
        )

    service._analyse_repository_from_sqlite = _analyse  # type: ignore[method-assign]

    result = await service.get_unified_engineering_metrics(
        from_raw="2024-06-01",
        to_raw="2024-06-30",
        organisation="acme",
    )
    assert result.data_freshness == "sqlite"
    names = [r.full_name for r in result.repositories]
    assert names.count("acme/widgets") == 1
    # Unified org filter includes archived catalogue rows (org discovery excludes them).
    assert set(names) == {"acme/widgets", "acme/gadgets", "acme/archived-repo"}
    integration.build_client_for.assert_not_called()
    assert result.scope.catalogue_discovery_complete is True
    assert result.scope.selected_repository_count == 3


@pytest.mark.asyncio
async def test_unified_engineering_failed_repo_keeps_partial(
    multi_pat_catalogue,
) -> None:
    settings = multi_pat_catalogue["settings"]
    catalogue = multi_pat_catalogue["catalogue"]
    integration = MagicMock(spec=GitHubIntegrationService)
    service = UnifiedEngineeringMetricsService(
        settings, integration, catalogue, max_concurrency=2
    )
    from app.schemas.unified_engineering_metrics import UnifiedRepositoryMetricResult

    async def _analyse(repo: CatalogueRepository, **_: Any) -> UnifiedRepositoryMetricResult:
        if repo.name == "gadgets":
            return UnifiedRepositoryMetricResult(
                full_name=repo.full_name,
                owner_login=repo.owner_login,
                name=repo.name,
                configured=True,
                status="failed",
                error_code="sqlite_error",
                error_message="boom",
            )
        return UnifiedRepositoryMetricResult(
            full_name=repo.full_name,
            owner_login=repo.owner_login,
            name=repo.name,
            configured=True,
            status="success",
            metrics=_metrics(repo.full_name),
        )

    service._analyse_repository_from_sqlite = _analyse  # type: ignore[method-assign]
    result = await service.get_unified_engineering_metrics(
        from_raw="2024-06-01",
        to_raw="2024-06-30",
        organisation="acme",
    )
    assert result.partial is True
    assert result.sample_complete is False
    assert result.scope.failed_repository_count == 1
    assert result.scope.successful_repository_count == 2


@pytest.mark.asyncio
async def test_unified_pr_uses_sqlite_catalogue_not_live(
    multi_pat_catalogue,
) -> None:
    settings = multi_pat_catalogue["settings"]
    catalogue = multi_pat_catalogue["catalogue"]
    integration = MagicMock(spec=GitHubIntegrationService)
    integration._load_connections = MagicMock(
        side_effect=AssertionError("live catalogue must not run")
    )
    service = UnifiedPrAnalyticsService(
        settings, integration, catalogue, max_concurrency=2
    )

    from app.schemas.analytics import (
        AnalyticsRequestLimits,
        CountMetric,
        DurationMetric,
        MetricMeta,
        OpenPrAgeMetric,
        PrWorkflowAnalyticsResponse,
        ReopenSummary,
        ReviewActivityMetric,
        ReviewRequestWaitMetric,
        SizeMetric,
        TimelineEnrichmentStatus,
        UnifiedRepositoryAnalyticsResult,
    )

    as_of = datetime(2024, 6, 30, tzinfo=timezone.utc)
    meta = MetricMeta(as_of=as_of, available=True, sample_size=0)

    async def _analyse(repo: CatalogueRepository, **_: Any):
        response = PrWorkflowAnalyticsResponse(
            owner=repo.owner_login,
            repo=repo.name,
            range_from=datetime(2024, 6, 1, tzinfo=timezone.utc),
            range_to=as_of,
            as_of=as_of,
            data_freshness="sqlite",
            open_pr_age=OpenPrAgeMetric(
                open_count=0, draft_count=0, ready_count=0, meta=meta
            ),
            pr_size=SizeMetric(meta=meta),
            throughput=CountMetric(count=0, meta=meta),
            cycle_time=DurationMetric(meta=meta),
            time_to_first_review=DurationMetric(meta=meta),
            review_activity=ReviewActivityMetric(meta=meta),
            review_request_wait=ReviewRequestWaitMetric(meta=meta),
            reopen_summary=ReopenSummary(available=True),
            pull_requests=[],
            limits=AnalyticsRequestLimits(
                max_open_prs=50,
                max_closed_prs=100,
                max_closed_pages=5,
                max_detail_fetches=50,
                max_review_fetches=50,
                github_requests_used=0,
            ),
            timeline_enrichment=TimelineEnrichmentStatus(),
            warnings=[],
        )
        tagged = UnifiedRepositoryAnalyticsResult(
            full_name=repo.full_name,
            owner_login=repo.owner_login,
            name=repo.name,
            status="success",
            sample_complete=True,
            truncated=False,
            warnings=[],
        )
        return tagged, response

    service._analyse_repository_with_failover = _analyse  # type: ignore[method-assign]
    result = await service.get_unified_pr_workflow_analytics(
        from_raw="2024-06-01",
        to_raw="2024-06-30",
        organisation="acme",
    )
    assert result.data_freshness == "sqlite"
    assert result.scope.catalogue_discovery_complete is True
    assert result.scope.selected_repository_count == 3
    integration._load_connections.assert_not_called()


@pytest.mark.asyncio
async def test_flag_off_org_still_uses_live_discovery(tmp_path: Path) -> None:
    settings = _settings(tmp_path, analytics_read_from_sqlite=False)
    github = MagicMock(spec=GitHubClient)
    github.organisation = "acme"
    discovery = OrganisationRepositoryDiscovery(
        organisation="acme",
        repositories=[_repo_summary("acme/live-only", repo_id=9)],
        total_discovered=1,
        eligible_count=1,
        excluded=RepositoryExclusionCounts(),
        discovery_complete=True,
        pages_fetched=1,
    )
    repos = MagicMock()
    repos.discover_organisation_repositories = AsyncMock(return_value=discovery)
    metrics = MagicMock()
    metrics.get_engineering_metrics = AsyncMock(
        return_value=_metrics("acme/live-only")
    )
    service = OrganisationMetricsService(
        github,
        settings,
        repository_service=repos,
        engineering_metrics_service=metrics,
        deployment_service=MagicMock(spec=DeploymentService),
    )
    result = await service.get_organisation_engineering_metrics(
        from_raw="2024-06-01",
        to_raw="2024-06-30",
    )
    assert result.data_freshness == "live_github_actions"
    repos.discover_organisation_repositories.assert_awaited_once()
    assert [r.full_name for r in result.eligible_repositories] == ["acme/live-only"]


@pytest.mark.asyncio
async def test_flag_off_unified_uses_live_catalogue(tmp_path: Path) -> None:
    settings = _settings(tmp_path, analytics_read_from_sqlite=False)
    integration = MagicMock(spec=GitHubIntegrationService)
    catalogue = MagicMock(spec=UnifiedCatalogueService)
    live = UnifiedRepositoryCatalogue(
        repositories=[
            _catalogue_repo("acme/live", repo_id=1, accessible_via=["c1"]),
        ],
        total_repositories=1,
        discovery_complete=True,
    )
    catalogue.resolve_catalogue_for_analytics = AsyncMock(return_value=live)
    service = UnifiedEngineeringMetricsService(
        settings, integration, catalogue, max_concurrency=1
    )
    from app.schemas.unified_engineering_metrics import UnifiedRepositoryMetricResult

    async def _failover(repo: CatalogueRepository, **_: Any) -> UnifiedRepositoryMetricResult:
        return UnifiedRepositoryMetricResult(
            full_name=repo.full_name,
            owner_login=repo.owner_login,
            name=repo.name,
            configured=True,
            status="success",
            connection_id="c1",
            metrics=_metrics(repo.full_name),
        )

    service._analyse_repository_with_failover = _failover  # type: ignore[method-assign]
    result = await service.get_unified_engineering_metrics(
        from_raw="2024-06-01",
        to_raw="2024-06-30",
    )
    assert result.data_freshness == "live_github_actions"
    catalogue.resolve_catalogue_for_analytics.assert_awaited_once()
    assert result.scope.selected_repository_count == 1


@pytest.mark.asyncio
async def test_resolve_catalogue_flag_routes(tmp_path: Path) -> None:
    settings_on = _settings(tmp_path / "on", analytics_read_from_sqlite=True)
    settings_off = _settings(tmp_path / "off", analytics_read_from_sqlite=False)
    integration = MagicMock(spec=GitHubIntegrationService)
    on = UnifiedCatalogueService(settings_on, integration)
    off = UnifiedCatalogueService(settings_off, integration)
    on.get_persisted_catalogue_for_analytics = AsyncMock(  # type: ignore[method-assign]
        return_value=UnifiedRepositoryCatalogue(
            repositories=[],
            total_repositories=0,
            discovery_complete=True,
        )
    )
    off.get_catalogue = AsyncMock(  # type: ignore[method-assign]
        return_value=UnifiedRepositoryCatalogue(
            repositories=[],
            total_repositories=0,
            discovery_complete=True,
        )
    )
    off.get_persisted_catalogue_for_analytics = AsyncMock(  # type: ignore[method-assign]
        side_effect=AssertionError("persisted path must not run when flag off")
    )
    await on.resolve_catalogue_for_analytics()
    on.get_persisted_catalogue_for_analytics.assert_awaited_once()
    await off.resolve_catalogue_for_analytics()
    off.get_catalogue.assert_awaited_once()

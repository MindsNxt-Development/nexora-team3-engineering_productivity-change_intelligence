"""Phase 4 unified Engineering Metrics tests."""

from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.exceptions import (
    GitHubAuthError,
    GitHubPermissionError,
    GitHubRateLimitError,
)
from app.schemas.engineering_metrics import (
    CodeChurnMetric,
    CodeChurnPrSample,
    ComponentDeploymentCounts,
    ComponentFailureRateStats,
    DeploymentFrequencyMetric,
    DeploymentRecoveryTimeMetric,
    EngineeringMetricsLimits,
    EngineeringMetricsResponse,
    FileRevisitRateMetric,
    FileRevisitSample,
    LeadTimeForChangesMetric,
    ProductionDeploymentFailureRateMetric,
    RecoveryMatchSample,
)
from app.schemas.repository import (
    CatalogueRepository,
    ConnectionDiscoveryResult,
    UnifiedRepositoryCatalogue,
)
from app.services.github_integration_service import GitHubIntegrationService
from app.services.unified_catalogue_service import UnifiedCatalogueService
from app.services.unified_engineering_metrics_service import (
    UnifiedEngineeringMetricsService,
)

AS_OF = datetime(2026, 11, 12, 12, 0, tzinfo=timezone.utc)
RANGE_FROM = datetime(2026, 10, 1, tzinfo=timezone.utc)
RANGE_TO = datetime(2026, 11, 1, tzinfo=timezone.utc)

ICP_FE = "indiacollab/India-collaboration-frontend"
ICP_BE = "indiacollab/india-collaboration-backend"


def _repo(
    full_name: str,
    *,
    accessible_via: list[str],
    repo_id: int = 1,
) -> CatalogueRepository:
    owner, name = full_name.split("/", 1)
    return CatalogueRepository(
        id=repo_id,
        name=name,
        full_name=full_name,
        owner_login=owner,
        description=None,
        html_url=None,
        private=False,
        visibility="public",
        default_branch="main",
        language=None,
        created_at=None,
        updated_at=None,
        pushed_at=None,
        archived=False,
        disabled=False,
        fork=False,
        stargazers_count=None,
        forks_count=None,
        accessible_via=accessible_via,
        organisations=[owner],
    )


def _limits() -> EngineeringMetricsLimits:
    return EngineeringMetricsLimits(
        baseline_lookback_days=90,
        max_compares_per_request=20,
        max_supporting_commits=50,
        max_commit_pr_lookups=10,
        github_requests_used=3,
        truncated=False,
    )


def _metrics(
    full_name: str,
    *,
    configured: bool = False,
    df_value: float = 0.0,
    df_available: bool = True,
    lt_hours: list[float] | None = None,
    failed: int = 0,
    successful: int = 0,
    recovery_hours: list[float] | None = None,
    unmatched: int = 0,
    churn_additions: float = 10.0,
    churn_deletions: float = 2.0,
    missing_size: int = 0,
    churn_available: bool = True,
    revisit_available: bool = True,
    revisit_touched: int = 1,
    revisit_revisited: int = 0,
    files: list[FileRevisitSample] | None = None,
    deployment_ids: list[str] | None = None,
) -> EngineeringMetricsResponse:
    owner, repo = full_name.split("/", 1)
    lt_hours = list(lt_hours or [])
    recovery_hours = list(recovery_hours or [])
    completed = failed + successful
    fr_value = round((failed / completed) * 100.0, 1) if completed else None
    matches = [
        RecoveryMatchSample(
            failure_deployment_id=f"{full_name}/fail/{index}",
            recovery_deployment_id=f"{full_name}/ok/{index}",
            component="frontend",
            recovery_hours=hours,
            matched=True,
        )
        for index, hours in enumerate(recovery_hours)
    ]
    for index in range(unmatched):
        matches.append(
            RecoveryMatchSample(
                failure_deployment_id=f"{full_name}/unmatched/{index}",
                recovery_deployment_id=None,
                component="frontend",
                recovery_hours=None,
                matched=False,
                unmatched_reason="No later success",
            )
        )

    ids = deployment_ids or ([f"{full_name}/actions/1"] if df_value else [])
    fe = int(df_value) if "frontend" in repo.lower() or not configured else int(df_value)
    be = 0
    if "backend" in repo.lower():
        fe = 0
        be = int(df_value)

    return EngineeringMetricsResponse(
        owner=owner,
        repo=repo,
        repository_full_name=full_name,
        configured=configured,
        configuration_message=(
            None if configured else "Repository is outside the deployment workflow allowlist."
        ),
        range_from=RANGE_FROM,
        range_to=RANGE_TO,
        as_of=AS_OF,
        deployment_frequency=DeploymentFrequencyMetric(
            available=df_available and configured,
            value=df_value if df_available and configured else None,
            period_from=RANGE_FROM,
            period_to=RANGE_TO,
            period_days=31.0,
            by_component=ComponentDeploymentCounts(
                frontend=fe if configured and df_available else 0,
                backend=be if configured and df_available else 0,
                total=(fe + be) if configured and df_available else 0,
            ),
            deployment_ids=ids if configured and df_available else [],
            sample_complete=True,
            reason=None if configured and df_available else "not configured",
        ),
        lead_time_for_changes=LeadTimeForChangesMetric(
            available=bool(lt_hours) and configured,
            value=(sorted(lt_hours)[len(lt_hours) // 2] if lt_hours and configured else None),
            median=(sorted(lt_hours)[len(lt_hours) // 2] if lt_hours and configured else None),
            mean=(sum(lt_hours) / len(lt_hours) if lt_hours and configured else None),
            sample_count=len(lt_hours) if configured else 0,
            sample_complete=True,
            qualifying_lead_hours=list(lt_hours) if configured else [],
            reason=None if configured else "not configured",
        ),
        production_deployment_failure_rate=ProductionDeploymentFailureRateMetric(
            available=completed > 0 and configured,
            value=fr_value if configured else None,
            failed_deployments=failed if configured else 0,
            successful_deployments=successful if configured else 0,
            completed_deployments=completed if configured else 0,
            by_component={
                "frontend": ComponentFailureRateStats(
                    available=completed > 0 and configured,
                    value=fr_value if configured else None,
                    failed_deployments=failed if configured else 0,
                    successful_deployments=successful if configured else 0,
                    completed_deployments=completed if configured else 0,
                    sample_complete=True,
                )
            },
            failed_deployment_ids=(
                [f"{full_name}/actions/fail"] if failed and configured else []
            ),
            successful_deployment_ids=(
                [f"{full_name}/actions/ok"] if successful and configured else []
            ),
            sample_complete=True,
            reason=None if configured else "not configured",
        ),
        deployment_recovery_time=DeploymentRecoveryTimeMetric(
            available=bool(recovery_hours) and configured and unmatched == 0,
            value=recovery_hours[0] if recovery_hours and configured else None,
            median=recovery_hours[0] if recovery_hours and configured else None,
            mean=(
                sum(recovery_hours) / len(recovery_hours)
                if recovery_hours and configured
                else None
            ),
            sample_count=len(recovery_hours) if configured else 0,
            matched_failures=len(recovery_hours) if configured else 0,
            unmatched_failures=unmatched if configured else 0,
            matches=matches if configured else [],
            sample_complete=True,
            reason=None if configured else "not configured",
        ),
        code_churn=CodeChurnMetric(
            available=churn_available and missing_size == 0,
            value=(churn_additions + churn_deletions) if churn_available else None,
            total_churn=(churn_additions + churn_deletions) if churn_available else None,
            total_additions=churn_additions if churn_available else None,
            total_deletions=churn_deletions if churn_available else None,
            eligible_pr_count=1,
            measured_pr_count=0 if missing_size else 1,
            missing_size_pr_count=missing_size,
            sample_complete=missing_size == 0,
            pull_requests=[
                CodeChurnPrSample(
                    number=1,
                    additions=int(churn_additions),
                    deletions=int(churn_deletions),
                    churn=int(churn_additions + churn_deletions),
                    size_available=missing_size == 0,
                )
            ],
            reason=None if missing_size == 0 else "incomplete size sample",
        ),
        file_revisit_rate=FileRevisitRateMetric(
            available=revisit_available,
            value=(
                (revisit_revisited / revisit_touched) * 100.0
                if revisit_available and revisit_touched
                else (0.0 if revisit_available else None)
            ),
            unique_files_touched=revisit_touched,
            unique_files_revisited=revisit_revisited,
            revisit_window_days=30,
            sample_complete=revisit_available,
            files=files
            or [
                FileRevisitSample(
                    path="src/app.py",
                    canonical_path="src/app.py",
                    revisited=revisit_revisited > 0,
                    touch_count=2 if revisit_revisited else 1,
                )
            ],
        ),
        limits=_limits(),
        warnings=[],
    )


def _catalogue(repos: list[CatalogueRepository]) -> UnifiedRepositoryCatalogue:
    return UnifiedRepositoryCatalogue(
        repositories=repos,
        total_repositories=len(repos),
        connection_results=[
            ConnectionDiscoveryResult(
                connection_id="c1",
                organisation="acme-org",
                status="connected",
                organisations_discovered=["acme-org"],
                repositories_discovered=len(repos),
                discovery_complete=True,
            )
        ],
        discovery_complete=True,
        truncated=False,
        warnings=[],
        message="ok",
    )


def _service(
    settings: Settings,
) -> tuple[UnifiedEngineeringMetricsService, MagicMock, MagicMock]:
    integration = MagicMock(spec=GitHubIntegrationService)
    catalogue = MagicMock(spec=UnifiedCatalogueService)
    # Existing tests stub get_catalogue; Phase 7.6 routes through resolve.
    async def _resolve() -> UnifiedRepositoryCatalogue:
        return await catalogue.get_catalogue()

    catalogue.resolve_catalogue_for_analytics = AsyncMock(side_effect=_resolve)
    service = UnifiedEngineeringMetricsService(
        settings, integration, catalogue, max_concurrency=3
    )
    return service, integration, catalogue


@pytest.mark.asyncio
async def test_all_repositories_selected_by_default(settings: Settings) -> None:
    service, integration, catalogue = _service(settings)
    repos = [
        _repo("acme-org/alpha", accessible_via=["c1"], repo_id=1),
        _repo("beta-org/beta", accessible_via=["c2"], repo_id=2),
    ]
    catalogue.get_catalogue = AsyncMock(return_value=_catalogue(repos))
    client = MagicMock()
    client.aclose = AsyncMock()
    integration.build_client_for.side_effect = lambda _id: client

    responses = {
        "acme-org/alpha": _metrics(
            "acme-org/alpha",
            churn_additions=5,
            churn_deletions=1,
            revisit_touched=1,
            revisit_revisited=0,
        ),
        "beta-org/beta": _metrics(
            "beta-org/beta",
            churn_additions=7,
            churn_deletions=3,
            revisit_touched=1,
            revisit_revisited=1,
            files=[
                FileRevisitSample(
                    path="src/app.py",
                    canonical_path="src/app.py",
                    revisited=True,
                    touch_count=2,
                )
            ],
        ),
    }

    async def fake_metrics(owner, repo, **kwargs):
        return responses[f"{owner}/{repo}"]

    with patch(
        "app.services.unified_engineering_metrics_service.EngineeringMetricsService.get_engineering_metrics",
        new=AsyncMock(side_effect=fake_metrics),
    ):
        result = await service.get_unified_engineering_metrics(
            from_raw="2026-10-01",
            to_raw="2026-11-01",
        )

    assert result.scope.selected_repository_count == 2
    assert result.scope.successful_repository_count == 2
    assert result.scope.deployment_configured_count == 0
    assert result.deployment_frequency.available is False
    assert result.code_churn.available is True
    assert result.code_churn.total_churn == 16.0
    assert result.file_revisit_rate.available is True
    assert result.file_revisit_rate.unique_files_touched == 2
    assert result.file_revisit_rate.unique_files_revisited == 1
    assert {f.canonical_path for f in result.file_revisit_rate.files} == {
        "acme-org/alpha::src/app.py",
        "beta-org/beta::src/app.py",
    }


@pytest.mark.asyncio
async def test_organisation_and_repository_filters(settings: Settings) -> None:
    service, integration, catalogue = _service(settings)
    repos = [
        _repo("acme-org/alpha", accessible_via=["c1"], repo_id=1),
        _repo("acme-org/gamma", accessible_via=["c1"], repo_id=2),
        _repo("beta-org/beta", accessible_via=["c2"], repo_id=3),
    ]
    catalogue.get_catalogue = AsyncMock(return_value=_catalogue(repos))
    client = MagicMock()
    client.aclose = AsyncMock()
    integration.build_client_for.return_value = client

    async def fake_metrics(owner, repo, **kwargs):
        return _metrics(f"{owner}/{repo}")

    with patch(
        "app.services.unified_engineering_metrics_service.EngineeringMetricsService.get_engineering_metrics",
        new=AsyncMock(side_effect=fake_metrics),
    ):
        org_only = await service.get_unified_engineering_metrics(organisation="acme-org")
        one_repo = await service.get_unified_engineering_metrics(
            repository="acme-org/gamma"
        )

    assert org_only.scope.selected_repository_count == 2
    assert one_repo.scope.selected_repository_count == 1
    assert one_repo.scope.repository == "acme-org/gamma"


@pytest.mark.asyncio
async def test_repository_deduplication_by_catalogue_identity(
    settings: Settings,
) -> None:
    """Catalogue already dedupes by full_name; service must not double-count."""
    service, integration, catalogue = _service(settings)
    # Simulate catalogue already merging accessible_via for the same full_name.
    repo = _repo("acme-org/alpha", accessible_via=["c1", "c2"], repo_id=1)
    catalogue.get_catalogue = AsyncMock(return_value=_catalogue([repo]))
    client = MagicMock()
    client.aclose = AsyncMock()
    integration.build_client_for.return_value = client
    calls: list[str] = []

    async def fake_metrics(owner, repo_name, **kwargs):
        calls.append(f"{owner}/{repo_name}")
        return _metrics(
            f"{owner}/{repo_name}",
            churn_additions=4,
            churn_deletions=1,
        )

    with patch(
        "app.services.unified_engineering_metrics_service.EngineeringMetricsService.get_engineering_metrics",
        new=AsyncMock(side_effect=fake_metrics),
    ):
        result = await service.get_unified_engineering_metrics()

    assert calls == ["acme-org/alpha"]
    assert result.scope.selected_repository_count == 1
    assert result.code_churn.total_churn == 5.0


@pytest.mark.asyncio
async def test_auth_permission_rate_limit_failover(settings: Settings) -> None:
    service, integration, catalogue = _service(settings)
    repo = _repo("acme-org/alpha", accessible_via=["bad", "denied", "limited", "good"])
    catalogue.get_catalogue = AsyncMock(return_value=_catalogue([repo]))
    clients: dict[str, MagicMock] = {}

    def build(connection_id: str):
        client = MagicMock()
        client.aclose = AsyncMock()
        clients[connection_id] = client
        return client

    integration.build_client_for.side_effect = build
    call_order: list[str] = []

    async def fake_metrics(owner, repo_name, **kwargs):
        connection_id = integration.build_client_for.call_args.args[0]
        call_order.append(connection_id)
        if connection_id == "bad":
            raise GitHubAuthError("revoked")
        if connection_id == "denied":
            raise GitHubPermissionError("no access")
        if connection_id == "limited":
            raise GitHubRateLimitError("rate limited")
        return _metrics(f"{owner}/{repo_name}", churn_additions=3, churn_deletions=1)

    with patch(
        "app.services.unified_engineering_metrics_service.EngineeringMetricsService.get_engineering_metrics",
        new=AsyncMock(side_effect=fake_metrics),
    ):
        result = await service.get_unified_engineering_metrics()

    assert call_order == ["bad", "denied", "limited", "good"]
    assert result.scope.successful_repository_count == 1
    assert result.repositories[0].connection_id == "good"
    assert clients["bad"].aclose.await_count == 1
    assert clients["good"].aclose.await_count == 1


@pytest.mark.asyncio
async def test_actions_permission_continues_churn_revisit(settings: Settings) -> None:
    service, integration, catalogue = _service(settings)
    repo = _repo(ICP_FE, accessible_via=["c1"])
    catalogue.get_catalogue = AsyncMock(return_value=_catalogue([repo]))
    client = MagicMock()
    client.aclose = AsyncMock()
    integration.build_client_for.return_value = client

    async def fake_metrics(*_args, **_kwargs):
        raise GitHubPermissionError("Actions: Read required")

    churn_response = _metrics(
        ICP_FE,
        configured=True,
        df_available=False,
        churn_additions=11,
        churn_deletions=4,
        revisit_touched=2,
        revisit_revisited=1,
    )
    actions_reason = (
        "GitHub Actions permission is unavailable for this repository; "
        "Deployment Frequency, Lead Time, Failure Rate, and Recovery cannot be "
        "measured. Actions: Read required"
    )
    churn_response.deployment_frequency.reason = actions_reason
    churn_response.lead_time_for_changes.reason = actions_reason
    churn_response.production_deployment_failure_rate.reason = actions_reason
    churn_response.deployment_recovery_time.reason = actions_reason
    churn_response.configuration_message = actions_reason

    with (
        patch(
            "app.services.unified_engineering_metrics_service.EngineeringMetricsService.get_engineering_metrics",
            new=AsyncMock(side_effect=fake_metrics),
        ),
        patch.object(
            UnifiedEngineeringMetricsService,
            "_churn_only_response",
            new=AsyncMock(return_value=churn_response),
        ),
    ):
        result = await service.get_unified_engineering_metrics()

    assert result.repositories[0].status == "partial"
    assert result.repositories[0].dora_unavailable_reason is not None
    assert result.code_churn.available is True
    assert result.code_churn.total_churn == 15.0
    assert result.deployment_frequency.available is False
    assert "Actions" in (result.repositories[0].dora_unavailable_reason or "")


@pytest.mark.asyncio
async def test_outside_allowlist_dora_unavailable_not_zero(
    settings: Settings,
) -> None:
    service, integration, catalogue = _service(settings)
    repo = _repo("acme-org/alpha", accessible_via=["c1"])
    catalogue.get_catalogue = AsyncMock(return_value=_catalogue([repo]))
    client = MagicMock()
    client.aclose = AsyncMock()
    integration.build_client_for.return_value = client

    with patch(
        "app.services.unified_engineering_metrics_service.EngineeringMetricsService.get_engineering_metrics",
        new=AsyncMock(return_value=_metrics("acme-org/alpha", configured=False)),
    ):
        result = await service.get_unified_engineering_metrics()

    assert result.scope.deployment_configured_count == 0
    assert result.deployment_frequency.available is False
    assert result.deployment_frequency.value is None
    assert result.lead_time_for_changes.available is False
    assert result.production_deployment_failure_rate.available is False
    assert result.deployment_recovery_time.available is False
    assert result.repositories[0].configured is False


@pytest.mark.asyncio
async def test_pooled_lead_time_median_and_failure_rate(settings: Settings) -> None:
    service, integration, catalogue = _service(settings)
    repos = [
        _repo(ICP_FE, accessible_via=["c1"], repo_id=1),
        _repo(ICP_BE, accessible_via=["c1"], repo_id=2),
    ]
    catalogue.get_catalogue = AsyncMock(return_value=_catalogue(repos))
    client = MagicMock()
    client.aclose = AsyncMock()
    integration.build_client_for.return_value = client

    responses = {
        ICP_FE: _metrics(
            ICP_FE,
            configured=True,
            df_value=2,
            lt_hours=[10.0, 30.0],
            failed=1,
            successful=3,
            recovery_hours=[4.0],
            deployment_ids=[f"{ICP_FE}/actions/1", f"{ICP_FE}/actions/2"],
        ),
        ICP_BE: _metrics(
            ICP_BE,
            configured=True,
            df_value=1,
            lt_hours=[50.0],
            failed=1,
            successful=1,
            recovery_hours=[12.0],
            deployment_ids=[f"{ICP_BE}/actions/9"],
        ),
    }

    async def fake_metrics(owner, repo, **kwargs):
        return responses[f"{owner}/{repo}"]

    with patch(
        "app.services.unified_engineering_metrics_service.EngineeringMetricsService.get_engineering_metrics",
        new=AsyncMock(side_effect=fake_metrics),
    ):
        result = await service.get_unified_engineering_metrics()

    assert result.deployment_frequency.available is True
    assert result.deployment_frequency.value == 3.0
    # Pooled hours [10, 30, 50] → median 30, not average of medians (20 and 50).
    assert result.lead_time_for_changes.available is True
    assert result.lead_time_for_changes.median == 30.0
    assert result.lead_time_for_changes.sample_count == 3
    # Failure rate from pooled counts: failed=2, successful=4 → 33.3%
    assert result.production_deployment_failure_rate.available is True
    assert result.production_deployment_failure_rate.failed_deployments == 2
    assert result.production_deployment_failure_rate.successful_deployments == 4
    assert result.production_deployment_failure_rate.value == 33.3
    # Recovery pooled within repo/component then combined: [4, 12] → median 8
    assert result.deployment_recovery_time.available is True
    assert result.deployment_recovery_time.median == 8.0
    assert result.deployment_recovery_time.matched_failures == 2


@pytest.mark.asyncio
async def test_deployment_event_deduplication(settings: Settings) -> None:
    service, integration, catalogue = _service(settings)
    repo = _repo(ICP_FE, accessible_via=["c1"])
    catalogue.get_catalogue = AsyncMock(return_value=_catalogue([repo]))
    client = MagicMock()
    client.aclose = AsyncMock()
    integration.build_client_for.return_value = client

    metrics = _metrics(
        ICP_FE,
        configured=True,
        df_value=2,
        deployment_ids=[
            f"{ICP_FE}/actions/1",
            f"{ICP_FE}/actions/1",
            f"{ICP_FE}/actions/2",
        ],
        failed=0,
        successful=2,
        lt_hours=[5.0],
        recovery_hours=[],
    )

    with patch(
        "app.services.unified_engineering_metrics_service.EngineeringMetricsService.get_engineering_metrics",
        new=AsyncMock(return_value=metrics),
    ):
        result = await service.get_unified_engineering_metrics()

    assert result.repositories[0].metrics is not None
    assert result.repositories[0].metrics.deployment_frequency.deployment_ids == [
        f"{ICP_FE}/actions/1",
        f"{ICP_FE}/actions/2",
    ]


@pytest.mark.asyncio
async def test_recovery_matches_remain_repo_and_component_scoped(
    settings: Settings,
) -> None:
    service, integration, catalogue = _service(settings)
    repos = [
        _repo(ICP_FE, accessible_via=["c1"], repo_id=1),
        _repo(ICP_BE, accessible_via=["c1"], repo_id=2),
    ]
    catalogue.get_catalogue = AsyncMock(return_value=_catalogue(repos))
    client = MagicMock()
    client.aclose = AsyncMock()
    integration.build_client_for.return_value = client

    responses = {
        ICP_FE: _metrics(
            ICP_FE,
            configured=True,
            df_value=1,
            lt_hours=[2.0],
            failed=1,
            successful=1,
            recovery_hours=[3.0],
        ),
        ICP_BE: _metrics(
            ICP_BE,
            configured=True,
            df_value=1,
            lt_hours=[4.0],
            failed=1,
            successful=1,
            recovery_hours=[9.0],
        ),
    }

    async def fake_metrics(owner, repo, **kwargs):
        return responses[f"{owner}/{repo}"]

    with patch(
        "app.services.unified_engineering_metrics_service.EngineeringMetricsService.get_engineering_metrics",
        new=AsyncMock(side_effect=fake_metrics),
    ):
        result = await service.get_unified_engineering_metrics()

    match_ids = {
        (m.failure_deployment_id, m.recovery_deployment_id)
        for m in result.deployment_recovery_time.matches
        if m.matched
    }
    assert (f"{ICP_FE}/fail/0", f"{ICP_FE}/ok/0") in match_ids
    assert (f"{ICP_BE}/fail/0", f"{ICP_BE}/ok/0") in match_ids
    # Never cross-repo rematch.
    assert not any(
        ICP_FE in (m.failure_deployment_id or "")
        and ICP_BE in (m.recovery_deployment_id or "")
        for m in result.deployment_recovery_time.matches
    )


@pytest.mark.asyncio
async def test_churn_incomplete_sample_not_treated_as_zero(
    settings: Settings,
) -> None:
    service, integration, catalogue = _service(settings)
    repos = [
        _repo("acme-org/alpha", accessible_via=["c1"], repo_id=1),
        _repo("acme-org/beta", accessible_via=["c1"], repo_id=2),
    ]
    catalogue.get_catalogue = AsyncMock(return_value=_catalogue(repos))
    client = MagicMock()
    client.aclose = AsyncMock()
    integration.build_client_for.return_value = client

    responses = {
        "acme-org/alpha": _metrics(
            "acme-org/alpha", churn_additions=10, churn_deletions=0, missing_size=0
        ),
        "acme-org/beta": _metrics(
            "acme-org/beta",
            churn_additions=0,
            churn_deletions=0,
            missing_size=1,
            churn_available=False,
        ),
    }

    async def fake_metrics(owner, repo, **kwargs):
        return responses[f"{owner}/{repo}"]

    with patch(
        "app.services.unified_engineering_metrics_service.EngineeringMetricsService.get_engineering_metrics",
        new=AsyncMock(side_effect=fake_metrics),
    ):
        result = await service.get_unified_engineering_metrics()

    assert result.code_churn.available is False
    assert result.code_churn.value is None
    assert result.code_churn.missing_size_pr_count == 1
    assert result.code_churn.total_churn == 10.0


@pytest.mark.asyncio
async def test_partial_and_total_repository_failures(settings: Settings) -> None:
    service, integration, catalogue = _service(settings)
    repos = [
        _repo("acme-org/alpha", accessible_via=["c1"], repo_id=1),
        _repo("acme-org/beta", accessible_via=["c2"], repo_id=2),
    ]
    catalogue.get_catalogue = AsyncMock(return_value=_catalogue(repos))
    client = MagicMock()
    client.aclose = AsyncMock()
    integration.build_client_for.return_value = client

    async def fake_metrics(owner, repo, **kwargs):
        if repo == "beta":
            raise GitHubAuthError("revoked")
        return _metrics(f"{owner}/{repo}", churn_additions=6, churn_deletions=1)

    with patch(
        "app.services.unified_engineering_metrics_service.EngineeringMetricsService.get_engineering_metrics",
        new=AsyncMock(side_effect=fake_metrics),
    ):
        result = await service.get_unified_engineering_metrics()

    assert result.scope.successful_repository_count == 1
    assert result.scope.failed_repository_count == 1
    assert result.partial is True
    assert result.code_churn.available is False  # any_failed blocks complete churn


@pytest.mark.asyncio
async def test_all_eligible_pats_fail(settings: Settings) -> None:
    service, integration, catalogue = _service(settings)
    repo = _repo("acme-org/alpha", accessible_via=["c1", "c2"])
    catalogue.get_catalogue = AsyncMock(return_value=_catalogue([repo]))
    client = MagicMock()
    client.aclose = AsyncMock()
    integration.build_client_for.return_value = client

    with patch(
        "app.services.unified_engineering_metrics_service.EngineeringMetricsService.get_engineering_metrics",
        new=AsyncMock(side_effect=GitHubAuthError("revoked")),
    ):
        result = await service.get_unified_engineering_metrics()

    assert result.scope.failed_repository_count == 1
    assert result.repositories[0].status == "failed"
    assert result.code_churn.available is False


@pytest.mark.asyncio
async def test_org_and_repo_filters_matching_entry_succeeds(settings: Settings) -> None:
    service, integration, catalogue = _service(settings)
    repos = [
        _repo("acme-org/alpha", accessible_via=["c1"], repo_id=1),
        _repo("acme-org/gamma", accessible_via=["c1"], repo_id=2),
        _repo("beta-org/beta", accessible_via=["c2"], repo_id=3),
    ]
    catalogue.get_catalogue = AsyncMock(return_value=_catalogue(repos))
    client = MagicMock()
    client.aclose = AsyncMock()
    integration.build_client_for.return_value = client

    async def fake_metrics(owner, repo, **kwargs):
        return _metrics(f"{owner}/{repo}", churn_additions=3, churn_deletions=1)

    with patch(
        "app.services.unified_engineering_metrics_service.EngineeringMetricsService.get_engineering_metrics",
        new=AsyncMock(side_effect=fake_metrics),
    ):
        result = await service.get_unified_engineering_metrics(
            organisation="acme-org",
            repository="acme-org/gamma",
        )

    assert result.scope.selected_repository_count == 1
    assert result.scope.organisation == "acme-org"
    assert result.scope.repository == "acme-org/gamma"
    assert result.scope.successful_repository_count == 1
    assert result.repositories[0].full_name == "acme-org/gamma"
    assert result.code_churn.available is True


@pytest.mark.asyncio
async def test_org_and_repo_filters_no_match_returns_empty_not_422(
    settings: Settings,
) -> None:
    service, integration, catalogue = _service(settings)
    repos = [
        _repo("acme-org/alpha", accessible_via=["c1"], repo_id=1),
        _repo("beta-org/beta", accessible_via=["c2"], repo_id=2),
    ]
    catalogue.get_catalogue = AsyncMock(return_value=_catalogue(repos))

    result = await service.get_unified_engineering_metrics(
        organisation="acme-org",
        repository="acme-org/missing",
    )

    assert result.scope.selected_repository_count == 0
    assert result.scope.catalogue_discovery_complete is True
    assert result.scope.catalogue_truncated is False
    assert result.repositories == []
    assert any(
        "No catalogue repositories match the organisation and repository filters."
        in warning
        for warning in result.warnings
    )
    assert not any("not authoritative" in warning for warning in result.warnings)


@pytest.mark.asyncio
async def test_org_and_repo_empty_catalogue_rate_limit_not_authoritative(
    settings: Settings,
) -> None:
    service, integration, catalogue = _service(settings)
    empty = UnifiedRepositoryCatalogue(
        repositories=[],
        total_repositories=0,
        connection_results=[
            ConnectionDiscoveryResult(
                connection_id="c1",
                organisation="acme-org",
                status="connected",
                organisations_discovered=["acme-org"],
                repositories_discovered=0,
                discovery_complete=False,
                truncated=True,
                warnings=["GitHub API rate limit exceeded."],
            )
        ],
        discovery_complete=False,
        truncated=True,
        warnings=["GitHub API rate limit exceeded. Wait until the rate-limit window resets."],
        message="rate limited",
    )
    catalogue.get_catalogue = AsyncMock(return_value=empty)

    result = await service.get_unified_engineering_metrics(
        organisation="acme-org",
        repository="acme-org/alpha",
    )

    assert result.scope.selected_repository_count == 0
    assert result.scope.catalogue_discovery_complete is False
    assert result.scope.catalogue_truncated is True
    assert result.sample_complete is False
    assert result.partial is True
    assert any("rate limit" in warning.lower() for warning in result.warnings)
    assert any(
        "not authoritative" in warning or "incomplete" in warning.lower()
        for warning in result.warnings
    )


@pytest.mark.asyncio
async def test_org_and_repo_truncated_catalogue_not_authoritative_empty(
    settings: Settings,
) -> None:
    service, integration, catalogue = _service(settings)
    truncated = UnifiedRepositoryCatalogue(
        repositories=[_repo("acme-org/other", accessible_via=["c1"], repo_id=1)],
        total_repositories=1,
        connection_results=[
            ConnectionDiscoveryResult(
                connection_id="c1",
                organisation="acme-org",
                status="connected",
                organisations_discovered=["acme-org"],
                repositories_discovered=1,
                discovery_complete=False,
                truncated=True,
            )
        ],
        discovery_complete=False,
        truncated=True,
        warnings=["Catalogue truncated before all organisations were scanned."],
        message="truncated",
    )
    catalogue.get_catalogue = AsyncMock(return_value=truncated)

    result = await service.get_unified_engineering_metrics(
        organisation="acme-org",
        repository="acme-org/missing",
    )

    assert result.scope.selected_repository_count == 0
    assert result.scope.catalogue_truncated is True
    assert result.scope.catalogue_discovery_complete is False
    assert result.sample_complete is False
    assert result.partial is True
    assert any("not authoritative" in warning for warning in result.warnings)
    assert any("incomplete" in warning.lower() for warning in result.warnings)


def test_existing_organisation_endpoint_unchanged(client: TestClient) -> None:
    """Legacy organisation engineering-metrics route remains registered."""
    # Use OpenAPI path inventory: Starlette mount/router nodes may lack `.path`.
    paths = set(client.app.openapi()["paths"])  # type: ignore[attr-defined]
    assert "/api/v1/analytics/organisation/engineering-metrics" in paths
    assert "/api/v1/analytics/unified/engineering-metrics" in paths
    assert "/api/v1/analytics/unified/pr-workflow" in paths


def test_unified_engineering_metrics_endpoint_wired(client: TestClient) -> None:
    response = client.get("/api/v1/analytics/unified/engineering-metrics")
    # Without credentials this may 401/503 depending on store state — must not 404.
    assert response.status_code != 404

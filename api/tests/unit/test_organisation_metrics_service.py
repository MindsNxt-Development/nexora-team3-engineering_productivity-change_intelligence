"""Organisation-level Engineering Metrics aggregation tests (Module 3 Phase 2)."""

from __future__ import annotations

import asyncio
import statistics
from datetime import datetime, timezone
from unittest.mock import AsyncMock

import pytest

from app.clients.github_client import GitHubClient
from app.core.config import Settings
from app.core.exceptions import GitHubRateLimitError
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
    LeadTimeCommitSample,
    LeadTimeForChangesMetric,
    ProductionDeploymentFailureRateMetric,
    RecoveryMatchSample,
)
from app.schemas.repository import (
    OrganisationRepositoryDiscovery,
    RepositoryExclusionCounts,
    RepositorySummary,
)
from app.services.organisation_metrics_service import OrganisationMetricsService

ORG = "indiacollab"
FE = "India-collaboration-frontend"
BE = "india-collaboration-backend"
RANGE_FROM = datetime(2024, 6, 1, tzinfo=timezone.utc)
RANGE_TO = datetime(2024, 6, 30, tzinfo=timezone.utc)


def _repo(name: str, *, owner: str = ORG, repo_id: int = 1) -> RepositorySummary:
    return RepositorySummary(
        id=repo_id,
        name=name,
        full_name=f"{owner}/{name}",
        owner_login=owner,
        private=False,
        archived=False,
        disabled=False,
        fork=False,
    )


def _discovery(
    repos: list[RepositorySummary],
    *,
    complete: bool = True,
    truncated: bool = False,
    warnings: list[str] | None = None,
) -> OrganisationRepositoryDiscovery:
    return OrganisationRepositoryDiscovery(
        organisation=ORG,
        repositories=repos,
        total_discovered=len(repos),
        eligible_count=len(repos),
        excluded=RepositoryExclusionCounts(),
        discovery_complete=complete,
        pages_fetched=1,
        truncated=truncated,
        truncation_notes=["truncated"] if truncated else [],
        warnings=list(warnings or []),
    )


def _limits(*, truncated: bool = False) -> EngineeringMetricsLimits:
    return EngineeringMetricsLimits(
        baseline_lookback_days=90,
        max_compares_per_request=20,
        max_supporting_commits=50,
        max_commit_pr_lookups=10,
        github_requests_used=5,
        truncated=truncated,
    )


def _metrics(
    *,
    owner: str,
    repo: str,
    configured: bool = True,
    df_value: float = 2.0,
    df_complete: bool = True,
    df_available: bool = True,
    lt_hours: list[float] | None = None,
    lt_complete: bool = True,
    lt_available: bool = True,
    failed: int = 0,
    successful: int = 2,
    fr_complete: bool = True,
    fr_available: bool = True,
    recovery_hours: list[float] | None = None,
    unmatched: int = 0,
    rt_complete: bool = True,
    rt_available: bool | None = None,
    churn_additions: float = 10,
    churn_deletions: float = 2,
    churn_complete: bool = True,
    churn_available: bool = True,
    missing_size: int = 0,
    revisit_available: bool = True,
    revisit_complete: bool = True,
    files: list[FileRevisitSample] | None = None,
) -> EngineeringMetricsResponse:
    lt_hours = lt_hours if lt_hours is not None else [10.0, 20.0]
    recovery_hours = recovery_hours if recovery_hours is not None else []
    max_supporting = 50
    commits = [
        LeadTimeCommitSample(
            sha=f"{i:040d}",
            short_sha=f"{i:07d}"[:7],
            lead_time_hours=hours,
            excluded=False,
            deployment_id=f"{owner}/{repo}/actions/{i}",
        )
        for i, hours in enumerate(lt_hours, start=1)
    ]
    fe = int(df_value) if repo.lower().endswith("frontend") else 0
    be = int(df_value) if "backend" in repo.lower() else (0 if fe else int(df_value))
    if fe == 0 and be == 0:
        fe = int(df_value)

    matches: list[RecoveryMatchSample] = []
    for i, hours in enumerate(recovery_hours, start=1):
        matches.append(
            RecoveryMatchSample(
                failure_deployment_id=f"{owner}/{repo}/fail/{i}",
                recovery_deployment_id=f"{owner}/{repo}/ok/{i}",
                component="frontend" if "frontend" in repo.lower() else "backend",
                recovery_hours=hours,
                matched=True,
            )
        )
    for i in range(unmatched):
        matches.append(
            RecoveryMatchSample(
                failure_deployment_id=f"{owner}/{repo}/unmatched/{i}",
                recovery_deployment_id=None,
                component="frontend" if "frontend" in repo.lower() else "backend",
                recovery_hours=None,
                matched=False,
                unmatched_reason="No later success",
            )
        )

    if rt_available is None:
        rt_available = bool(recovery_hours) and unmatched == 0

    prs = [
        CodeChurnPrSample(
            number=1,
            churn=int(churn_additions + churn_deletions),
            additions=int(churn_additions),
            deletions=int(churn_deletions),
            size_available=missing_size == 0,
        )
    ]
    file_samples = files or [
        FileRevisitSample(
            path="src/app.py",
            canonical_path="src/app.py",
            revisited=True,
            touch_count=2,
        )
    ]

    completed = failed + successful
    fr_value = round((failed / completed) * 100.0, 1) if completed and fr_available else None

    return EngineeringMetricsResponse(
        owner=owner,
        repo=repo,
        repository_full_name=f"{owner}/{repo}",
        configured=configured,
        range_from=RANGE_FROM,
        range_to=RANGE_TO,
        as_of=RANGE_TO,
        deployment_frequency=DeploymentFrequencyMetric(
            available=df_available,
            value=df_value if df_available else None,
            period_from=RANGE_FROM,
            period_to=RANGE_TO,
            period_days=29.0,
            frequency_per_day=(df_value / 29.0) if df_available else None,
            by_component=ComponentDeploymentCounts(
                frontend=fe, backend=be, total=fe + be
            ),
            deployment_ids=[f"{owner}/{repo}/d1"],
            sample_complete=df_complete,
        ),
        lead_time_for_changes=LeadTimeForChangesMetric(
            available=lt_available,
            value=(
                float(statistics.median(lt_hours))
                if lt_available and lt_hours
                else None
            ),
            median=(
                float(statistics.median(lt_hours))
                if lt_available and lt_hours
                else None
            ),
            mean=(
                float(statistics.fmean(lt_hours))
                if lt_available and lt_hours
                else None
            ),
            sample_count=len(lt_hours) if lt_available else 0,
            sample_complete=lt_complete,
            deployments_evaluated=1,
            deployments_with_baseline=1 if lt_available else 0,
            # Mirrors repository computation: supporting response is capped.
            supporting_commits=commits[:max_supporting] if lt_available else [],
            qualifying_lead_hours=list(lt_hours) if lt_available else [],
        ),
        production_deployment_failure_rate=ProductionDeploymentFailureRateMetric(
            available=fr_available,
            value=fr_value,
            failed_deployments=failed,
            successful_deployments=successful,
            completed_deployments=completed,
            by_component={
                "frontend": ComponentFailureRateStats(
                    available=True,
                    value=fr_value,
                    failed_deployments=failed,
                    successful_deployments=successful,
                    completed_deployments=completed,
                    sample_complete=fr_complete,
                ),
                "backend": ComponentFailureRateStats(
                    available=False,
                    value=None,
                    sample_complete=False,
                    reason="No completed production deployments for this component.",
                ),
            },
            failed_deployment_ids=[f"{owner}/{repo}/fail"] if failed else [],
            successful_deployment_ids=[f"{owner}/{repo}/ok"] if successful else [],
            sample_complete=fr_complete,
        ),
        deployment_recovery_time=DeploymentRecoveryTimeMetric(
            available=rt_available,
            value=recovery_hours[0] if rt_available and recovery_hours else None,
            median=recovery_hours[0] if rt_available and recovery_hours else None,
            mean=(
                sum(recovery_hours) / len(recovery_hours)
                if rt_available and recovery_hours
                else None
            ),
            sample_count=len(recovery_hours),
            matched_failures=len(recovery_hours),
            unmatched_failures=unmatched,
            matches=matches,
            sample_complete=rt_complete,
            reason=(
                None
                if rt_available
                else (
                    "No failed production deployments in the reporting period."
                    if not recovery_hours and unmatched == 0
                    else "Incomplete recovery sample."
                )
            ),
        ),
        code_churn=CodeChurnMetric(
            available=churn_available,
            value=(churn_additions + churn_deletions) if churn_available else None,
            total_churn=churn_additions + churn_deletions,
            total_additions=churn_additions,
            total_deletions=churn_deletions,
            average_churn_per_pr=churn_additions + churn_deletions,
            median_churn_per_pr=churn_additions + churn_deletions,
            eligible_pr_count=1,
            measured_pr_count=0 if missing_size else 1,
            missing_size_pr_count=missing_size,
            sample_complete=churn_complete,
            pull_requests=prs,
        ),
        file_revisit_rate=FileRevisitRateMetric(
            available=revisit_available,
            value=50.0 if revisit_available else None,
            unique_files_touched=len(file_samples),
            unique_files_revisited=sum(1 for f in file_samples if f.revisited),
            revisit_window_days=30,
            eligible_pr_count=1,
            lookback_pr_count=1,
            sample_complete=revisit_complete,
            files=file_samples,
        ),
        limits=_limits(),
    )


@pytest.fixture
def settings(tmp_path) -> Settings:
    from cryptography.fernet import Fernet

    return Settings(
        credentials_encryption_key=Fernet.generate_key().decode(),
        credentials_file_path=str(tmp_path / "creds.enc"),
        workflow_registry_file_path=str(tmp_path / "deployment_workflow_registry.enc"),
    )


def _service(
    settings: Settings,
    *,
    discovery: OrganisationRepositoryDiscovery,
    metrics_by_repo: dict[str, EngineeringMetricsResponse] | None = None,
    metrics_side_effect=None,
    max_concurrency: int = 3,
) -> OrganisationMetricsService:
    github = AsyncMock(spec=GitHubClient)
    github.organisation = ORG
    repos = AsyncMock()
    repos.discover_organisation_repositories = AsyncMock(return_value=discovery)
    metrics = AsyncMock()
    if metrics_side_effect is not None:
        metrics.get_engineering_metrics = AsyncMock(side_effect=metrics_side_effect)
    else:
        mapping = metrics_by_repo or {}

        async def _get(owner, repo, **kwargs):
            key = f"{owner}/{repo}"
            if key not in mapping:
                raise AssertionError(f"unexpected repo {key}")
            return mapping[key]

        metrics.get_engineering_metrics = AsyncMock(side_effect=_get)

    return OrganisationMetricsService(
        github,
        settings,
        repository_service=repos,
        engineering_metrics_service=metrics,
        max_concurrency=max_concurrency,
    )


@pytest.mark.asyncio
async def test_single_repository_organisation(settings: Settings) -> None:
    repo = _repo(FE, repo_id=1)
    discovery = _discovery([repo])
    metrics = {
        f"{ORG}/{FE}": _metrics(
            owner=ORG,
            repo=FE,
            df_value=2,
            lt_hours=[12.0, 24.0],
            recovery_hours=[4.0],
        )
    }
    service = _service(settings, discovery=discovery, metrics_by_repo=metrics)
    result = await service.get_organisation_engineering_metrics(
        from_raw="2024-06-01", to_raw="2024-06-30"
    )

    assert result.organisation == ORG
    assert result.scope.eligible_count == 1
    assert result.scope.deployment_configured_count == 1
    assert result.deployment_frequency.available is True
    assert result.deployment_frequency.value == 2
    assert result.lead_time_for_changes.available is True
    assert result.lead_time_for_changes.median == 18.0
    assert result.code_churn.available is True
    assert result.code_churn.total_churn == 12
    assert result.rate_limited is False


@pytest.mark.asyncio
async def test_multiple_repositories_pool_samples(settings: Settings) -> None:
    fe = _repo(FE, repo_id=1)
    be = _repo(BE, repo_id=2)
    discovery = _discovery([fe, be])
    metrics = {
        f"{ORG}/{FE}": _metrics(
            owner=ORG,
            repo=FE,
            df_value=2,
            lt_hours=[10.0],
            failed=1,
            successful=1,
            recovery_hours=[2.0],
            churn_additions=30,
            churn_deletions=10,
            files=[
                FileRevisitSample(
                    path="src/a.py", canonical_path="src/a.py", revisited=True
                )
            ],
        ),
        f"{ORG}/{BE}": _metrics(
            owner=ORG,
            repo=BE,
            df_value=3,
            lt_hours=[30.0, 50.0],
            failed=0,
            successful=3,
            recovery_hours=[],
            churn_additions=5,
            churn_deletions=5,
            files=[
                FileRevisitSample(
                    path="src/a.py", canonical_path="src/a.py", revisited=False
                )
            ],
        ),
    }
    service = _service(settings, discovery=discovery, metrics_by_repo=metrics)
    result = await service.get_organisation_engineering_metrics(
        from_raw="2024-06-01", to_raw="2024-06-30"
    )

    # DF sums component successes (not average of repo values).
    assert result.deployment_frequency.value == 5
    assert result.deployment_frequency.by_component.total == 5

    # LT median of pooled hours [10, 30, 50] = 30 — not average of medians.
    assert result.lead_time_for_changes.sample_count == 3
    assert result.lead_time_for_changes.median == 30.0
    assert result.lead_time_for_changes.mean == pytest.approx(30.0)

    # Failure rate from pooled counts: failed=1 success=4 → 20%.
    assert result.production_deployment_failure_rate.available is True
    assert result.production_deployment_failure_rate.failed_deployments == 1
    assert result.production_deployment_failure_rate.successful_deployments == 4
    assert result.production_deployment_failure_rate.value == 20.0

    # Recovery pools matched hours only (backend had none).
    assert result.deployment_recovery_time.available is True
    assert result.deployment_recovery_time.median == 2.0

    # Churn sums additions/deletions.
    assert result.code_churn.available is True
    assert result.code_churn.total_additions == 35
    assert result.code_churn.total_deletions == 15
    assert result.code_churn.total_churn == 50

    # Same path in two repos remains two identities.
    assert result.file_revisit_rate.available is True
    assert result.file_revisit_rate.unique_files_touched == 2
    assert result.file_revisit_rate.unique_files_revisited == 1
    assert result.file_revisit_rate.value == 50.0
    assert all("::" in f.canonical_path for f in result.file_revisit_rate.files)


@pytest.mark.asyncio
async def test_incomplete_discovery_blocks_completeness(settings: Settings) -> None:
    repo = _repo(FE)
    discovery = _discovery([repo], complete=False, truncated=True)
    metrics = {f"{ORG}/{FE}": _metrics(owner=ORG, repo=FE)}
    service = _service(settings, discovery=discovery, metrics_by_repo=metrics)
    result = await service.get_organisation_engineering_metrics(
        from_raw="2024-06-01", to_raw="2024-06-30"
    )

    assert result.scope.repo_list_complete is False
    assert result.deployment_frequency.available is False
    assert result.lead_time_for_changes.available is False
    assert result.code_churn.available is False
    assert result.file_revisit_rate.available is False
    assert result.deployment_frequency.value is None
    assert result.code_churn.value is None


@pytest.mark.asyncio
async def test_unconfigured_repos_excluded_from_dora_included_in_churn(
    settings: Settings,
) -> None:
    configured = _repo(FE, repo_id=1)
    other = _repo("docs-site", repo_id=99)
    discovery = _discovery([configured, other])
    metrics = {
        f"{ORG}/{FE}": _metrics(owner=ORG, repo=FE, df_value=2, lt_hours=[8.0]),
        f"{ORG}/docs-site": _metrics(
            owner=ORG,
            repo="docs-site",
            configured=False,
            df_available=False,
            lt_available=False,
            fr_available=False,
            rt_available=False,
            churn_additions=100,
            churn_deletions=0,
        ),
    }
    service = _service(settings, discovery=discovery, metrics_by_repo=metrics)
    result = await service.get_organisation_engineering_metrics(
        from_raw="2024-06-01", to_raw="2024-06-30"
    )

    assert result.scope.deployment_configured_count == 1
    assert result.deployment_frequency.value == 2
    assert result.code_churn.total_churn == 112  # 12 + 100


@pytest.mark.asyncio
async def test_recovery_matching_stays_repo_isolated(settings: Settings) -> None:
    fe = _repo(FE, repo_id=1)
    be = _repo(BE, repo_id=2)
    discovery = _discovery([fe, be])
    metrics = {
        f"{ORG}/{FE}": _metrics(
            owner=ORG, repo=FE, recovery_hours=[5.0], unmatched=0
        ),
        f"{ORG}/{BE}": _metrics(
            owner=ORG, repo=BE, recovery_hours=[15.0], unmatched=0
        ),
    }
    service = _service(settings, discovery=discovery, metrics_by_repo=metrics)
    result = await service.get_organisation_engineering_metrics(
        from_raw="2024-06-01", to_raw="2024-06-30"
    )

    assert result.deployment_recovery_time.available is True
    assert result.deployment_recovery_time.median == 10.0
    ids = [m.failure_deployment_id for m in result.deployment_recovery_time.matches]
    assert any(FE in item for item in ids)
    assert any(BE in item for item in ids)
    # Matches retain their own recovery ids (no cross-repo rematch).
    for match in result.deployment_recovery_time.matches:
        assert match.recovery_deployment_id is not None
        fail_repo = match.failure_deployment_id.split("/fail/")[0]
        ok_repo = match.recovery_deployment_id.split("/ok/")[0]
        assert fail_repo == ok_repo


@pytest.mark.asyncio
async def test_incomplete_file_revisit_propagates(settings: Settings) -> None:
    fe = _repo(FE, repo_id=1)
    be = _repo(BE, repo_id=2)
    discovery = _discovery([fe, be])
    metrics = {
        f"{ORG}/{FE}": _metrics(owner=ORG, repo=FE, revisit_available=True),
        f"{ORG}/{BE}": _metrics(
            owner=ORG,
            repo=BE,
            revisit_available=False,
            revisit_complete=False,
        ),
    }
    service = _service(settings, discovery=discovery, metrics_by_repo=metrics)
    result = await service.get_organisation_engineering_metrics(
        from_raw="2024-06-01", to_raw="2024-06-30"
    )

    assert result.file_revisit_rate.available is False
    assert result.file_revisit_rate.value is None
    assert result.file_revisit_rate.unique_files_touched >= 1


@pytest.mark.asyncio
async def test_one_repo_failure_preserves_others(settings: Settings) -> None:
    fe = _repo(FE, repo_id=1)
    be = _repo(BE, repo_id=2)
    discovery = _discovery([fe, be])

    async def side_effect(owner, repo, **kwargs):
        if repo == BE:
            raise GitHubRateLimitError("GitHub API rate limit exceeded.")
        return _metrics(owner=owner, repo=repo, df_value=2, lt_hours=[9.0])

    service = _service(
        settings, discovery=discovery, metrics_side_effect=side_effect, max_concurrency=2
    )
    result = await service.get_organisation_engineering_metrics(
        from_raw="2024-06-01", to_raw="2024-06-30"
    )

    assert result.rate_limited is True
    statuses = {item.full_name: item.status for item in result.repositories}
    assert statuses[f"{ORG}/{FE}"] in {"success", "partial"}
    assert statuses[f"{ORG}/{BE}"] == "failed"
    # Org DORA unavailable due to configured failure / rate limit — no fabricated zeros.
    assert result.deployment_frequency.available is False
    assert result.deployment_frequency.value is None


@pytest.mark.asyncio
async def test_bounded_concurrency(settings: Settings) -> None:
    repos = [_repo(FE, repo_id=1), _repo(BE, repo_id=2), _repo("extra-app", repo_id=3)]
    # third repo unconfigured but still processed for churn
    discovery = _discovery(repos)
    current = 0
    peak = 0
    lock = asyncio.Lock()

    async def side_effect(owner, repo, **kwargs):
        nonlocal current, peak
        async with lock:
            current += 1
            peak = max(peak, current)
        await asyncio.sleep(0.05)
        async with lock:
            current -= 1
        return _metrics(
            owner=owner,
            repo=repo,
            configured=is_configured(repo),
            df_available=is_configured(repo),
            lt_available=is_configured(repo),
            fr_available=is_configured(repo),
            rt_available=False,
        )

    def is_configured(repo: str) -> bool:
        return repo in {FE, BE}

    service = _service(
        settings, discovery=discovery, metrics_side_effect=side_effect, max_concurrency=2
    )
    await service.get_organisation_engineering_metrics(
        from_raw="2024-06-01", to_raw="2024-06-30"
    )
    assert peak <= 2


@pytest.mark.asyncio
async def test_no_fabricated_zeros_for_unavailable_churn(settings: Settings) -> None:
    repo = _repo(FE)
    discovery = _discovery([repo])
    metrics = {
        f"{ORG}/{FE}": _metrics(
            owner=ORG,
            repo=FE,
            churn_available=False,
            churn_complete=False,
            missing_size=1,
        )
    }
    service = _service(settings, discovery=discovery, metrics_by_repo=metrics)
    result = await service.get_organisation_engineering_metrics(
        from_raw="2024-06-01", to_raw="2024-06-30"
    )

    assert result.code_churn.available is False
    assert result.code_churn.value is None
    assert result.code_churn.missing_size_pr_count == 1


@pytest.mark.asyncio
async def test_no_engineering_persistence_invoked(settings: Settings) -> None:
    """Aggregator only calls discovery + live metrics services (no DB layer)."""
    repo = _repo(FE)
    discovery = _discovery([repo])
    metrics = {f"{ORG}/{FE}": _metrics(owner=ORG, repo=FE)}
    service = _service(settings, discovery=discovery, metrics_by_repo=metrics)
    await service.get_organisation_engineering_metrics(
        from_raw="2024-06-01", to_raw="2024-06-30"
    )
    service._repositories.discover_organisation_repositories.assert_awaited()
    service._metrics.get_engineering_metrics.assert_awaited()


@pytest.mark.asyncio
async def test_lead_time_pools_full_population_beyond_supporting_cap(
    settings: Settings,
) -> None:
    """Test A: org LT stats use full qualifying hours, not capped supporting_commits.

    Live defect shape: backend 39 + frontend 102 = 141, while a 50-cap supporting
    list would under-count to 39 + 50 = 89.
    """
    backend_hours = [float(i) for i in range(1, 40)]  # 39 samples
    frontend_hours = [float(i) for i in range(100, 202)]  # 102 samples
    assert len(backend_hours) == 39
    assert len(frontend_hours) == 102

    be = _repo(BE, repo_id=1)
    fe = _repo(FE, repo_id=2)
    discovery = _discovery([be, fe])
    be_metrics = _metrics(owner=ORG, repo=BE, lt_hours=backend_hours)
    fe_metrics = _metrics(owner=ORG, repo=FE, lt_hours=frontend_hours)

    # Reproduce the defect preconditions: supporting response is capped at 50.
    assert be_metrics.lead_time_for_changes.sample_count == 39
    assert len(be_metrics.lead_time_for_changes.supporting_commits) == 39
    assert fe_metrics.lead_time_for_changes.sample_count == 102
    assert len(fe_metrics.lead_time_for_changes.supporting_commits) == 50
    assert len(fe_metrics.lead_time_for_changes.qualifying_lead_hours) == 102

    service = _service(
        settings,
        discovery=discovery,
        metrics_by_repo={f"{ORG}/{BE}": be_metrics, f"{ORG}/{FE}": fe_metrics},
    )
    result = await service.get_organisation_engineering_metrics(
        from_raw="2024-06-01", to_raw="2024-06-30"
    )

    pooled = backend_hours + frontend_hours
    lt = result.lead_time_for_changes
    assert lt.available is True
    assert lt.sample_count == 141
    assert lt.median == pytest.approx(float(statistics.median(pooled)))
    assert lt.mean == pytest.approx(float(statistics.fmean(pooled)))
    # Cap must not be used as the statistical population (would be 89).
    assert lt.sample_count != 39 + 50


@pytest.mark.asyncio
async def test_lead_time_supporting_commits_remain_capped(
    settings: Settings,
) -> None:
    """Test B: organisation supporting_commits stay capped at 50."""
    be_hours = [float(i) for i in range(1, 40)]
    fe_hours = [float(i) for i in range(100, 202)]
    discovery = _discovery([_repo(BE, repo_id=1), _repo(FE, repo_id=2)])
    service = _service(
        settings,
        discovery=discovery,
        metrics_by_repo={
            f"{ORG}/{BE}": _metrics(owner=ORG, repo=BE, lt_hours=be_hours),
            f"{ORG}/{FE}": _metrics(owner=ORG, repo=FE, lt_hours=fe_hours),
        },
    )
    result = await service.get_organisation_engineering_metrics(
        from_raw="2024-06-01", to_raw="2024-06-30"
    )
    lt = result.lead_time_for_changes
    assert len(lt.supporting_commits) == 50
    assert lt.sample_count == 141
    assert lt.median == pytest.approx(float(statistics.median(be_hours + fe_hours)))
    assert lt.mean == pytest.approx(float(statistics.fmean(be_hours + fe_hours)))
    dumped = lt.model_dump()
    assert "qualifying_lead_hours" not in dumped
    assert len(dumped["supporting_commits"]) == 50


@pytest.mark.asyncio
async def test_lead_time_excludes_null_and_excluded_samples(
    settings: Settings,
) -> None:
    """Test C: excluded commits and null lead times are not pooled."""
    repo = _repo(FE, repo_id=1)
    discovery = _discovery([repo])
    metrics = _metrics(owner=ORG, repo=FE, lt_hours=[10.0, 30.0])
    metrics.lead_time_for_changes.supporting_commits.extend(
        [
            LeadTimeCommitSample(
                sha="e" * 40,
                short_sha="eeeeeee",
                lead_time_hours=99.0,
                excluded=True,
                exclusion_reason="Negative lead time",
                deployment_id=f"{ORG}/{FE}/actions/excluded",
            ),
            LeadTimeCommitSample(
                sha="n" * 40,
                short_sha="nnnnnnn",
                lead_time_hours=None,
                excluded=False,
                deployment_id=f"{ORG}/{FE}/actions/null",
            ),
        ]
    )
    # Qualifying population remains only the two eligible hours.
    assert metrics.lead_time_for_changes.qualifying_lead_hours == [10.0, 30.0]

    service = _service(
        settings, discovery=discovery, metrics_by_repo={f"{ORG}/{FE}": metrics}
    )
    result = await service.get_organisation_engineering_metrics(
        from_raw="2024-06-01", to_raw="2024-06-30"
    )
    lt = result.lead_time_for_changes
    assert lt.sample_count == 2
    assert lt.median == 20.0
    assert lt.mean == pytest.approx(20.0)
    assert all(
        not commit.excluded and commit.lead_time_hours is not None
        for commit in lt.supporting_commits
    )


@pytest.mark.asyncio
async def test_lead_time_pools_all_repos_without_cross_dedup(
    settings: Settings,
) -> None:
    """Test D: all qualifying samples from multiple repos are pooled; no SHA dedup."""
    shared_hours = [12.0, 12.0, 12.0]
    fe = _repo(FE, repo_id=1)
    be = _repo(BE, repo_id=2)
    discovery = _discovery([fe, be])
    service = _service(
        settings,
        discovery=discovery,
        metrics_by_repo={
            f"{ORG}/{FE}": _metrics(owner=ORG, repo=FE, lt_hours=shared_hours),
            f"{ORG}/{BE}": _metrics(owner=ORG, repo=BE, lt_hours=shared_hours),
        },
    )
    result = await service.get_organisation_engineering_metrics(
        from_raw="2024-06-01", to_raw="2024-06-30"
    )
    lt = result.lead_time_for_changes
    assert lt.sample_count == 6
    assert lt.median == 12.0
    assert lt.mean == pytest.approx(12.0)


@pytest.mark.asyncio
async def test_repository_lead_time_contract_unchanged_with_supporting_cap(
    settings: Settings,
) -> None:
    """Test E: repository LT sample_count / supporting cap contract stays intact."""
    hours = [float(i) for i in range(1, 61)]  # 60 qualifying samples
    repo_metrics = _metrics(owner=ORG, repo=FE, lt_hours=hours)
    lt = repo_metrics.lead_time_for_changes

    assert lt.sample_count == 60
    assert len(lt.supporting_commits) == 50
    assert len(lt.qualifying_lead_hours) == 60
    assert lt.median == pytest.approx(float(statistics.median(hours)))
    assert lt.mean == pytest.approx(float(statistics.fmean(hours)))
    # Response payload still omits the internal aggregation population.
    assert "qualifying_lead_hours" not in lt.model_dump()

    # Organisation aggregation must not mutate repository metric objects.
    discovery = _discovery([_repo(FE, repo_id=1)])
    service = _service(
        settings, discovery=discovery, metrics_by_repo={f"{ORG}/{FE}": repo_metrics}
    )
    await service.get_organisation_engineering_metrics(
        from_raw="2024-06-01", to_raw="2024-06-30"
    )
    assert repo_metrics.lead_time_for_changes.sample_count == 60
    assert len(repo_metrics.lead_time_for_changes.supporting_commits) == 50
    assert len(repo_metrics.lead_time_for_changes.qualifying_lead_hours) == 60

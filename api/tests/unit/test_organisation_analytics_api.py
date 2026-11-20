"""Organisation analytics API routes (Module 3 Phase 3)."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.exceptions import GitHubRateLimitError
from app.dependencies import organisation_metrics_service, settings_dependency
from app.main import app
from app.schemas.deployments import (
    DeploymentCompleteness,
    DeploymentRequestLimits,
    NormalizedDeploymentEvent,
)
from app.services.deployment_service import DeploymentCollectionResult
from app.schemas.engineering_metrics import (
    CodeChurnMetric,
    ComponentDeploymentCounts,
    DeploymentFrequencyMetric,
    DeploymentRecoveryTimeMetric,
    EngineeringMetricsLimits,
    FileRevisitRateMetric,
    LeadTimeForChangesMetric,
    ProductionDeploymentFailureRateMetric,
)
from app.schemas.organisation_metrics import (
    OrganisationDeploymentHistoryResponse,
    OrganisationDeploymentRepoResult,
    OrganisationEngineeringMetricsResponse,
    OrganisationMetricsScope,
    OrganisationRepositoryMetricResult,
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
OTHER = "docs-site"
RANGE_FROM = datetime(2024, 6, 1, tzinfo=timezone.utc)
RANGE_TO = datetime(2024, 6, 30, tzinfo=timezone.utc)
AS_OF = datetime(2024, 6, 30, 12, 0, tzinfo=timezone.utc)

METRICS_PATH = "/api/v1/analytics/organisation/engineering-metrics"
DEPLOYMENTS_PATH = "/api/v1/analytics/organisation/deployments"
REPO_METRICS_PATH = f"/api/v1/analytics/repositories/{ORG}/{FE}/engineering-metrics"
REPO_DEPLOYMENTS_PATH = f"/api/v1/analytics/repositories/{ORG}/{FE}/deployments"


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        credentials_encryption_key=Fernet.generate_key().decode(),
        credentials_file_path=str(tmp_path / "creds.enc"),
        workflow_registry_file_path=str(tmp_path / "deployment_workflow_registry.enc"),
    )


@pytest.fixture
def client(settings: Settings):
    app.dependency_overrides[settings_dependency] = lambda: settings
    yield TestClient(app)
    app.dependency_overrides.clear()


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
        warnings=[],
    )


def _limits(*, truncated: bool = False) -> EngineeringMetricsLimits:
    return EngineeringMetricsLimits(
        baseline_lookback_days=90,
        max_compares_per_request=20,
        max_supporting_commits=50,
        max_commit_pr_lookups=10,
        github_requests_used=12,
        truncated=truncated,
    )


def _unavailable_metrics_payload() -> OrganisationEngineeringMetricsResponse:
    period_days = 29.0
    scope = OrganisationMetricsScope(
        organisation=ORG,
        total_discovered=2,
        eligible_count=2,
        deployment_configured_count=2,
        repos_considered=2,
        repos_succeeded=2,
        repo_list_complete=True,
        discovery=_discovery([_repo(FE), _repo(BE, repo_id=2)]),
    )
    reason = "Incomplete sample across organisation repositories."
    return OrganisationEngineeringMetricsResponse(
        organisation=ORG,
        range_from=RANGE_FROM,
        range_to=RANGE_TO,
        as_of=AS_OF,
        scope=scope,
        deployment_frequency=DeploymentFrequencyMetric(
            available=False,
            value=None,
            period_from=RANGE_FROM,
            period_to=RANGE_TO,
            period_days=period_days,
            frequency_per_day=None,
            by_component=ComponentDeploymentCounts(),
            sample_complete=False,
            reason=reason,
        ),
        lead_time_for_changes=LeadTimeForChangesMetric(
            available=False,
            value=None,
            sample_complete=False,
            reason=reason,
        ),
        production_deployment_failure_rate=ProductionDeploymentFailureRateMetric(
            available=False,
            value=None,
            sample_complete=False,
            reason=reason,
        ),
        deployment_recovery_time=DeploymentRecoveryTimeMetric(
            available=False,
            value=None,
            sample_complete=False,
            reason=reason,
        ),
        code_churn=CodeChurnMetric(
            available=False,
            value=None,
            sample_complete=False,
            reason=reason,
        ),
        file_revisit_rate=FileRevisitRateMetric(
            available=False,
            value=None,
            sample_complete=False,
            reason=reason,
        ),
        repositories=[
            OrganisationRepositoryMetricResult(
                full_name=f"{ORG}/{FE}",
                owner_login=ORG,
                name=FE,
                configured=True,
                status="partial",
            ),
            OrganisationRepositoryMetricResult(
                full_name=f"{ORG}/{BE}",
                owner_login=ORG,
                name=BE,
                configured=True,
                status="partial",
            ),
        ],
        eligible_repositories=[_repo(FE), _repo(BE, repo_id=2)],
        limits=_limits(truncated=True),
        warnings=["Partial repository sample."],
        rate_limited=False,
    )


def _success_metrics_payload(
    *,
    discovery_complete: bool = True,
    partial_failure: bool = False,
) -> OrganisationEngineeringMetricsResponse:
    repos = [_repo(FE), _repo(BE, repo_id=2), _repo(OTHER, repo_id=3)]
    discovery = _discovery(repos, complete=discovery_complete, truncated=not discovery_complete)
    repo_results = [
        OrganisationRepositoryMetricResult(
            full_name=f"{ORG}/{FE}",
            owner_login=ORG,
            name=FE,
            configured=True,
            status="success",
        ),
        OrganisationRepositoryMetricResult(
            full_name=f"{ORG}/{BE}",
            owner_login=ORG,
            name=BE,
            configured=True,
            status="failed" if partial_failure else "success",
            error_code="github_permission_error" if partial_failure else None,
            error_message="Actions denied" if partial_failure else None,
        ),
        OrganisationRepositoryMetricResult(
            full_name=f"{ORG}/{OTHER}",
            owner_login=ORG,
            name=OTHER,
            configured=False,
            status="unconfigured",
        ),
    ]
    scope = OrganisationMetricsScope(
        organisation=ORG,
        total_discovered=3,
        eligible_count=3,
        deployment_configured_count=2,
        repos_considered=3,
        repos_succeeded=1 if partial_failure else 2,
        repos_failed=1 if partial_failure else 0,
        repos_unconfigured=1,
        repo_list_complete=discovery_complete,
        discovery=discovery,
    )
    return OrganisationEngineeringMetricsResponse(
        organisation=ORG,
        range_from=RANGE_FROM,
        range_to=RANGE_TO,
        as_of=AS_OF,
        scope=scope,
        deployment_frequency=DeploymentFrequencyMetric(
            available=not partial_failure and discovery_complete,
            value=4.0 if not partial_failure and discovery_complete else None,
            period_from=RANGE_FROM,
            period_to=RANGE_TO,
            period_days=29.0,
            frequency_per_day=(4.0 / 29.0) if not partial_failure and discovery_complete else None,
            by_component=ComponentDeploymentCounts(frontend=2, backend=2, total=4),
            sample_complete=not partial_failure and discovery_complete,
            reason=None if not partial_failure and discovery_complete else "Incomplete.",
        ),
        lead_time_for_changes=LeadTimeForChangesMetric(
            available=not partial_failure and discovery_complete,
            value=12.0 if not partial_failure and discovery_complete else None,
            median=12.0 if not partial_failure and discovery_complete else None,
            sample_count=2 if not partial_failure and discovery_complete else 0,
            sample_complete=not partial_failure and discovery_complete,
        ),
        production_deployment_failure_rate=ProductionDeploymentFailureRateMetric(
            available=not partial_failure and discovery_complete,
            value=0.0 if not partial_failure and discovery_complete else None,
            failed_deployments=0,
            successful_deployments=4,
            completed_deployments=4,
            sample_complete=not partial_failure and discovery_complete,
        ),
        deployment_recovery_time=DeploymentRecoveryTimeMetric(
            available=False,
            value=None,
            sample_complete=False,
            reason="No failed production deployments in the reporting period.",
        ),
        code_churn=CodeChurnMetric(
            available=True,
            value=42.0,
            total_churn=42.0,
            total_additions=30.0,
            total_deletions=12.0,
            measured_pr_count=3,
            sample_complete=discovery_complete and not partial_failure,
        ),
        file_revisit_rate=FileRevisitRateMetric(
            available=True,
            value=25.0,
            unique_files_revisited=1,
            unique_files_touched=4,
            sample_complete=discovery_complete and not partial_failure,
        ),
        repositories=repo_results,
        eligible_repositories=repos,
        limits=_limits(truncated=not discovery_complete or partial_failure),
        warnings=(
            ["Organisation repository discovery is incomplete; organisation metrics cannot be marked complete."]
            if not discovery_complete
            else (["Deployment history failed for indiacollab/india-collaboration-backend: github_permission_error."] if partial_failure else [])
        ),
        rate_limited=False,
        total_duration_ms=120.5,
    )


def _event(
    *,
    repo: str,
    run_id: int,
    environment: str = "production",
    component: str = "frontend",
    completed_at: datetime | None = None,
) -> NormalizedDeploymentEvent:
    stamp = completed_at or datetime(2024, 6, 10, 12, 0, tzinfo=timezone.utc)
    return NormalizedDeploymentEvent(
        deployment_id=f"{ORG}/{repo}/actions/{run_id}",
        repository_full_name=f"{ORG}/{repo}",
        repository_owner=ORG,
        repository_name=repo,
        workflow_id=1,
        workflow_name="Deploy",
        workflow_path=".github/workflows/deploy.yml",
        run_id=run_id,
        run_number=run_id,
        environment=environment,  # type: ignore[arg-type]
        component=component,  # type: ignore[arg-type]
        status="success",
        conclusion="success",
        created_at=stamp,
        completed_at=stamp,
        html_url=f"https://github.com/{ORG}/{repo}/actions/runs/{run_id}",
    )


def _success_deployments_payload(
    *,
    page: int = 1,
    per_page: int = 30,
    events: list[NormalizedDeploymentEvent] | None = None,
) -> OrganisationDeploymentHistoryResponse:
    events = events or [
        _event(repo=FE, run_id=101),
        _event(repo=BE, run_id=202, component="backend"),
    ]
    start = (page - 1) * per_page
    end = start + per_page
    page_items = events[start:end]
    repos = [_repo(FE), _repo(BE, repo_id=2), _repo(OTHER, repo_id=3)]
    discovery = _discovery(repos)
    return OrganisationDeploymentHistoryResponse(
        organisation=ORG,
        range_from=RANGE_FROM,
        range_to=RANGE_TO,
        as_of=AS_OF,
        items=page_items,
        page=page,
        per_page=per_page,
        has_next=end < len(events),
        total_matched=len(events),
        limits=DeploymentRequestLimits(
            max_pages_per_workflow=5,
            max_runs_per_workflow=500,
            github_per_page=100,
            github_requests_used=8,
            truncated=False,
        ),
        completeness=DeploymentCompleteness(sample_complete=True),
        repositories=[
            OrganisationDeploymentRepoResult(
                full_name=f"{ORG}/{FE}",
                configured=True,
                status="success",
                event_count=1,
            ),
            OrganisationDeploymentRepoResult(
                full_name=f"{ORG}/{BE}",
                configured=True,
                status="success",
                event_count=1,
            ),
            OrganisationDeploymentRepoResult(
                full_name=f"{ORG}/{OTHER}",
                configured=False,
                status="unconfigured",
                event_count=0,
            ),
        ],
        scope=OrganisationMetricsScope(
            organisation=ORG,
            total_discovered=3,
            eligible_count=3,
            deployment_configured_count=2,
            repos_considered=3,
            repos_succeeded=2,
            repos_unconfigured=1,
            repo_list_complete=True,
            discovery=discovery,
        ),
        warnings=[],
        rate_limited=False,
        discovery_complete=True,
    )


def _override_org_service(mock: MagicMock) -> None:
    app.dependency_overrides[organisation_metrics_service] = lambda: mock


def test_organisation_engineering_metrics_success(client: TestClient) -> None:
    payload = _success_metrics_payload()
    mock = MagicMock()
    mock.get_organisation_engineering_metrics = AsyncMock(return_value=payload)
    _override_org_service(mock)

    response = client.get(METRICS_PATH, params={"from": "2024-06-01", "to": "2024-06-30"})
    assert response.status_code == 200
    body = response.json()
    assert body["organisation"] == ORG
    assert body["scope"]["deployment_configured_count"] == 2
    assert body["deployment_frequency"]["available"] is True
    assert body["deployment_frequency"]["value"] == 4.0
    assert body["lead_time_for_changes"]["value"] == 12.0
    assert body["code_churn"]["available"] is True
    assert body["file_revisit_rate"]["available"] is True
    assert len(body["repositories"]) == 3
    assert any(r["status"] == "unconfigured" for r in body["repositories"])
    mock.get_organisation_engineering_metrics.assert_awaited_once()


def test_organisation_deployments_success(client: TestClient) -> None:
    payload = _success_deployments_payload()
    mock = MagicMock()
    mock.get_organisation_deployment_history = AsyncMock(return_value=payload)
    _override_org_service(mock)

    response = client.get(
        DEPLOYMENTS_PATH,
        params={
            "from": "2024-06-01",
            "to": "2024-06-30",
            "environment": "production",
            "component": "frontend",
            "page": 1,
            "per_page": 30,
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["organisation"] == ORG
    assert body["total_matched"] == 2
    assert all("repository_full_name" in item for item in body["items"])
    assert {item["repository_full_name"] for item in body["items"]} == {
        f"{ORG}/{FE}",
        f"{ORG}/{BE}",
    }
    mock.get_organisation_deployment_history.assert_awaited_once()
    kwargs = mock.get_organisation_deployment_history.await_args.kwargs
    assert kwargs["environment"] == "production"
    assert kwargs["component"] == "frontend"


def test_date_parameter_validation(client: TestClient, settings: Settings) -> None:
    github = MagicMock()
    github.organisation = ORG
    repos = MagicMock()
    repos.discover_organisation_repositories = AsyncMock(
        side_effect=AssertionError("discovery must not run on invalid dates")
    )
    service = OrganisationMetricsService(
        github,
        settings,
        repository_service=repos,
        engineering_metrics_service=MagicMock(),
        deployment_service=MagicMock(),
    )
    _override_org_service(service)

    response = client.get(METRICS_PATH, params={"from": "2024-06-30", "to": "2024-06-01"})
    assert response.status_code == 422
    assert response.json()["code"] == "github_validation_error"

    response = client.get(
        DEPLOYMENTS_PATH, params={"from": "2024-06-30", "to": "2024-06-01"}
    )
    assert response.status_code == 422
    assert response.json()["code"] == "github_validation_error"


def test_github_disconnected(tmp_path: Path) -> None:
    cfg = Settings(
        credentials_encryption_key=Fernet.generate_key().decode(),
        credentials_file_path=str(tmp_path / "missing.enc"),
        workflow_registry_file_path=str(tmp_path / "deployment_workflow_registry.enc"),
    )
    app.dependency_overrides.clear()
    app.dependency_overrides[settings_dependency] = lambda: cfg

    response = TestClient(app).get(METRICS_PATH)
    assert response.status_code == 400
    assert response.json()["code"] == "github_not_connected"

    response = TestClient(app).get(DEPLOYMENTS_PATH)
    app.dependency_overrides.clear()
    assert response.status_code == 400
    assert response.json()["code"] == "github_not_connected"


def test_global_rate_limit_failure(client: TestClient) -> None:
    mock = MagicMock()
    mock.get_organisation_engineering_metrics = AsyncMock(
        side_effect=GitHubRateLimitError(
            "GitHub API rate limit exceeded.",
            retry_after=30,
        )
    )
    mock.get_organisation_deployment_history = AsyncMock(
        side_effect=GitHubRateLimitError(
            "GitHub API rate limit exceeded.",
            retry_after=30,
        )
    )
    _override_org_service(mock)

    response = client.get(METRICS_PATH, params={"from": "2024-06-01", "to": "2024-06-30"})
    assert response.status_code == 429
    assert response.json()["code"] == "github_rate_limit"

    response = client.get(
        DEPLOYMENTS_PATH, params={"from": "2024-06-01", "to": "2024-06-30"}
    )
    assert response.status_code == 429
    assert response.json()["code"] == "github_rate_limit"


def test_partial_repository_failures(client: TestClient) -> None:
    payload = _success_metrics_payload(partial_failure=True)
    mock = MagicMock()
    mock.get_organisation_engineering_metrics = AsyncMock(return_value=payload)
    _override_org_service(mock)

    response = client.get(METRICS_PATH, params={"from": "2024-06-01", "to": "2024-06-30"})
    assert response.status_code == 200
    body = response.json()
    assert body["scope"]["repos_failed"] == 1
    failed = [r for r in body["repositories"] if r["status"] == "failed"]
    assert len(failed) == 1
    assert failed[0]["error_code"] == "github_permission_error"
    assert body["deployment_frequency"]["available"] is False
    assert body["deployment_frequency"]["value"] is None


def test_repository_discovery_incompleteness(client: TestClient) -> None:
    payload = _success_metrics_payload(discovery_complete=False)
    mock = MagicMock()
    mock.get_organisation_engineering_metrics = AsyncMock(return_value=payload)
    _override_org_service(mock)

    response = client.get(METRICS_PATH, params={"from": "2024-06-01", "to": "2024-06-30"})
    assert response.status_code == 200
    body = response.json()
    assert body["scope"]["repo_list_complete"] is False
    assert body["deployment_frequency"]["available"] is False
    assert body["limits"]["truncated"] is True
    assert any("discovery is incomplete" in w for w in body["warnings"])


def test_null_unavailable_metric_values(client: TestClient) -> None:
    payload = _unavailable_metrics_payload()
    mock = MagicMock()
    mock.get_organisation_engineering_metrics = AsyncMock(return_value=payload)
    _override_org_service(mock)

    response = client.get(METRICS_PATH, params={"from": "2024-06-01", "to": "2024-06-30"})
    assert response.status_code == 200
    body = response.json()
    for key in (
        "deployment_frequency",
        "lead_time_for_changes",
        "production_deployment_failure_rate",
        "deployment_recovery_time",
        "code_churn",
        "file_revisit_rate",
    ):
        assert body[key]["available"] is False
        assert body[key]["value"] is None


def test_deployment_pagination(client: TestClient) -> None:
    events = [_event(repo=FE, run_id=i) for i in range(1, 6)]
    payload = _success_deployments_payload(page=2, per_page=2, events=events)
    mock = MagicMock()
    mock.get_organisation_deployment_history = AsyncMock(return_value=payload)
    _override_org_service(mock)

    response = client.get(
        DEPLOYMENTS_PATH,
        params={"from": "2024-06-01", "to": "2024-06-30", "page": 2, "per_page": 2},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["page"] == 2
    assert body["per_page"] == 2
    assert body["total_matched"] == 5
    assert body["has_next"] is True
    assert len(body["items"]) == 2


def test_repository_identity_in_deployment_events(client: TestClient) -> None:
    payload = _success_deployments_payload()
    mock = MagicMock()
    mock.get_organisation_deployment_history = AsyncMock(return_value=payload)
    _override_org_service(mock)

    response = client.get(
        DEPLOYMENTS_PATH, params={"from": "2024-06-01", "to": "2024-06-30"}
    )
    assert response.status_code == 200
    for item in response.json()["items"]:
        assert item["repository_full_name"]
        assert item["repository_owner"] == ORG
        assert item["repository_name"] in {FE, BE}


def test_existing_repository_endpoints_remain_registered(client: TestClient) -> None:
    """Repo-level routes stay registered; path shape unchanged."""
    paths = set(client.get("/openapi.json").json()["paths"])
    assert "/api/v1/analytics/repositories/{owner}/{repo}/engineering-metrics" in paths
    assert "/api/v1/analytics/repositories/{owner}/{repo}/deployments" in paths
    assert "/api/v1/analytics/organisation/engineering-metrics" in paths
    assert "/api/v1/analytics/organisation/deployments" in paths
    assert REPO_METRICS_PATH != METRICS_PATH
    assert REPO_DEPLOYMENTS_PATH != DEPLOYMENTS_PATH


@pytest.mark.asyncio
async def test_organisation_deployment_history_merge_and_pagination(
    settings: Settings,
) -> None:
    github = MagicMock()
    github.organisation = ORG
    repos = MagicMock()
    repos.discover_organisation_repositories = AsyncMock(
        return_value=_discovery(
            [_repo(FE), _repo(BE, repo_id=2), _repo(OTHER, repo_id=3)]
        )
    )

    fe_events = [
        _event(repo=FE, run_id=1, completed_at=datetime(2024, 6, 12, tzinfo=timezone.utc)),
        _event(repo=FE, run_id=2, completed_at=datetime(2024, 6, 11, tzinfo=timezone.utc)),
    ]
    be_events = [
        _event(
            repo=BE,
            run_id=3,
            component="backend",
            completed_at=datetime(2024, 6, 13, tzinfo=timezone.utc),
        ),
        # Duplicate key should be ignored if somehow re-emitted.
        _event(
            repo=BE,
            run_id=3,
            component="backend",
            completed_at=datetime(2024, 6, 13, tzinfo=timezone.utc),
        ),
    ]

    deployments = MagicMock()

    async def _collect(owner, repo, **kwargs):
        if repo == FE:
            events = fe_events
        elif repo == BE:
            events = be_events
        else:
            events = []
        return DeploymentCollectionResult(
            configured=True,
            configuration_message=None,
            events=events,
            completeness=DeploymentCompleteness(sample_complete=True),
            truncated=False,
            requests_used=2,
            retrieval_succeeded=True,
        )

    deployments.collect_deployment_events = AsyncMock(side_effect=_collect)

    service = OrganisationMetricsService(
        github,
        settings,
        repository_service=repos,
        engineering_metrics_service=MagicMock(),
        deployment_service=deployments,
    )

    page1 = await service.get_organisation_deployment_history(
        from_raw="2024-06-01",
        to_raw="2024-06-30",
        page=1,
        per_page=2,
    )
    assert page1.total_matched == 3  # duplicate run_id within BE dropped
    assert page1.has_next is True
    assert len(page1.items) == 2
    assert page1.items[0].run_id == 3  # newest first
    assert all(item.repository_full_name for item in page1.items)
    statuses = {r.full_name: r.status for r in page1.repositories}
    assert statuses[f"{ORG}/{FE}"] == "success"
    assert statuses[f"{ORG}/{BE}"] == "success"
    assert statuses[f"{ORG}/{OTHER}"] == "unconfigured"
    assert deployments.collect_deployment_events.await_count == 2

    page2 = await service.get_organisation_deployment_history(
        from_raw="2024-06-01",
        to_raw="2024-06-30",
        page=2,
        per_page=2,
    )
    assert page2.has_next is False
    assert len(page2.items) == 1


@pytest.mark.asyncio
async def test_organisation_deployment_partial_rate_limit(settings: Settings) -> None:
    github = MagicMock()
    github.organisation = ORG
    repos = MagicMock()
    repos.discover_organisation_repositories = AsyncMock(
        return_value=_discovery([_repo(FE), _repo(BE, repo_id=2)])
    )
    deployments = MagicMock()

    async def _collect(owner, repo, **kwargs):
        if repo == FE:
            return DeploymentCollectionResult(
                configured=True,
                configuration_message=None,
                events=[_event(repo=FE, run_id=10)],
                completeness=DeploymentCompleteness(sample_complete=True),
                requests_used=1,
                retrieval_succeeded=True,
            )
        raise GitHubRateLimitError("rate limited", retry_after=10)

    deployments.collect_deployment_events = AsyncMock(side_effect=_collect)
    service = OrganisationMetricsService(
        github,
        settings,
        repository_service=repos,
        engineering_metrics_service=MagicMock(),
        deployment_service=deployments,
    )
    result = await service.get_organisation_deployment_history(
        from_raw="2024-06-01",
        to_raw="2024-06-30",
    )
    assert result.rate_limited is True
    assert result.completeness.sample_complete is False
    assert any(r.status == "failed" for r in result.repositories)
    # FE succeeded before rate limit on BE.
    assert any(r.status == "success" and r.full_name.endswith(FE) for r in result.repositories)

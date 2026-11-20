"""Phase 3 unified PR analytics tests."""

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
    SupportingPullRequest,
    TimelineEnrichmentStatus,
)
from app.schemas.repository import (
    CatalogueRepository,
    ConnectionDiscoveryResult,
    UnifiedRepositoryCatalogue,
)
from app.services.github_integration_service import GitHubIntegrationService
from app.services.unified_catalogue_service import UnifiedCatalogueService
from app.services.unified_pr_analytics_service import UnifiedPrAnalyticsService

AS_OF = datetime(2026, 11, 12, 12, 0, tzinfo=timezone.utc)
RANGE_FROM = datetime(2026, 10, 1, tzinfo=timezone.utc)
RANGE_TO = datetime(2026, 11, 1, tzinfo=timezone.utc)


def _meta(*, sample_size: int = 1, complete: bool = True) -> MetricMeta:
    return MetricMeta(
        sample_size=sample_size,
        as_of=AS_OF,
        available=True,
        sample_complete=complete,
        basis="test",
        unit="hours",
    )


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


def _supporting(
    *,
    number: int,
    owner: str,
    repo: str,
    state: str = "closed",
    draft: bool = False,
    merged_at: datetime | None = None,
    cycle_time_hours: float | None = None,
    ttfr: float | None = None,
    open_age: float | None = None,
    additions: int | None = None,
    deletions: int | None = None,
    wait_hours: float | None = None,
    reopen_count: int | None = None,
) -> SupportingPullRequest:
    return SupportingPullRequest(
        number=number,
        title=f"PR {number}",
        state=state,
        draft=draft,
        user_login="dev",
        html_url=None,
        created_at=RANGE_FROM,
        merged_at=merged_at,
        closed_at=merged_at,
        additions=additions,
        deletions=deletions,
        changed_files=1 if additions is not None else None,
        lines_touched=(
            additions + deletions
            if additions is not None and deletions is not None
            else None
        ),
        open_age_hours=open_age,
        cycle_time_hours=cycle_time_hours,
        time_to_first_review_hours=ttfr,
        submitted_review_count=1,
        first_review_at=None,
        reopen_count=reopen_count,
        reopened_at_least_once=bool(reopen_count),
        reopening_data_available=reopen_count is not None,
        review_request_wait_median_hours=wait_hours,
        matched_review_request_count=1 if wait_hours is not None else 0,
        unmatched_review_count=0,
        review_request_data_available=wait_hours is not None,
        included_in=["throughput"] if merged_at else [],
        owner=owner,
        repo=repo,
        full_name=f"{owner}/{repo}",
    )


def _response(
    owner: str,
    repo: str,
    *,
    pull_requests: list[SupportingPullRequest],
    throughput_count: int,
    cycle_median: float | None,
    cycle_mean: float | None,
    unique_reviewers: int = 2,
    reopen_prs: int = 0,
    reopen_events: int = 0,
) -> PrWorkflowAnalyticsResponse:
    return PrWorkflowAnalyticsResponse(
        owner=owner,
        repo=repo,
        range_from=RANGE_FROM,
        range_to=RANGE_TO,
        as_of=AS_OF,
        open_pr_age=OpenPrAgeMetric(
            open_count=sum(1 for pr in pull_requests if pr.state == "open"),
            draft_count=sum(1 for pr in pull_requests if pr.state == "open" and pr.draft),
            ready_count=sum(
                1 for pr in pull_requests if pr.state == "open" and not pr.draft
            ),
            median_age_hours=None,
            buckets=[],
            meta=_meta(),
        ),
        pr_size=SizeMetric(
            average_additions=10.0,
            average_deletions=2.0,
            average_changed_files=1.0,
            average_lines_touched=12.0,
            meta=_meta(),
        ),
        throughput=CountMetric(
            count=throughput_count, meta=_meta(sample_size=throughput_count)
        ),
        cycle_time=DurationMetric(
            median_hours=cycle_median,
            mean_hours=cycle_mean,
            primary_count=1,
            fallback_count=0,
            meta=_meta(),
        ),
        time_to_first_review=DurationMetric(
            median_hours=1.0,
            mean_hours=1.0,
            meta=_meta(),
        ),
        review_activity=ReviewActivityMetric(
            submitted_review_count=3,
            approved_review_count=2,
            changes_requested_count=1,
            unique_reviewer_count=unique_reviewers,
            meta=_meta(),
        ),
        review_request_wait=ReviewRequestWaitMetric(
            median_hours=2.0,
            mean_hours=2.0,
            primary_count=1,
            fallback_count=0,
            matched_request_count=1,
            unmatched_review_count=0,
            ambiguous_match_count=0,
            cancelled_request_excluded_count=0,
            meta=_meta(),
        ),
        reopen_summary=ReopenSummary(
            prs_reopened=reopen_prs,
            total_reopen_events=reopen_events,
            sample_size=len(pull_requests),
            sample_complete=True,
            available=True,
        ),
        pull_requests=pull_requests,
        limits=AnalyticsRequestLimits(
            max_open_prs=30,
            max_closed_prs=30,
            max_closed_pages=2,
            max_detail_fetches=30,
            max_review_fetches=30,
            github_requests_used=5,
            truncated=False,
            truncation_notes=[],
        ),
        timeline_enrichment=TimelineEnrichmentStatus(complete=True),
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


def _service(settings: Settings) -> tuple[UnifiedPrAnalyticsService, MagicMock, MagicMock]:
    integration = MagicMock(spec=GitHubIntegrationService)
    catalogue = MagicMock(spec=UnifiedCatalogueService)

    async def _resolve():
        return await catalogue.get_catalogue()

    catalogue.resolve_catalogue_for_analytics = AsyncMock(side_effect=_resolve)
    service = UnifiedPrAnalyticsService(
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

    responses = {
        "acme-org/alpha": _response(
            "acme-org",
            "alpha",
            pull_requests=[
                _supporting(
                    number=1,
                    owner="acme-org",
                    repo="alpha",
                    merged_at=datetime(2026, 10, 15, tzinfo=timezone.utc),
                    cycle_time_hours=10.0,
                    ttfr=2.0,
                    additions=5,
                    deletions=1,
                    wait_hours=3.0,
                )
            ],
            throughput_count=1,
            cycle_median=10.0,
            cycle_mean=10.0,
            reopen_prs=1,
            reopen_events=1,
        ),
        "beta-org/beta": _response(
            "beta-org",
            "beta",
            pull_requests=[
                _supporting(
                    number=2,
                    owner="beta-org",
                    repo="beta",
                    merged_at=datetime(2026, 10, 20, tzinfo=timezone.utc),
                    cycle_time_hours=30.0,
                    ttfr=4.0,
                    additions=7,
                    deletions=2,
                    wait_hours=5.0,
                )
            ],
            throughput_count=1,
            cycle_median=30.0,
            cycle_mean=30.0,
            reopen_prs=0,
            reopen_events=0,
        ),
    }

    async def fake_analytics(owner, repo, **kwargs):
        assert kwargs.get("as_of") is not None
        return responses[f"{owner}/{repo}"]

    client = MagicMock()
    client.aclose = AsyncMock()
    integration.build_client_for.side_effect = lambda _id: client

    with patch(
        "app.services.unified_pr_analytics_service.AnalyticsService.get_pr_workflow_analytics",
        new=AsyncMock(side_effect=fake_analytics),
    ):
        result = await service.get_unified_pr_workflow_analytics(
            from_raw="2026-10-01",
            to_raw="2026-11-01",
        )

    assert result.scope.selected_repository_count == 2
    assert result.scope.successful_repository_count == 2
    assert result.throughput.count == 2
    assert result.cycle_time.median_hours == 20.0
    assert result.cycle_time.mean_hours == 20.0
    assert result.time_to_first_review.median_hours == 3.0
    assert result.review_request_wait is not None
    assert result.review_request_wait.median_hours == 4.0
    assert result.reopen_summary is not None
    assert result.reopen_summary.prs_reopened == 1
    assert {pr.full_name for pr in result.pull_requests} == {
        "acme-org/alpha",
        "beta-org/beta",
    }
    assert result.as_of.tzinfo is not None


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

    async def fake_analytics(owner, repo, **kwargs):
        return _response(
            owner,
            repo,
            pull_requests=[],
            throughput_count=0,
            cycle_median=None,
            cycle_mean=None,
        )

    with patch(
        "app.services.unified_pr_analytics_service.AnalyticsService.get_pr_workflow_analytics",
        new=AsyncMock(side_effect=fake_analytics),
    ):
        org_only = await service.get_unified_pr_workflow_analytics(
            organisation="acme-org"
        )
        one_repo = await service.get_unified_pr_workflow_analytics(
            repository="acme-org/gamma"
        )

    assert org_only.scope.selected_repository_count == 2
    assert one_repo.scope.selected_repository_count == 1
    assert one_repo.scope.repository == "acme-org/gamma"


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

    async def fake_analytics(owner, repo, **kwargs):
        connection_id = integration.build_client_for.call_args.args[0]
        call_order.append(connection_id)
        if connection_id == "bad":
            raise GitHubAuthError("revoked")
        if connection_id == "denied":
            raise GitHubPermissionError("no access")
        if connection_id == "limited":
            raise GitHubRateLimitError("rate limited")
        return _response(
            owner,
            repo,
            pull_requests=[
                _supporting(
                    number=1,
                    owner=owner,
                    repo=repo,
                    merged_at=datetime(2026, 10, 15, tzinfo=timezone.utc),
                    cycle_time_hours=4.0,
                )
            ],
            throughput_count=1,
            cycle_median=4.0,
            cycle_mean=4.0,
        )

    with patch(
        "app.services.unified_pr_analytics_service.AnalyticsService.get_pr_workflow_analytics",
        new=AsyncMock(side_effect=fake_analytics),
    ):
        result = await service.get_unified_pr_workflow_analytics()

    assert call_order == ["bad", "denied", "limited", "good"]
    assert result.scope.successful_repository_count == 1
    assert result.repository_results[0].connection_id == "good"
    assert clients["bad"].aclose.await_count == 1
    assert clients["good"].aclose.await_count == 1


@pytest.mark.asyncio
async def test_all_eligible_pats_fail(settings: Settings) -> None:
    service, integration, catalogue = _service(settings)
    repo = _repo("acme-org/alpha", accessible_via=["c1", "c2"])
    catalogue.get_catalogue = AsyncMock(return_value=_catalogue([repo]))
    client = MagicMock()
    client.aclose = AsyncMock()
    integration.build_client_for.return_value = client

    with patch(
        "app.services.unified_pr_analytics_service.AnalyticsService.get_pr_workflow_analytics",
        new=AsyncMock(side_effect=GitHubAuthError("revoked")),
    ):
        result = await service.get_unified_pr_workflow_analytics()

    assert result.scope.failed_repository_count == 1
    assert result.scope.successful_repository_count == 0
    assert result.partial is True
    assert result.repository_results[0].status == "failed"


@pytest.mark.asyncio
async def test_pooled_median_not_average_of_medians(settings: Settings) -> None:
    service, _, _ = _service(settings)
    # Repo A medians would be 10; repo B would be 100; average of medians = 55.
    # Pooled values [10, 10, 100] → median 10.
    r1 = _response(
        "acme-org",
        "alpha",
        pull_requests=[
            _supporting(
                number=1,
                owner="acme-org",
                repo="alpha",
                merged_at=datetime(2026, 10, 10, tzinfo=timezone.utc),
                cycle_time_hours=10.0,
                ttfr=1.0,
                wait_hours=1.0,
            ),
            _supporting(
                number=2,
                owner="acme-org",
                repo="alpha",
                merged_at=datetime(2026, 10, 11, tzinfo=timezone.utc),
                cycle_time_hours=10.0,
                ttfr=1.0,
                wait_hours=1.0,
            ),
        ],
        throughput_count=2,
        cycle_median=10.0,
        cycle_mean=10.0,
    )
    r2 = _response(
        "beta-org",
        "beta",
        pull_requests=[
            _supporting(
                number=3,
                owner="beta-org",
                repo="beta",
                merged_at=datetime(2026, 10, 12, tzinfo=timezone.utc),
                cycle_time_hours=100.0,
                ttfr=9.0,
                wait_hours=9.0,
            )
        ],
        throughput_count=1,
        cycle_median=100.0,
        cycle_mean=100.0,
    )
    warnings: list[str] = []
    (_o, _s, throughput, cycle, ttfr, review, wait, reopen, prs, _l, _t, _c) = (
        service._aggregate(
            successful=[r1, r2],
            as_of=AS_OF,
            range_from=RANGE_FROM,
            range_to=RANGE_TO,
            warnings=warnings,
        )
    )
    assert throughput.count == 3
    assert cycle.median_hours == 10.0
    assert cycle.mean_hours == pytest.approx(40.0)
    assert abs((10.0 + 100.0) / 2 - 55.0) < 0.001  # average of medians
    assert cycle.median_hours != 55.0
    assert ttfr.median_hours == 1.0
    assert wait is not None
    assert wait.median_hours == 1.0
    assert review.submitted_review_count == 6
    assert review.unique_reviewer_count is None
    assert any("Unique reviewer" in item for item in warnings)
    assert reopen is not None
    assert len(prs) == 3
    assert all(pr.full_name for pr in prs)


@pytest.mark.asyncio
async def test_open_pr_snapshot_and_size_pooling(settings: Settings) -> None:
    service, _, _ = _service(settings)
    r1 = _response(
        "acme-org",
        "alpha",
        pull_requests=[
            _supporting(
                number=1,
                owner="acme-org",
                repo="alpha",
                state="open",
                open_age=10.0,
                additions=4,
                deletions=1,
            ),
            _supporting(
                number=2,
                owner="acme-org",
                repo="alpha",
                state="open",
                draft=True,
                open_age=50.0,
                additions=6,
                deletions=2,
            ),
        ],
        throughput_count=0,
        cycle_median=None,
        cycle_mean=None,
    )
    warnings: list[str] = []
    (open_age, size, *_rest) = service._aggregate(
        successful=[r1],
        as_of=AS_OF,
        range_from=RANGE_FROM,
        range_to=RANGE_TO,
        warnings=warnings,
    )
    assert open_age.open_count == 2
    assert open_age.draft_count == 1
    assert open_age.ready_count == 1
    assert open_age.median_age_hours == 30.0
    assert size.average_additions == 5.0


@pytest.mark.asyncio
async def test_partial_repository_failure_keeps_successes(settings: Settings) -> None:
    service, integration, catalogue = _service(settings)
    repos = [
        _repo("acme-org/alpha", accessible_via=["c1"], repo_id=1),
        _repo("beta-org/beta", accessible_via=["c2"], repo_id=2),
    ]
    catalogue.get_catalogue = AsyncMock(return_value=_catalogue(repos))
    client = MagicMock()
    client.aclose = AsyncMock()
    integration.build_client_for.return_value = client

    async def fake_analytics(owner, repo, **kwargs):
        if owner == "beta-org":
            raise GitHubPermissionError("denied")
        return _response(
            owner,
            repo,
            pull_requests=[
                _supporting(
                    number=1,
                    owner=owner,
                    repo=repo,
                    merged_at=datetime(2026, 10, 15, tzinfo=timezone.utc),
                    cycle_time_hours=5.0,
                )
            ],
            throughput_count=1,
            cycle_median=5.0,
            cycle_mean=5.0,
        )

    with patch(
        "app.services.unified_pr_analytics_service.AnalyticsService.get_pr_workflow_analytics",
        new=AsyncMock(side_effect=fake_analytics),
    ):
        result = await service.get_unified_pr_workflow_analytics()

    assert result.scope.successful_repository_count == 1
    assert result.scope.failed_repository_count == 1
    assert result.partial is True
    assert result.throughput.count == 1
    assert result.sample_complete is False


@pytest.mark.asyncio
async def test_max_concurrency_capped_at_three(settings: Settings) -> None:
    service, integration, catalogue = _service(settings)
    assert service._max_concurrency == 3
    service_high = UnifiedPrAnalyticsService(
        settings, integration, catalogue, max_concurrency=99
    )
    assert service_high._max_concurrency == 3


@pytest.mark.asyncio
async def test_duplicate_supporting_pr_identity(settings: Settings) -> None:
    service, _, _ = _service(settings)
    shared = _supporting(
        number=9,
        owner="acme-org",
        repo="shared",
        merged_at=datetime(2026, 10, 12, tzinfo=timezone.utc),
        cycle_time_hours=8.0,
    )
    r1 = _response(
        "acme-org",
        "shared",
        pull_requests=[shared, shared.model_copy()],
        throughput_count=1,
        cycle_median=8.0,
        cycle_mean=8.0,
    )
    warnings: list[str] = []
    (*_, prs, _, _, _) = service._aggregate(
        successful=[r1],
        as_of=AS_OF,
        range_from=RANGE_FROM,
        range_to=RANGE_TO,
        warnings=warnings,
    )
    assert len(prs) == 1
    assert prs[0].full_name == "acme-org/shared"
    assert prs[0].owner == "acme-org"
    assert prs[0].repo == "shared"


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

    async def fake_analytics(owner, repo, **kwargs):
        return _response(
            owner,
            repo,
            pull_requests=[],
            throughput_count=1,
            cycle_median=12.0,
            cycle_mean=12.0,
        )

    with patch(
        "app.services.unified_pr_analytics_service.AnalyticsService.get_pr_workflow_analytics",
        new=AsyncMock(side_effect=fake_analytics),
    ):
        result = await service.get_unified_pr_workflow_analytics(
            organisation="acme-org",
            repository="acme-org/gamma",
        )

    assert result.scope.selected_repository_count == 1
    assert result.scope.organisation == "acme-org"
    assert result.scope.repository == "acme-org/gamma"
    assert result.scope.successful_repository_count == 1
    assert result.repository_results[0].full_name == "acme-org/gamma"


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

    result = await service.get_unified_pr_workflow_analytics(
        organisation="acme-org",
        repository="acme-org/missing",
    )

    assert result.scope.selected_repository_count == 0
    assert result.scope.catalogue_discovery_complete is True
    assert result.scope.catalogue_truncated is False
    assert result.repository_results == []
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

    result = await service.get_unified_pr_workflow_analytics(
        organisation="acme-org",
        repository="acme-org/alpha",
    )

    assert result.scope.selected_repository_count == 0
    assert result.scope.catalogue_discovery_complete is False
    assert result.scope.catalogue_truncated is True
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

    result = await service.get_unified_pr_workflow_analytics(
        organisation="acme-org",
        repository="acme-org/missing",
    )

    assert result.scope.selected_repository_count == 0
    assert result.scope.catalogue_truncated is True
    assert result.scope.catalogue_discovery_complete is False
    assert any("not authoritative" in warning for warning in result.warnings)
    assert any("incomplete" in warning.lower() for warning in result.warnings)


def test_unified_endpoint_registered(client: TestClient) -> None:
    # Disconnected catalogue → 400/404-style app error, but route must exist.
    response = client.get("/api/v1/analytics/unified/pr-workflow")
    assert response.status_code != 404
    assert response.status_code in {400, 401, 403, 404, 500, 503}

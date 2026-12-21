"""Hybrid dashboard eligibility: open / merged / closed-unmerged PR handling."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from cryptography.fernet import Fernet

from app.change_intelligence.providers.data_mode import describe_data_mode
from app.change_intelligence.providers.github_live import LivePullRequestProvider
from app.change_intelligence.providers.github_live_mapping import repository_id_for
from app.change_intelligence.providers.hybrid_mapping import (
    HybridMappedProjectTaskProvider,
    HybridPrTaskMapping,
    HybridPrTaskMappingEntry,
)
from app.change_intelligence.providers.mock import create_mock_providers
from app.change_intelligence.providers.contracts import ChangeIntelligenceProviders
from app.change_intelligence.schemas.context import (
    BranchContext,
    GitHubActorContext,
    PullRequestBundle,
    PullRequestContext,
    RepositoryContext,
)
from app.change_intelligence.schemas.poc_dashboard import PocPullRequest
from app.change_intelligence.services.poc_dashboard import (
    _EMPTY_ELIGIBLE_PRS_MESSAGE,
    build_poc_dashboard,
    clear_poc_dashboard_cache,
    hybrid_dashboard_display_state,
    is_closed_unmerged_pull_request,
    is_hybrid_dashboard_eligible,
    is_merged_pull_request,
    is_open_pull_request,
)
from app.clients.github_client import GitHubClient
from app.core.config import Settings, get_settings

MERGED_AT = datetime(2026, 3, 1, 12, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _clear_caches():
    get_settings.cache_clear()
    clear_poc_dashboard_cache()
    yield
    get_settings.cache_clear()
    clear_poc_dashboard_cache()


@pytest.fixture
def hybrid_settings(tmp_path: Path) -> Settings:
    return Settings(
        credentials_encryption_key=Fernet.generate_key().decode(),
        credentials_file_path=str(tmp_path / "github_connection.enc"),
        workflow_registry_file_path=str(tmp_path / "deployment_workflow_registry.enc"),
        github_api_base_url="https://api.github.test",
        ci_data_mode="hybrid",
        ci_hybrid_repository="acme/checkout",
        ci_hybrid_pr_task_map="{}",
        ci_mapping_store_backend="memory",
    )


@pytest.fixture
def github_client(hybrid_settings: Settings) -> GitHubClient:
    return GitHubClient(hybrid_settings, token="test-token", organisation="acme")


def _pr(
    number: int,
    *,
    state: str,
    merged_at: datetime | None = None,
    title: str | None = None,
) -> PullRequestContext:
    repo_id = repository_id_for("acme/checkout")
    return PullRequestContext(
        pull_request_id=f"github:pull_request:acme/checkout:{number}",
        repository_id=repo_id,
        number=number,
        title=title or f"PR {number}",
        state=state,
        merged_at=merged_at,
        creator=GitHubActorContext(
            login="live-actor", source_id="github:user:live-actor"
        ),
        base_branch="main",
        head_branch=f"feature/{number}",
    )


def test_eligibility_helpers_distinguish_merged_from_closed_unmerged() -> None:
    open_pr = _pr(1, state="open")
    merged = _pr(2, state="closed", merged_at=MERGED_AT)
    closed = _pr(3, state="closed", merged_at=None)
    assert is_open_pull_request(open_pr)
    assert is_hybrid_dashboard_eligible(open_pr)
    assert is_merged_pull_request(merged)
    assert is_hybrid_dashboard_eligible(merged)
    assert hybrid_dashboard_display_state(merged) == "merged"
    assert is_closed_unmerged_pull_request(closed)
    assert not is_hybrid_dashboard_eligible(closed)


async def _build_hybrid_dashboard_with_prs(
    *,
    hybrid_settings: Settings,
    github_client: GitHubClient,
    monkeypatch: pytest.MonkeyPatch,
    prs: list[PullRequestContext],
    pull_request_number: int | None = None,
    mapping: HybridPrTaskMapping | None = None,
    pipeline: MagicMock | None = None,
) -> tuple[object, MagicMock]:
    monkeypatch.setattr(
        "app.change_intelligence.services.poc_dashboard.get_settings",
        lambda: hybrid_settings,
    )
    repo_id = repository_id_for("acme/checkout")
    repository = RepositoryContext(
        repository_id=repo_id, full_name="acme/checkout", default_branch="main"
    )
    live_pr = MagicMock(spec=LivePullRequestProvider)
    live_pr.list_pull_requests = AsyncMock(return_value=prs)

    async def _bundle(_repo: str, number: int):
        item = next(pr for pr in prs if pr.number == number)
        return PullRequestBundle(
            repository=repository,
            pull_request=item,
            base=BranchContext(repository_id=repo_id, name="main", commit_sha="a" * 40),
            head=BranchContext(
                repository_id=repo_id, name=item.head_branch, commit_sha="b" * 40
            ),
        )

    live_pr.get_pull_request_bundle = AsyncMock(side_effect=_bundle)

    mock = create_mock_providers()
    providers = ChangeIntelligenceProviders(
        organization=mock.organization,
        project_task=HybridMappedProjectTaskProvider(
            mock.project_task, mapping or HybridPrTaskMapping()
        ),
        pull_request=live_pr,
        repository_snapshot=mock.repository_snapshot,
        continuous_integration=mock.continuous_integration,
        historical_reliability=mock.historical_reliability,
        test_discovery=mock.test_discovery,
        validation_evidence=mock.validation_evidence,
    )
    provenance = describe_data_mode(
        "hybrid", world="poc", hybrid_repository="acme/checkout", github_live=True
    )
    monkeypatch.setattr(
        "app.change_intelligence.services.poc_dashboard.create_providers_for_data_mode",
        lambda *args, **kwargs: (providers, provenance),
    )
    run_pipeline = pipeline or MagicMock()
    if pipeline is None:
        run_pipeline.run = AsyncMock(
            side_effect=lambda request: MagicMock(
                repository_id=repo_id,
                pull_request_number=request.pull_request_number,
                base_revision=request.base_revision,
                head_revision=request.head_revision,
                context=None,
                code_change=None,
                impact=None,
                risk=None,
                tests=None,
                validation=None,
                readiness=None,
                snapshot=None,
                report_error=None,
                run_completed_at=datetime(2026, 3, 2, tzinfo=UTC),
                model_explanations=None,
                model_explanation_error=None,
                task_id=None,
            )
        )
    monkeypatch.setattr(
        "app.change_intelligence.services.poc_dashboard.create_acceptance_pipeline",
        lambda **kwargs: run_pipeline,
    )

    def _present_open(result):
        return PocPullRequest(
            id=f"{result.repository_id}:{result.pull_request_number}",
            pull_request_number=result.pull_request_number,
            title=f"Analysed PR {result.pull_request_number}",
            repository_name="acme/checkout",
            state="open",
            readiness_status="ready",
        )

    monkeypatch.setattr(
        "app.change_intelligence.services.poc_dashboard._present",
        _present_open,
    )

    dashboard = await build_poc_dashboard(
        data_mode="hybrid",
        github_client=github_client,
        pull_request_number=pull_request_number,
    )
    return dashboard, run_pipeline


@pytest.mark.asyncio
async def test_open_pr_included_and_analysed(
    hybrid_settings: Settings, github_client: GitHubClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    dashboard, pipeline = await _build_hybrid_dashboard_with_prs(
        hybrid_settings=hybrid_settings,
        github_client=github_client,
        monkeypatch=monkeypatch,
        prs=[_pr(5, state="open", title="Open work")],
        pull_request_number=5,
    )
    assert dashboard.selection is not None
    assert dashboard.selection.available_pull_request_numbers == [5]
    assert len(dashboard.pull_requests) == 1
    assert dashboard.pull_requests[0].pull_request_number == 5
    assert dashboard.pull_requests[0].state == "open"
    pipeline.run.assert_awaited_once()


@pytest.mark.asyncio
async def test_merged_pr_included_labelled_merged_without_pipeline(
    hybrid_settings: Settings, github_client: GitHubClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    dashboard, pipeline = await _build_hybrid_dashboard_with_prs(
        hybrid_settings=hybrid_settings,
        github_client=github_client,
        monkeypatch=monkeypatch,
        prs=[_pr(6, state="closed", merged_at=MERGED_AT, title="Shipped feature")],
        pull_request_number=6,
    )
    assert dashboard.selection.available_pull_request_numbers == [6]
    assert len(dashboard.pull_requests) == 1
    row = dashboard.pull_requests[0]
    assert row.pull_request_number == 6
    assert row.state == "merged"
    assert row.title == "Shipped feature"
    assert row.readiness_status is None
    assert any("Merged pull request" in item for item in row.limitations)
    pipeline.run.assert_not_awaited()


@pytest.mark.asyncio
async def test_closed_unmerged_pr_excluded(
    hybrid_settings: Settings, github_client: GitHubClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    dashboard, pipeline = await _build_hybrid_dashboard_with_prs(
        hybrid_settings=hybrid_settings,
        github_client=github_client,
        monkeypatch=monkeypatch,
        prs=[_pr(1, state="closed", merged_at=None, title="Abandoned")],
        pull_request_number=None,
    )
    assert dashboard.selection.available_pull_request_numbers == []
    assert dashboard.pull_requests == []
    assert any(_EMPTY_ELIGIBLE_PRS_MESSAGE in item for item in dashboard.evidence_limitations)
    pipeline.run.assert_not_awaited()


@pytest.mark.asyncio
async def test_mixed_open_merged_closed_catalogue(
    hybrid_settings: Settings, github_client: GitHubClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    dashboard, pipeline = await _build_hybrid_dashboard_with_prs(
        hybrid_settings=hybrid_settings,
        github_client=github_client,
        monkeypatch=monkeypatch,
        prs=[
            _pr(1, state="closed", merged_at=None),
            _pr(2, state="open"),
            _pr(3, state="closed", merged_at=MERGED_AT),
        ],
        pull_request_number=None,
    )
    assert dashboard.selection.available_pull_request_numbers == [2, 3]
    assert [row.pull_request_number for row in dashboard.pull_requests] == [2, 3]
    assert dashboard.pull_requests[0].state == "open"
    assert dashboard.pull_requests[1].state == "merged"
    pipeline.run.assert_awaited_once()
    assert pipeline.run.await_args.args[0].pull_request_number == 2


@pytest.mark.asyncio
async def test_empty_eligible_list_zero_count_metrics(
    hybrid_settings: Settings, github_client: GitHubClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    dashboard, pipeline = await _build_hybrid_dashboard_with_prs(
        hybrid_settings=hybrid_settings,
        github_client=github_client,
        monkeypatch=monkeypatch,
        prs=[],
        pull_request_number=None,
    )
    assert dashboard.selection.available_pull_request_numbers == []
    assert dashboard.pull_requests == []
    assert any("No open or merged" in item for item in dashboard.evidence_limitations)
    pipeline.run.assert_not_awaited()


@pytest.mark.asyncio
async def test_no_fallback_to_closed_unmerged_when_only_closed_exist(
    hybrid_settings: Settings, github_client: GitHubClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    dashboard, pipeline = await _build_hybrid_dashboard_with_prs(
        hybrid_settings=hybrid_settings,
        github_client=github_client,
        monkeypatch=monkeypatch,
        prs=[
            _pr(1, state="closed", merged_at=None),
            _pr(4, state="closed", merged_at=None),
        ],
        pull_request_number=None,
    )
    assert dashboard.selection.available_pull_request_numbers == []
    assert dashboard.pull_requests == []
    pipeline.run.assert_not_awaited()


@pytest.mark.asyncio
async def test_explicit_selection_of_closed_unmerged_is_rejected(
    hybrid_settings: Settings, github_client: GitHubClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    dashboard, pipeline = await _build_hybrid_dashboard_with_prs(
        hybrid_settings=hybrid_settings,
        github_client=github_client,
        monkeypatch=monkeypatch,
        prs=[
            _pr(1, state="closed", merged_at=None),
            _pr(2, state="open"),
        ],
        pull_request_number=1,
    )
    assert dashboard.selection.available_pull_request_numbers == [2]
    assert dashboard.selection.pull_request_number == 1
    assert dashboard.pull_requests == []
    assert any(
        "closed without being merged" in item for item in dashboard.evidence_limitations
    )
    pipeline.run.assert_not_awaited()


@pytest.mark.asyncio
async def test_explicit_selection_of_open_pr_still_works(
    hybrid_settings: Settings, github_client: GitHubClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    dashboard, pipeline = await _build_hybrid_dashboard_with_prs(
        hybrid_settings=hybrid_settings,
        github_client=github_client,
        monkeypatch=monkeypatch,
        prs=[
            _pr(1, state="closed", merged_at=None),
            _pr(8, state="open"),
            _pr(9, state="closed", merged_at=MERGED_AT),
        ],
        pull_request_number=8,
        mapping=HybridPrTaskMapping(
            entries=(
                HybridPrTaskMappingEntry("acme/checkout", 8, ("team2:task:ci-fixture",)),
            )
        ),
    )
    assert dashboard.selection.available_pull_request_numbers == [8, 9]
    assert len(dashboard.pull_requests) == 1
    assert dashboard.pull_requests[0].pull_request_number == 8
    pipeline.run.assert_awaited_once()


@pytest.mark.asyncio
async def test_explicit_selection_of_merged_pr_displays_without_analysis(
    hybrid_settings: Settings, github_client: GitHubClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    dashboard, pipeline = await _build_hybrid_dashboard_with_prs(
        hybrid_settings=hybrid_settings,
        github_client=github_client,
        monkeypatch=monkeypatch,
        prs=[
            _pr(2, state="open"),
            _pr(9, state="closed", merged_at=MERGED_AT, title="Merged work"),
        ],
        pull_request_number=9,
    )
    assert 9 in dashboard.selection.available_pull_request_numbers
    assert len(dashboard.pull_requests) == 1
    assert dashboard.pull_requests[0].state == "merged"
    assert dashboard.pull_requests[0].readiness_status is None
    pipeline.run.assert_not_awaited()

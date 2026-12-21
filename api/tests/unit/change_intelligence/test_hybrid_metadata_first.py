"""Hybrid metadata-first loading: listing a live repository never analyses.

GitHub and the acceptance pipeline are faked; nothing reaches the network or a model.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from cryptography.fernet import Fernet

from app.change_intelligence.providers.contracts import ChangeIntelligenceProviders
from app.change_intelligence.providers.data_mode import describe_data_mode
from app.change_intelligence.providers.github_live import LivePullRequestProvider
from app.change_intelligence.providers.github_live_mapping import repository_id_for
from app.change_intelligence.providers.mock import create_mock_providers
from app.change_intelligence.schemas.context import (
    BranchContext,
    ChangedFileContext,
    GitHubActorContext,
    PullRequestBundle,
    PullRequestContext,
    RepositoryContext,
)
from app.change_intelligence.schemas.poc_dashboard import PocPullRequest
from app.change_intelligence.services import poc_dashboard
from app.clients.github_client import GitHubClient
from app.core.config import Settings, get_settings

_REPO = "acme/library"
_NUMBERS = [1, 2, 3, 4]


@pytest.fixture(autouse=True)
def _clear_caches():
    get_settings.cache_clear()
    poc_dashboard.clear_poc_dashboard_cache()
    yield
    get_settings.cache_clear()
    poc_dashboard.clear_poc_dashboard_cache()


@pytest.fixture
def hybrid(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    settings = Settings(
        credentials_encryption_key=Fernet.generate_key().decode(),
        credentials_file_path=str(tmp_path / "github_connection.enc"),
        workflow_registry_file_path=str(tmp_path / "deployment_workflow_registry.enc"),
        github_api_base_url="https://api.github.test",
        ci_data_mode="hybrid",
        ci_hybrid_repository=_REPO,
        ci_mapping_store_backend="memory",
    )
    client = GitHubClient(settings, token="test-token", organisation="acme")
    repo_id = repository_id_for(_REPO)
    repository = RepositoryContext(repository_id=repo_id, full_name=_REPO, default_branch="main")
    heads = {number: f"{number:x}" * 40 for number in _NUMBERS}

    def _pr(number: int) -> PullRequestContext:
        return PullRequestContext(
            pull_request_id=f"github:pull_request:{_REPO}:{number}",
            repository_id=repo_id,
            number=number,
            title=f"Library change {number}",
            state="open",
            created_at=datetime(2026, 12, 1, tzinfo=UTC),
            creator=GitHubActorContext(login="dev", source_id="github:user:dev"),
            base_branch="main",
            head_branch=f"feature/{number}",
        )

    prs = [_pr(number) for number in _NUMBERS]
    live_pr = MagicMock(spec=LivePullRequestProvider)
    live_pr.list_pull_requests = AsyncMock(return_value=prs)

    async def _bundle(_repo: str, number: int):
        return PullRequestBundle(
            repository=repository,
            pull_request=next(pr for pr in prs if pr.number == number),
            base=BranchContext(repository_id=repo_id, name="main", commit_sha="a" * 40),
            head=BranchContext(
                repository_id=repo_id, name=f"feature/{number}", commit_sha=heads[number]
            ),
            changed_files=[
                ChangedFileContext(path=f"app/module_{number}.py", status="modified", additions=3, deletions=1)
            ],
        )

    live_pr.get_pull_request_bundle = AsyncMock(side_effect=_bundle)
    mock = create_mock_providers()
    providers = ChangeIntelligenceProviders(
        organization=mock.organization,
        project_task=mock.project_task,
        pull_request=live_pr,
        repository_snapshot=mock.repository_snapshot,
        continuous_integration=mock.continuous_integration,
        historical_reliability=mock.historical_reliability,
        test_discovery=mock.test_discovery,
        validation_evidence=mock.validation_evidence,
    )
    provenance = describe_data_mode("hybrid", world="poc", hybrid_repository=_REPO, github_live=True)

    pipeline = MagicMock()
    pipeline.run = AsyncMock(
        side_effect=lambda request: MagicMock(
            pull_request_number=request.pull_request_number,
            head_revision=request.head_revision,
        )
    )
    factory = MagicMock(return_value=pipeline)

    async def _repositories(*_args, **_kwargs):
        return [_REPO]

    target = "app.change_intelligence.services.poc_dashboard"
    monkeypatch.setattr(f"{target}.get_settings", lambda: settings)
    monkeypatch.setattr(f"{target}.require_hybrid_github_client", lambda _settings: client)
    monkeypatch.setattr(
        f"{target}.create_providers_for_data_mode", lambda *a, **k: (providers, provenance)
    )
    monkeypatch.setattr(f"{target}.create_acceptance_pipeline", factory)
    monkeypatch.setattr(f"{target}.build_llm_service", lambda *a, **k: None)
    monkeypatch.setattr(f"{target}._available_hybrid_repositories", _repositories)
    monkeypatch.setattr(
        f"{target}._present",
        lambda result: PocPullRequest(
            id=f"{repo_id}:{result.pull_request_number}",
            pull_request_number=result.pull_request_number,
            title=f"Library change {result.pull_request_number}",
            repository_name=_REPO,
            head_revision=result.head_revision,
            readiness_status="conditionally_ready",
            last_run_at=datetime(2026, 12, 21, tzinfo=UTC),
        ),
    )
    return {"pipeline": pipeline, "factory": factory, "heads": heads, "live_pr": live_pr}


def _analysed_numbers(hybrid) -> list[int]:
    return [call.args[0].pull_request_number for call in hybrid["pipeline"].run.await_args_list]


def _states(dashboard) -> dict[int, str | None]:
    return {row.pull_request_number: row.analysis_state for row in dashboard.pull_requests}


@pytest.mark.asyncio
async def test_opening_the_repository_lists_every_pr_without_analysis(hybrid) -> None:
    overview = await poc_dashboard.get_poc_dashboard(data_mode="hybrid", repository=_REPO)
    assert [row.pull_request_number for row in overview.pull_requests] == _NUMBERS
    assert _states(overview) == {number: "not_analysed" for number in _NUMBERS}
    assert hybrid["factory"].call_count == 0
    assert hybrid["pipeline"].run.await_count == 0
    first = overview.pull_requests[0]
    assert first.title == "Library change 1"
    assert first.source_branch == "feature/1"
    assert first.head_revision == hybrid["heads"][1]
    assert (first.files_changed, first.lines_added, first.lines_deleted) == (1, 3, 1)
    assert first.readiness_status is None


@pytest.mark.asyncio
async def test_analysing_pr_1_does_not_analyse_the_others(hybrid) -> None:
    analysed = await poc_dashboard.get_poc_dashboard(
        data_mode="hybrid", repository=_REPO, pull_request_number=1, analyse=True
    )
    assert _states(analysed) == {1: "analysed"}
    assert _analysed_numbers(hybrid) == [1]

    overview = await poc_dashboard.get_poc_dashboard(data_mode="hybrid", repository=_REPO)
    assert _states(overview) == {1: "analysed", 2: "not_analysed", 3: "not_analysed", 4: "not_analysed"}
    report = await poc_dashboard.get_poc_dashboard(
        data_mode="hybrid", repository=_REPO, pull_request_number=1
    )
    assert report.pull_requests[0].readiness_status == "conditionally_ready"
    assert _analysed_numbers(hybrid) == [1]


@pytest.mark.asyncio
async def test_new_head_commit_marks_pr_stale_until_reanalysed(hybrid) -> None:
    await poc_dashboard.get_poc_dashboard(
        data_mode="hybrid", repository=_REPO, pull_request_number=2, analyse=True
    )
    old_head = hybrid["heads"][2]
    hybrid["heads"][2] = "c" * 40
    overview = await poc_dashboard.get_poc_dashboard(
        data_mode="hybrid", repository=_REPO, refresh=True
    )
    stale = next(row for row in overview.pull_requests if row.pull_request_number == 2)
    assert stale.analysis_state == "stale"
    assert stale.analysed_head_revision == old_head
    assert stale.head_revision == "c" * 40
    assert _analysed_numbers(hybrid) == [2]

    reanalysed = await poc_dashboard.get_poc_dashboard(
        data_mode="hybrid", repository=_REPO, pull_request_number=2, refresh=True
    )
    assert _states(reanalysed) == {2: "analysed"}
    assert _analysed_numbers(hybrid) == [2, 2]

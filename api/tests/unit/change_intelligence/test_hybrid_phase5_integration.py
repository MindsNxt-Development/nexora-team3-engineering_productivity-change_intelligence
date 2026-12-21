"""Hybrid Phase 5 — DI wiring, fail-closed credentials, dashboard selection."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from app.change_intelligence.api.dependencies import (
    build_change_intelligence_providers,
    get_change_intelligence_providers,
    get_mapping_review_store,
    reset_mapping_review_store_for_tests,
)
from app.change_intelligence.providers.data_mode import create_providers_for_data_mode
from app.change_intelligence.providers.github_live import LivePullRequestProvider
from app.change_intelligence.providers.github_live_checks import (
    LiveContinuousIntegrationProvider,
)
from app.change_intelligence.providers.github_live_mapping import repository_id_for
from app.change_intelligence.providers.github_live_snapshot import (
    LiveRepositorySnapshotProvider,
)
from app.change_intelligence.providers.hybrid_mapping import HybridMappedProjectTaskProvider
from app.change_intelligence.providers.hybrid_runtime import (
    HybridConfigurationError,
    require_hybrid_github_client,
    require_hybrid_repository,
)
from app.change_intelligence.providers.mock import create_mock_providers
from app.change_intelligence.schemas.context import (
    BranchContext,
    GitHubActorContext,
    PullRequestBundle,
    PullRequestContext,
    RepositoryContext,
)
from app.change_intelligence.services.poc_dashboard import (
    build_poc_dashboard,
    clear_poc_dashboard_cache,
)
from app.clients.github_client import GitHubClient
from app.core.config import Settings, get_settings
from app.main import app
from app.services.github_integration_service import GitHubIntegrationService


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
        ci_hybrid_pr_task_map='{"acme/checkout#7":"team2:task:ci-fixture"}',
        ci_mapping_store_backend="memory",
    )


@pytest.fixture
def github_client(hybrid_settings: Settings) -> GitHubClient:
    return GitHubClient(hybrid_settings, token="test-token", organisation="acme")


def test_require_hybrid_repository_missing_raises(hybrid_settings: Settings) -> None:
    settings = hybrid_settings.model_copy(update={"ci_hybrid_repository": ""})
    with pytest.raises(HybridConfigurationError, match="CI_HYBRID_REPOSITORY"):
        require_hybrid_repository(settings)


def test_require_hybrid_github_client_missing_credentials_raises(
    hybrid_settings: Settings,
) -> None:
    with pytest.raises(HybridConfigurationError, match="connected GitHub"):
        require_hybrid_github_client(hybrid_settings)


def test_build_providers_hybrid_fail_closed_without_credentials(
    hybrid_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CI_DATA_MODE", "hybrid")
    monkeypatch.setenv("CI_HYBRID_REPOSITORY", "acme/checkout")
    monkeypatch.setenv(
        "CREDENTIALS_ENCRYPTION_KEY", hybrid_settings.credentials_encryption_key
    )
    monkeypatch.setenv(
        "CREDENTIALS_FILE_PATH", hybrid_settings.credentials_file_path
    )
    get_settings.cache_clear()
    with pytest.raises(HybridConfigurationError):
        build_change_intelligence_providers(settings=get_settings())


def test_build_providers_hybrid_with_client_wires_live_adapters(
    hybrid_settings: Settings, github_client: GitHubClient
) -> None:
    providers = build_change_intelligence_providers(
        settings=hybrid_settings,
        github_client=github_client,
        world="unit",
    )
    assert isinstance(providers.pull_request, LivePullRequestProvider)
    assert isinstance(providers.repository_snapshot, LiveRepositorySnapshotProvider)
    assert isinstance(providers.continuous_integration, LiveContinuousIntegrationProvider)
    assert isinstance(providers.project_task, HybridMappedProjectTaskProvider)
    assert type(providers.organization) is type(create_mock_providers().organization)


def test_create_providers_never_falls_back_to_mock_github(
    hybrid_settings: Settings,
) -> None:
    mock = create_mock_providers()
    with pytest.raises(HybridConfigurationError, match="no mock GitHub fallback"):
        create_providers_for_data_mode(
            "hybrid",
            world="unit",
            settings=hybrid_settings,
            github_client=None,
        )
    # Prove mock GitHub type would have been the silent fallback before Phase 5.
    assert type(mock.pull_request).__name__ == "MockPullRequestProvider"


@pytest.mark.asyncio
async def test_di_hybrid_startup_raises_without_credentials(
    hybrid_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CI_DATA_MODE", "hybrid")
    monkeypatch.setenv("CI_HYBRID_REPOSITORY", "acme/checkout")
    monkeypatch.setenv(
        "CREDENTIALS_ENCRYPTION_KEY", hybrid_settings.credentials_encryption_key
    )
    monkeypatch.setenv(
        "CREDENTIALS_FILE_PATH", hybrid_settings.credentials_file_path
    )
    get_settings.cache_clear()
    gen = get_change_intelligence_providers()
    with pytest.raises(HybridConfigurationError):
        await gen.__anext__()


@pytest.mark.asyncio
async def test_poc_dashboard_hybrid_lists_live_prs_with_selection(
    hybrid_settings: Settings, github_client: GitHubClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "app.change_intelligence.services.poc_dashboard.get_settings",
        lambda: hybrid_settings,
    )

    repo_id = repository_id_for("acme/checkout")
    repository = RepositoryContext(
        repository_id=repo_id, full_name="acme/checkout", default_branch="main"
    )
    pr = PullRequestContext(
        pull_request_id="github:pull_request:acme/checkout:7",
        repository_id=repo_id,
        number=7,
        title="Hybrid live PR",
        state="open",
        creator=GitHubActorContext(login="live-actor", source_id="github:user:live-actor"),
        base_branch="main",
        head_branch="feature/hybrid",
    )
    bundle = PullRequestBundle(
        repository=repository,
        pull_request=pr,
        base=BranchContext(repository_id=repo_id, name="main", commit_sha="a" * 40),
        head=BranchContext(repository_id=repo_id, name="feature/hybrid", commit_sha="b" * 40),
    )

    live_pr = MagicMock(spec=LivePullRequestProvider)
    live_pr.list_pull_requests = AsyncMock(return_value=[pr])
    live_pr.get_pull_request_bundle = AsyncMock(return_value=bundle)

    from app.change_intelligence.providers.contracts import ChangeIntelligenceProviders
    from app.change_intelligence.providers.data_mode import describe_data_mode
    from app.change_intelligence.providers.mock import create_mock_providers
    from app.change_intelligence.schemas.poc_dashboard import PocPullRequest
    from datetime import UTC, datetime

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
    provenance = describe_data_mode(
        "hybrid", world="poc", hybrid_repository="acme/checkout", github_live=True
    )

    monkeypatch.setattr(
        "app.change_intelligence.services.poc_dashboard.create_providers_for_data_mode",
        lambda *args, **kwargs: (providers, provenance),
    )

    pipeline = MagicMock()
    pipeline.run = AsyncMock(
        return_value=MagicMock(
            repository_id=repo_id,
            pull_request_number=7,
            base_revision="a" * 40,
            head_revision="b" * 40,
            context=MagicMock(
                pull_request=pr,
                repository=repository,
                organization=None,
                project=None,
                task_assignee=None,
                teams=[],
                task=None,
                task_association=None,
                related_tasks=[],
                changed_files=[],
            ),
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
        lambda **kwargs: pipeline,
    )
    monkeypatch.setattr(
        "app.change_intelligence.services.poc_dashboard._present",
        lambda result: PocPullRequest(
            id=f"{result.repository_id}:{result.pull_request_number}",
            pull_request_number=result.pull_request_number,
            title="Hybrid live PR",
            repository_name="acme/checkout",
        ),
    )

    dashboard = await build_poc_dashboard(
        data_mode="hybrid",
        github_client=github_client,
        pull_request_number=7,
    )
    assert dashboard.data_mode == "hybrid"
    assert dashboard.source_provenance is not None
    assert dashboard.source_provenance.github == "live"
    assert dashboard.source_provenance.github_live_ready is True
    assert dashboard.selection is not None
    assert dashboard.selection.repository == "acme/checkout"
    assert dashboard.selection.available_repositories == ["acme/checkout"]
    assert 7 in dashboard.selection.available_pull_request_numbers
    assert dashboard.evidence_limitations
    assert any("live" in item.lower() for item in dashboard.evidence_limitations)
    assert len(dashboard.pull_requests) == 1
    assert dashboard.pull_requests[0].pull_request_number == 7
    pipeline.run.assert_awaited_once()


@pytest.mark.asyncio
async def test_poc_dashboard_hybrid_unfiltered_analyses_every_eligible_pr(
    hybrid_settings: Settings, github_client: GitHubClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Unfiltered hybrid lists and analyses every eligible pull request."""
    monkeypatch.setattr(
        "app.change_intelligence.services.poc_dashboard.get_settings",
        lambda: hybrid_settings,
    )
    repo_id = repository_id_for("acme/checkout")
    repository = RepositoryContext(
        repository_id=repo_id, full_name="acme/checkout", default_branch="main"
    )

    def _pr(number: int) -> PullRequestContext:
        return PullRequestContext(
            pull_request_id=f"github:pull_request:acme/checkout:{number}",
            repository_id=repo_id,
            number=number,
            title=f"PR {number}",
            state="open",
            creator=GitHubActorContext(
                login="live-actor", source_id="github:user:live-actor"
            ),
            base_branch="main",
            head_branch=f"feature/{number}",
        )

    prs = [_pr(7), _pr(8), _pr(9)]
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

    from app.change_intelligence.providers.contracts import ChangeIntelligenceProviders
    from app.change_intelligence.providers.data_mode import describe_data_mode
    from app.change_intelligence.providers.hybrid_mapping import (
        HybridMappedProjectTaskProvider,
        HybridPrTaskMapping,
        HybridPrTaskMappingEntry,
    )
    from app.change_intelligence.providers.mock import create_mock_providers
    from app.change_intelligence.schemas.poc_dashboard import PocPullRequest
    from datetime import UTC, datetime

    mock = create_mock_providers()
    mapping = HybridPrTaskMapping(
        entries=(HybridPrTaskMappingEntry("acme/checkout", 7, ("team2:task:ci-fixture",)),)
    )
    providers = ChangeIntelligenceProviders(
        organization=mock.organization,
        project_task=HybridMappedProjectTaskProvider(mock.project_task, mapping),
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
    pipeline = MagicMock()
    pipeline.run = AsyncMock(
        side_effect=lambda request: MagicMock(
            repository_id=repo_id,
            pull_request_number=request.pull_request_number,
            base_revision="a" * 40,
            head_revision="b" * 40,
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
        lambda **kwargs: pipeline,
    )
    monkeypatch.setattr(
        "app.change_intelligence.services.poc_dashboard._present",
        lambda result: PocPullRequest(
            id=f"{result.repository_id}:{result.pull_request_number}",
            pull_request_number=result.pull_request_number,
            title="Hybrid live PR",
            repository_name="acme/checkout",
        ),
    )

    dashboard = await build_poc_dashboard(
        data_mode="hybrid",
        github_client=github_client,
        pull_request_number=None,
    )
    assert dashboard.selection is not None
    assert dashboard.selection.available_pull_request_numbers == [7, 8, 9]
    assert [row.pull_request_number for row in dashboard.pull_requests] == [7, 8, 9]
    assert pipeline.run.await_count == 3
    assert not any(
        "one open pull request only" in item.lower()
        for item in dashboard.evidence_limitations
    )


def test_dashboard_route_hybrid_missing_credentials_returns_422(
    hybrid_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CI_DATA_MODE", "hybrid")
    monkeypatch.setenv("CI_HYBRID_REPOSITORY", "acme/checkout")
    monkeypatch.setenv(
        "CREDENTIALS_ENCRYPTION_KEY", hybrid_settings.credentials_encryption_key
    )
    monkeypatch.setenv(
        "CREDENTIALS_FILE_PATH", hybrid_settings.credentials_file_path
    )
    monkeypatch.setenv("CI_MAPPING_STORE_BACKEND", "memory")
    get_settings.cache_clear()
    store = reset_mapping_review_store_for_tests()
    app.dependency_overrides[get_mapping_review_store] = lambda: store
    client = TestClient(app)
    try:
        response = client.get("/api/v1/change-intelligence/poc/dashboard")
        assert response.status_code == 422
        body = response.json()
        assert body["code"] == "ci_hybrid_misconfigured"
        assert "GitHub" in body["message"] or "CI_HYBRID" in body["message"] or "connected" in body["message"].lower()
    finally:
        app.dependency_overrides.clear()
        reset_mapping_review_store_for_tests()
        get_settings.cache_clear()


def test_require_hybrid_github_client_selects_matching_org_connection(
    hybrid_settings: Settings,
) -> None:
    from app.services.credential_store import (
        CONNECTION_STATUS_CONNECTED,
        StoredGitHubConnection,
    )

    matching = StoredGitHubConnection(
        organisation="acme",
        personal_access_token="pat-acme",
        connection_id="c-acme",
        status=CONNECTION_STATUS_CONNECTED,
    )
    other = StoredGitHubConnection(
        organisation="other-org",
        personal_access_token="pat-other",
        connection_id="c-other",
        status=CONNECTION_STATUS_CONNECTED,
    )

    class StubIntegration(GitHubIntegrationService):
        def _load_connections(self):  # type: ignore[override]
            return [other, matching]

        def _load_connection(self):  # type: ignore[override]
            return other

    resolved = require_hybrid_github_client(
        hybrid_settings, integration=StubIntegration(hybrid_settings)
    )
    assert resolved.organisation == "acme"
    assert resolved._token == "pat-acme"


def test_require_hybrid_github_client_rejects_cross_org_token(
    hybrid_settings: Settings,
) -> None:
    from app.services.credential_store import (
        CONNECTION_STATUS_CONNECTED,
        StoredGitHubConnection,
    )

    other = StoredGitHubConnection(
        organisation="other-org",
        personal_access_token="pat-other",
        connection_id="c-other",
        status=CONNECTION_STATUS_CONNECTED,
    )

    class StubIntegration(GitHubIntegrationService):
        def _load_connections(self):  # type: ignore[override]
            return [other]

        def _load_connection(self):  # type: ignore[override]
            return other

    with pytest.raises(HybridConfigurationError, match="repository owner 'acme'"):
        require_hybrid_github_client(
            hybrid_settings, integration=StubIntegration(hybrid_settings)
        )

"""Hybrid Phase 3 — explicit live PR → mock task mapping."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from cryptography.fernet import Fernet

from app.change_intelligence.providers.data_mode import (
    create_hybrid_providers,
    create_mock_mode_providers,
    create_providers_for_data_mode,
    describe_data_mode,
)
from app.change_intelligence.providers.github_live import LivePullRequestProvider
from app.change_intelligence.providers.github_live_checks import (
    LiveContinuousIntegrationProvider,
)
from app.change_intelligence.providers.github_live_mapping import repository_id_for
from app.change_intelligence.providers.github_live_snapshot import (
    LiveRepositorySnapshotProvider,
)
from app.change_intelligence.providers.hybrid_mapping import (
    HybridMappedProjectTaskProvider,
    HybridPrTaskMapping,
    HybridPrTaskMappingEntry,
    parse_hybrid_pr_task_mapping,
)
from app.change_intelligence.providers.mock import (
    SUBTASK_ID,
    TASK_ID,
    MockOrganizationProvider,
    MockPullRequestProvider,
    MockProjectTaskProvider,
)
from app.change_intelligence.schemas.context import (
    BranchContext,
    GitHubActorContext,
    PullRequestBundle,
    PullRequestContext,
    RepositoryContext,
    ResolutionStatus,
    SourceSystem,
    TaskResolutionMethod,
)
from app.change_intelligence.services.relationship_mapping import (
    RelationshipMappingService,
)
from app.clients.github_client import GitHubClient
from app.core.config import Settings, get_settings


@pytest.fixture(autouse=True)
def _clear_settings_cache():
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        credentials_encryption_key=Fernet.generate_key().decode(),
        credentials_file_path=str(tmp_path / "github_connection.enc"),
        workflow_registry_file_path=str(tmp_path / "deployment_workflow_registry.enc"),
        github_api_base_url="https://api.github.test",
        ci_data_mode="hybrid",
        ci_hybrid_repository="acme/checkout",
    )


@pytest.fixture
def github_client(settings: Settings) -> GitHubClient:
    return GitHubClient(settings, token="test-token", organisation="acme")


def _live_shaped_bundle(
    *,
    number: int,
    full_name: str = "acme/checkout",
    creator_login: str = "live-github-user",
) -> PullRequestBundle:
    repository_id = repository_id_for(full_name)
    repository = RepositoryContext(
        repository_id=repository_id,
        full_name=full_name,
        default_branch="main",
    )
    pull_request = PullRequestContext(
        pull_request_id=f"github:pull_request:{full_name}:{number}",
        repository_id=repository_id,
        number=number,
        title="Should never drive task mapping",
        body="Filename clues must be ignored",
        state="open",
        creator=GitHubActorContext(
            login=creator_login, source_id=f"github:user:{creator_login}"
        ),
        contributors=[],
        task_references=[],
        base_branch="main",
        head_branch="feature/ignore-me",
    )
    return PullRequestBundle(
        repository=repository,
        pull_request=pull_request,
        base=BranchContext(
            repository_id=repository_id,
            name="main",
            commit_sha="1" * 40,
            task_references=[],
        ),
        head=BranchContext(
            repository_id=repository_id,
            name="feature/ignore-me",
            commit_sha="2" * 40,
            task_references=[],
        ),
        commits=[],
        changed_files=[],
        reviews=[],
    )


def test_parse_hybrid_pr_task_mapping_object_and_list_forms() -> None:
    as_object = parse_hybrid_pr_task_mapping(
        '{"acme/checkout#42":"team2:task:ci-fixture","acme/checkout#43":["a","b"]}'
    )
    assert as_object.lookup("github:repository:acme/checkout", 42) is not None
    assert as_object.lookup("acme/checkout", 42).task_ids == (TASK_ID,)
    assert as_object.lookup("acme/checkout", 43).task_ids == ("a", "b")

    as_list = parse_hybrid_pr_task_mapping(
        '[{"repository":"acme/checkout","pull_request":99,"task_ids":[],"status":"missing"}]'
    )
    entry = as_list.lookup("acme/checkout", 99)
    assert entry is not None
    assert entry.status == ResolutionStatus.MISSING
    assert entry.task_ids == ()


def test_parse_hybrid_pr_task_mapping_rejects_invalid_json() -> None:
    with pytest.raises(ValueError, match="valid JSON"):
        parse_hybrid_pr_task_mapping("{not-json")


def test_require_hybrid_pr_task_mapping_maps_errors_to_configuration_error() -> None:
    from app.change_intelligence.providers.hybrid_runtime import (
        HybridConfigurationError,
        require_hybrid_pr_task_mapping,
    )

    with pytest.raises(HybridConfigurationError, match="CI_HYBRID_PR_TASK_MAP"):
        require_hybrid_pr_task_mapping(raw="{not-json")


@pytest.mark.asyncio
async def test_hybrid_mapped_provider_mapped_unmapped_ambiguous_conflicting() -> None:
    inner = MockProjectTaskProvider()
    mapping = HybridPrTaskMapping(
        entries=(
            HybridPrTaskMappingEntry("acme/checkout", 10, (TASK_ID,)),
            HybridPrTaskMappingEntry("acme/checkout", 11, ()),
            HybridPrTaskMappingEntry("acme/checkout", 12, (TASK_ID, SUBTASK_ID)),
            HybridPrTaskMappingEntry(
                "acme/checkout",
                13,
                (TASK_ID, SUBTASK_ID),
                status=ResolutionStatus.CONFLICTING,
            ),
        )
    )
    provider = HybridMappedProjectTaskProvider(inner, mapping)
    repo = "github:repository:acme/checkout"

    mapped = await provider.resolve_task_for_pull_request(repo, 10)
    assert mapped.status == ResolutionStatus.RESOLVED
    assert mapped.source_id == TASK_ID
    assert mapped.value is not None
    assert mapped.value.task_id == TASK_ID

    unmapped_explicit = await provider.resolve_task_for_pull_request(repo, 11)
    assert unmapped_explicit.status == ResolutionStatus.MISSING
    assert "unmapped" in (unmapped_explicit.message or "").lower()

    # Unlisted live repo/PR falls through to mock Team 2 (no matching fixture key).
    unlisted = await provider.resolve_task_for_pull_request(repo, 999)
    assert unlisted.status == ResolutionStatus.MISSING

    ambiguous = await provider.resolve_task_for_pull_request(repo, 12)
    assert ambiguous.status == ResolutionStatus.AMBIGUOUS
    assert ambiguous.candidate_source_ids == (TASK_ID, SUBTASK_ID)

    conflicting = await provider.resolve_task_for_pull_request(repo, 13)
    assert conflicting.status == ResolutionStatus.CONFLICTING


@pytest.mark.asyncio
async def test_relationship_mapping_uses_hybrid_map_not_title_or_author() -> None:
    mapping = HybridPrTaskMapping(
        entries=(
            HybridPrTaskMappingEntry("acme/checkout", 42, (TASK_ID,)),
            HybridPrTaskMappingEntry("acme/checkout", 43, ()),
            HybridPrTaskMappingEntry("acme/checkout", 44, (TASK_ID, SUBTASK_ID)),
        )
    )
    team2 = HybridMappedProjectTaskProvider(MockProjectTaskProvider(), mapping)
    service = RelationshipMappingService()

    mapped = await service.resolve_task_for_bundle(
        _live_shaped_bundle(number=42, creator_login="totally-unknown"),
        team2,
        requested_at=datetime.now(UTC),
    )
    assert mapped.context.status == ResolutionStatus.RESOLVED
    assert mapped.context.method == TaskResolutionMethod.TEAM2_PROVIDER
    assert mapped.task is not None
    assert mapped.task.task_id == TASK_ID

    unmapped = await service.resolve_task_for_bundle(
        _live_shaped_bundle(number=43, creator_login="mina-kapoor"),
        team2,
        requested_at=datetime.now(UTC),
    )
    assert unmapped.context.status == ResolutionStatus.MISSING
    assert unmapped.task is None

    ambiguous = await service.resolve_task_for_bundle(
        _live_shaped_bundle(number=44),
        team2,
        requested_at=datetime.now(UTC),
    )
    assert ambiguous.context.status == ResolutionStatus.AMBIGUOUS
    assert set(ambiguous.context.candidate_task_ids) == {TASK_ID, SUBTASK_ID}
    assert ambiguous.task is None


@pytest.mark.asyncio
async def test_create_hybrid_providers_combines_mock_team_data_with_live_github(
    github_client: GitHubClient,
    settings: Settings,
) -> None:
    mapping = parse_hybrid_pr_task_mapping(
        '{"acme/checkout#7":"team2:task:ci-fixture"}'
    )
    providers = create_hybrid_providers(
        world="unit",
        github_client=github_client,
        pr_task_mapping=mapping,
        settings=settings,
    )
    assert isinstance(providers.organization, MockOrganizationProvider)
    assert isinstance(providers.project_task, HybridMappedProjectTaskProvider)
    assert isinstance(providers.pull_request, LivePullRequestProvider)
    assert isinstance(providers.repository_snapshot, LiveRepositorySnapshotProvider)
    assert isinstance(
        providers.continuous_integration, LiveContinuousIntegrationProvider
    )

    github_client.get_pull_request = AsyncMock(
        return_value={
            "number": 7,
            "title": "Live",
            "body": None,
            "state": "open",
            "user": {"login": "live-actor"},
            "base": {
                "ref": "main",
                "sha": "1" * 40,
                "repo": {"full_name": "acme/checkout"},
            },
            "head": {"ref": "feat", "sha": "2" * 40},
            "created_at": "2026-03-01T10:00:00Z",
            "updated_at": "2026-03-01T11:00:00Z",
        }
    )
    github_client.get_repository = AsyncMock(
        return_value={
            "full_name": "acme/checkout",
            "default_branch": "main",
            "updated_at": "2026-03-01T00:00:00Z",
        }
    )
    github_client.list_pull_request_commits = AsyncMock(return_value=([], False))
    github_client.list_pull_request_files = AsyncMock(return_value=([], False))
    github_client.list_pull_request_reviews = AsyncMock(return_value=([], False))

    bundle = await providers.pull_request.get_pull_request_bundle(
        "github:repository:acme/checkout", 7
    )
    assert bundle is not None
    assert bundle.pull_request.creator is not None
    assert bundle.pull_request.creator.login == "live-actor"
    assert bundle.pull_request.task_references == []

    resolution = await providers.project_task.resolve_task_for_pull_request(
        bundle.repository.repository_id, 7
    )
    assert resolution.status == ResolutionStatus.RESOLVED
    assert resolution.source_id == TASK_ID

    # Live GitHub actors stay distinct from Team 1 employees.
    employees = await providers.organization.list_employees()
    employee_ids = {employee.employee_id for employee in employees}
    assert "github:user:live-actor" not in employee_ids
    assert all(not emp.employee_id.startswith("github:") for emp in employees)


def test_mock_mode_providers_unchanged_without_hybrid_overlay() -> None:
    providers = create_mock_mode_providers(world="unit")
    assert isinstance(providers.project_task, MockProjectTaskProvider)
    assert isinstance(providers.pull_request, MockPullRequestProvider)
    assert not isinstance(providers.project_task, HybridMappedProjectTaskProvider)


def test_create_providers_for_data_mode_hybrid_provenance_with_live_client(
    github_client: GitHubClient,
    settings: Settings,
) -> None:
    providers, provenance = create_providers_for_data_mode(
        "hybrid",
        world="unit",
        github_client=github_client,
        pr_task_mapping=HybridPrTaskMapping(),
        settings=settings,
    )
    assert provenance.github == "live"
    assert provenance.github_live_ready is True
    assert provenance.team1 == "mock"
    assert provenance.team2 == "mock"
    assert isinstance(providers.pull_request, LivePullRequestProvider)
    assert isinstance(providers.project_task, HybridMappedProjectTaskProvider)


def test_describe_data_mode_hybrid_without_live_stays_mock_github() -> None:
    provenance = describe_data_mode("hybrid", world="unit", github_live=False)
    assert provenance.github == "mock"
    assert provenance.github_live_ready is False
    assert "without a GitHub client" in provenance.summary


def test_create_hybrid_providers_rejects_none_client(settings: Settings) -> None:
    from app.change_intelligence.providers.hybrid_runtime import HybridConfigurationError

    with pytest.raises(HybridConfigurationError, match="no mock GitHub fallback"):
        create_hybrid_providers(
            world="unit",
            settings=settings,
            github_client=None,
            pr_task_mapping=HybridPrTaskMapping(),
        )

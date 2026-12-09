"""Live GitHub PullRequestProvider tests with a mocked GitHubClient."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import pytest
from cryptography.fernet import Fernet

from app.change_intelligence.providers.data_mode import create_hybrid_providers
from app.change_intelligence.providers.errors import ProviderUnavailableError
from app.change_intelligence.providers.github_live import (
    LivePullRequestProvider,
    create_live_pull_request_provider,
)
from app.change_intelligence.schemas.context import SourceSystem
from app.clients.github_client import GitHubClient
from app.core.config import Settings
from app.core.exceptions import GitHubRateLimitError, NotFoundError


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        credentials_encryption_key=Fernet.generate_key().decode(),
        credentials_file_path=str(tmp_path / "github_connection.enc"),
        workflow_registry_file_path=str(tmp_path / "deployment_workflow_registry.enc"),
        github_api_base_url="https://api.github.test",
        github_api_timeout_seconds=5.0,
        github_api_transient_retries=0,
        github_api_retry_backoff_seconds=0.0,
        ci_hybrid_repository="acme/checkout",
    )


@pytest.fixture
def github_client(settings: Settings) -> GitHubClient:
    return GitHubClient(settings, token="test-token", organisation="acme")


def _pr_payload(number: int = 42) -> dict[str, Any]:
    return {
        "number": number,
        "title": "Live reservation change",
        "body": "Adds reserve()",
        "state": "open",
        "user": {"login": "mina"},
        "created_at": "2026-03-01T10:00:00Z",
        "updated_at": "2026-03-01T11:00:00Z",
        "merged_at": None,
        "base": {
            "ref": "main",
            "sha": "1" * 40,
            "repo": {"full_name": "acme/checkout"},
        },
        "head": {"ref": "feature/reserve", "sha": "2" * 40},
    }


@pytest.mark.asyncio
async def test_list_repositories_paginates_organisation_repos(
    github_client: GitHubClient,
) -> None:
    provider = LivePullRequestProvider(
        github_client, organisation="acme", max_list_pages=5, per_page=2
    )
    github_client.list_organisation_repositories = AsyncMock(
        side_effect=[
            (
                [
                    {
                        "full_name": "acme/checkout",
                        "default_branch": "main",
                        "updated_at": "2026-03-01T00:00:00Z",
                    },
                    {
                        "full_name": "acme/payments",
                        "default_branch": "main",
                        "updated_at": "2026-03-01T00:00:00Z",
                    },
                ],
                True,
            ),
            (
                [
                    {
                        "full_name": "acme/inventory",
                        "default_branch": "develop",
                        "updated_at": "2026-03-02T00:00:00Z",
                    }
                ],
                False,
            ),
        ]
    )

    repositories = await provider.list_repositories()
    assert [repo.full_name for repo in repositories] == [
        "acme/checkout",
        "acme/payments",
        "acme/inventory",
    ]
    assert all(repo.source == SourceSystem.GITHUB for repo in repositories)
    assert github_client.list_organisation_repositories.await_count == 2


@pytest.mark.asyncio
async def test_list_repositories_allowlist_uses_get_repository(
    github_client: GitHubClient,
) -> None:
    provider = create_live_pull_request_provider(
        github_client,
        repository_full_names=["Acme/Checkout"],
    )
    github_client.get_repository = AsyncMock(
        return_value={
            "full_name": "acme/checkout",
            "default_branch": "main",
            "updated_at": "2026-03-01T00:00:00Z",
        }
    )
    github_client.list_organisation_repositories = AsyncMock()

    repositories = await provider.list_repositories()
    assert len(repositories) == 1
    assert repositories[0].repository_id == "github:repository:acme/checkout"
    github_client.get_repository.assert_awaited_once_with("acme", "checkout")
    github_client.list_organisation_repositories.assert_not_awaited()


@pytest.mark.asyncio
async def test_get_pull_request_bundle_maps_commits_files_reviews(
    github_client: GitHubClient,
) -> None:
    provider = LivePullRequestProvider(github_client, organisation="acme", per_page=100)
    github_client.get_pull_request = AsyncMock(return_value=_pr_payload(42))
    github_client.get_repository = AsyncMock(
        return_value={
            "full_name": "acme/checkout",
            "default_branch": "main",
            "updated_at": "2026-03-01T00:00:00Z",
        }
    )
    github_client.list_pull_request_commits = AsyncMock(
        return_value=(
            [
                {
                    "sha": "2" * 40,
                    "commit": {
                        "message": "Implement reserve",
                        "author": {"name": "Mina", "date": "2026-03-01T10:30:00Z"},
                    },
                    "author": {"login": "mina"},
                }
            ],
            False,
        )
    )
    github_client.list_pull_request_files = AsyncMock(
        return_value=(
            [
                {
                    "filename": "src/reserve.py",
                    "status": "modified",
                    "additions": 4,
                    "deletions": 0,
                    "patch": "+def reserve():\n+    pass\n",
                }
            ],
            False,
        )
    )
    github_client.list_pull_request_reviews = AsyncMock(
        return_value=(
            [
                {
                    "id": 501,
                    "state": "APPROVED",
                    "user": {"login": "dana-li"},
                    "commit_id": "2" * 40,
                    "submitted_at": "2026-03-01T12:00:00Z",
                    "body": "Looks good",
                }
            ],
            False,
        )
    )

    bundle = await provider.get_pull_request_bundle(
        "github:repository:acme/checkout", 42
    )
    assert bundle is not None
    assert bundle.repository.full_name == "acme/checkout"
    assert bundle.pull_request.number == 42
    assert bundle.pull_request.task_references == []
    assert bundle.base.commit_sha == "1" * 40
    assert bundle.head.commit_sha == "2" * 40
    assert bundle.head.name == "feature/reserve"
    assert len(bundle.commits) == 1
    assert bundle.commits[0].message == "Implement reserve"
    assert len(bundle.changed_files) == 1
    assert bundle.changed_files[0].diff is not None
    assert len(bundle.reviews) == 1
    assert bundle.reviews[0].reviewer is not None
    assert bundle.reviews[0].reviewer.login == "dana-li"
    assert {actor.login for actor in bundle.pull_request.contributors} == {
        "mina",
        "dana-li",
    }


@pytest.mark.asyncio
async def test_get_pull_request_bundle_returns_none_when_missing(
    github_client: GitHubClient,
) -> None:
    provider = LivePullRequestProvider(github_client, organisation="acme")
    github_client.get_pull_request = AsyncMock(
        side_effect=NotFoundError("Pull request not found or not accessible with this token.")
    )
    bundle = await provider.get_pull_request_bundle("acme/checkout", 999)
    assert bundle is None


@pytest.mark.asyncio
async def test_list_pull_requests_wraps_rate_limit(
    github_client: GitHubClient,
) -> None:
    provider = LivePullRequestProvider(github_client, organisation="acme")
    github_client.list_pull_requests = AsyncMock(
        side_effect=GitHubRateLimitError("GitHub API rate limit exceeded.")
    )
    with pytest.raises(ProviderUnavailableError) as exc_info:
        await provider.list_pull_requests("github:repository:acme/checkout")
    assert exc_info.value.provider == SourceSystem.GITHUB
    assert "rate limit" in exc_info.value.message.lower()


@pytest.mark.asyncio
async def test_list_pull_requests_paginates(github_client: GitHubClient) -> None:
    provider = LivePullRequestProvider(
        github_client, organisation="acme", max_list_pages=3, per_page=1
    )
    github_client.list_pull_requests = AsyncMock(
        side_effect=[
            ([_pr_payload(1)], True),
            ([_pr_payload(2)], True),
            ([_pr_payload(3)], False),
        ]
    )
    pull_requests = await provider.list_pull_requests("acme/checkout")
    assert [pr.number for pr in pull_requests] == [1, 2, 3]
    assert github_client.list_pull_requests.await_count == 3


def test_hybrid_factory_without_client_raises(settings: Settings) -> None:
    """Without a GitHubClient, hybrid fails closed (no silent mock GitHub)."""
    from app.change_intelligence.providers.hybrid_runtime import HybridConfigurationError

    with pytest.raises(HybridConfigurationError, match="no mock GitHub fallback"):
        create_hybrid_providers(world="unit", settings=settings, github_client=None)


def test_hybrid_factory_with_client_uses_live_pull_request_provider(
    github_client: GitHubClient, settings: Settings
) -> None:
    providers = create_hybrid_providers(
        world="unit", github_client=github_client, settings=settings
    )
    assert isinstance(providers.pull_request, LivePullRequestProvider)


@pytest.mark.asyncio
async def test_list_pull_request_commits_client_method_uses_request(
    github_client: GitHubClient,
) -> None:
    import httpx

    response = httpx.Response(
        200,
        json=[{"sha": "a" * 40, "commit": {"message": "x"}}],
        request=httpx.Request(
            "GET", "https://api.github.test/repos/acme/checkout/pulls/1/commits"
        ),
        headers={},
    )
    github_client.request = AsyncMock(return_value=response)
    payloads, has_next = await github_client.list_pull_request_commits(
        "acme", "checkout", 1, page=1, per_page=30
    )
    assert len(payloads) == 1
    assert has_next is False
    github_client.request.assert_awaited_once()
    args, _kwargs = github_client.request.await_args
    assert args[0] == "GET"
    assert args[1] == "/repos/acme/checkout/pulls/1/commits"

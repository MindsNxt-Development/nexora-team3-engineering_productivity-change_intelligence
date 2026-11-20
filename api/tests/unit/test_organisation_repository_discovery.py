"""Organisation-wide repository discovery for Module 3 org-level metrics foundation."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from app.clients.github_client import GitHubClient
from app.core.exceptions import GitHubAPIError, GitHubRateLimitError
from app.services.repository_service import RepositoryService

ORG = "acme-org"


def _repo(
    repo_id: int,
    name: str,
    *,
    archived: bool = False,
    fork: bool = False,
    disabled: bool = False,
    private: bool = False,
) -> dict:
    return {
        "id": repo_id,
        "name": name,
        "full_name": f"{ORG}/{name}",
        "owner": {"login": ORG},
        "description": f"{name} description",
        "html_url": f"https://github.com/{ORG}/{name}",
        "private": private,
        "visibility": "private" if private else "public",
        "default_branch": "main",
        "language": "Python",
        "created_at": "2024-01-01T00:00:00Z",
        "updated_at": "2024-06-01T00:00:00Z",
        "pushed_at": "2024-06-02T00:00:00Z",
        "archived": archived,
        "disabled": disabled,
        "fork": fork,
        "stargazers_count": 0,
        "forks_count": 0,
    }


def _service(mock: AsyncMock | None = None) -> tuple[RepositoryService, AsyncMock]:
    client = AsyncMock(spec=GitHubClient)
    client.organisation = ORG
    if mock is not None:
        client.list_organisation_repositories = mock
    else:
        client.list_organisation_repositories = AsyncMock(return_value=([], False))
    return RepositoryService(client), client.list_organisation_repositories


@pytest.mark.asyncio
async def test_one_page_discovery() -> None:
    payloads = [_repo(1, "alpha"), _repo(2, "beta")]
    service, mocked = _service(AsyncMock(return_value=(payloads, False)))

    result = await service.discover_organisation_repositories()

    assert result.organisation == ORG
    assert result.discovery_complete is True
    assert result.truncated is False
    assert result.pages_fetched == 1
    assert result.total_discovered == 2
    assert result.eligible_count == 2
    assert [r.full_name for r in result.repositories] == [
        f"{ORG}/alpha",
        f"{ORG}/beta",
    ]
    mocked.assert_awaited_once()
    kwargs = mocked.await_args.kwargs
    assert kwargs["page"] == 1
    assert kwargs["per_page"] == 100
    assert kwargs["type"] == "all"


@pytest.mark.asyncio
async def test_multi_page_discovery() -> None:
    page1 = [_repo(1, "alpha"), _repo(2, "beta")]
    page2 = [_repo(3, "gamma")]

    async def list_repos(*, page: int, **kwargs):
        if page == 1:
            return page1, True
        if page == 2:
            return page2, False
        raise AssertionError(f"unexpected page {page}")

    service, mocked = _service(AsyncMock(side_effect=list_repos))
    result = await service.discover_organisation_repositories()

    assert result.discovery_complete is True
    assert result.pages_fetched == 2
    assert result.total_discovered == 3
    assert result.eligible_count == 3
    assert {r.full_name for r in result.repositories} == {
        f"{ORG}/alpha",
        f"{ORG}/beta",
        f"{ORG}/gamma",
    }
    assert mocked.await_count == 2


@pytest.mark.asyncio
async def test_more_than_one_hundred_repositories() -> None:
    """Two full pages of 100 + remainder proves pagination beyond the FE page-1 cap."""

    async def list_repos(*, page: int, per_page: int, **kwargs):
        assert per_page == 100
        if page == 1:
            return [_repo(i, f"repo-{i:03d}") for i in range(1, 101)], True
        if page == 2:
            return [_repo(i, f"repo-{i:03d}") for i in range(101, 201)], True
        if page == 3:
            return [_repo(i, f"repo-{i:03d}") for i in range(201, 206)], False
        raise AssertionError(f"unexpected page {page}")

    service, mocked = _service(AsyncMock(side_effect=list_repos))
    result = await service.discover_organisation_repositories()

    assert result.discovery_complete is True
    assert result.pages_fetched == 3
    assert result.total_discovered == 205
    assert result.eligible_count == 205
    assert len(result.repositories) == 205
    assert mocked.await_count == 3


@pytest.mark.asyncio
async def test_excludes_archived_fork_and_disabled_by_default() -> None:
    payloads = [
        _repo(1, "active"),
        _repo(2, "old", archived=True),
        _repo(3, "forked", fork=True),
        _repo(4, "broken", disabled=True),
        _repo(5, "private-ok", private=True),
    ]
    service, _ = _service(AsyncMock(return_value=(payloads, False)))

    result = await service.discover_organisation_repositories()

    assert result.total_discovered == 5
    assert result.eligible_count == 2
    assert {r.full_name for r in result.repositories} == {
        f"{ORG}/active",
        f"{ORG}/private-ok",
    }
    assert result.excluded.archived == 1
    assert result.excluded.fork == 1
    assert result.excluded.disabled == 1
    assert all(not r.archived and not r.fork and not r.disabled for r in result.repositories)


@pytest.mark.asyncio
async def test_includes_accessible_private_repositories() -> None:
    payloads = [
        _repo(1, "public-app", private=False),
        _repo(2, "secret-app", private=True),
    ]
    service, _ = _service(AsyncMock(return_value=(payloads, False)))

    result = await service.discover_organisation_repositories()

    assert result.eligible_count == 2
    private = next(r for r in result.repositories if r.full_name.endswith("secret-app"))
    assert private.private is True
    assert private.visibility == "private"


@pytest.mark.asyncio
async def test_empty_organisation() -> None:
    service, mocked = _service(AsyncMock(return_value=([], False)))

    result = await service.discover_organisation_repositories()

    assert result.discovery_complete is True
    assert result.truncated is False
    assert result.total_discovered == 0
    assert result.eligible_count == 0
    assert result.repositories == []
    assert result.pages_fetched == 1
    mocked.assert_awaited_once()


@pytest.mark.asyncio
async def test_pagination_failure_marks_incomplete() -> None:
    async def list_repos(*, page: int, **kwargs):
        if page == 1:
            return [_repo(1, "alpha")], True
        raise GitHubAPIError("Unexpected GitHub repositories response.")

    service, _ = _service(AsyncMock(side_effect=list_repos))
    result = await service.discover_organisation_repositories()

    assert result.discovery_complete is False
    assert result.truncated is True
    assert result.pages_fetched == 1
    assert result.total_discovered == 1
    assert result.eligible_count == 1
    assert any("interrupted" in note.lower() for note in result.truncation_notes)
    assert any("Unexpected GitHub repositories response" in w for w in result.warnings)


@pytest.mark.asyncio
async def test_rate_limit_failure_marks_incomplete() -> None:
    async def list_repos(*, page: int, **kwargs):
        if page == 1:
            return [_repo(1, "alpha"), _repo(2, "beta")], True
        raise GitHubRateLimitError("GitHub API rate limit exceeded.", retry_after=60)

    service, _ = _service(AsyncMock(side_effect=list_repos))
    result = await service.discover_organisation_repositories()

    assert result.discovery_complete is False
    assert result.truncated is True
    assert result.pages_fetched == 1
    assert result.total_discovered == 2
    assert any("rate limit" in note.lower() for note in result.truncation_notes)
    assert any("rate limit" in w.lower() for w in result.warnings)


@pytest.mark.asyncio
async def test_safety_page_limit_incomplete_metadata() -> None:
    async def list_repos(*, page: int, **kwargs):
        # Always claim another page so the safety bound trips.
        return [_repo(page, f"repo-{page}")], True

    service, mocked = _service(AsyncMock(side_effect=list_repos))
    result = await service.discover_organisation_repositories(max_pages=3, per_page=1)

    assert result.discovery_complete is False
    assert result.truncated is True
    assert result.pages_fetched == 3
    assert result.total_discovered == 3
    assert any("safety page" in w.lower() for w in result.warnings)
    assert any("stopped after 3 page" in note.lower() for note in result.truncation_notes)
    assert mocked.await_count == 3


@pytest.mark.asyncio
async def test_existing_paginated_list_repositories_unchanged() -> None:
    payloads = [_repo(1, "alpha")]
    service, mocked = _service(AsyncMock(return_value=(payloads, True)))

    page = await service.list_repositories(page=1, per_page=30)

    assert len(page.items) == 1
    assert page.has_next is True
    assert page.page == 1
    assert page.per_page == 30
    kwargs = mocked.await_args.kwargs
    assert kwargs["page"] == 1
    assert kwargs["per_page"] == 30


@pytest.mark.asyncio
async def test_missing_organisation_on_client() -> None:
    client = AsyncMock(spec=GitHubClient)
    client.organisation = ""
    client.list_organisation_repositories = AsyncMock()
    service = RepositoryService(client)

    result = await service.discover_organisation_repositories()

    assert result.discovery_complete is False
    assert result.truncated is True
    assert result.repositories == []
    client.list_organisation_repositories.assert_not_awaited()

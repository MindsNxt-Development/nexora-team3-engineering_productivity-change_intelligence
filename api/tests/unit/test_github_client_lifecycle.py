"""Priority 3 — GitHubClient HTTP reuse, PAT isolation, and request-local memo."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from cryptography.fernet import Fernet

from app.clients.github_client import GitHubClient
from app.core.config import Settings
from app.core.exceptions import GitHubRateLimitError, GitHubTimeoutError


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        credentials_encryption_key=Fernet.generate_key().decode(),
        credentials_file_path=str(tmp_path / "github_connection.enc"),
        workflow_registry_file_path=str(tmp_path / "deployment_workflow_registry.enc"),
        github_api_timeout_seconds=5.0,
        github_api_transient_retries=1,
        github_api_retry_backoff_seconds=0.0,
        github_api_base_url="https://api.github.test",
    )


def _response(status: int = 200, *, json_body: Any = None) -> httpx.Response:
    request = httpx.Request("GET", "https://api.github.test/user")
    if json_body is not None:
        return httpx.Response(status, json=json_body, request=request)
    return httpx.Response(status, json={}, request=request)


@pytest.mark.asyncio
async def test_multiple_requests_reuse_same_http_client(settings: Settings) -> None:
    client = GitHubClient(settings, token="tok_a", organisation="org")
    mock_http = AsyncMock()
    mock_http.request = AsyncMock(return_value=_response(json_body={"ok": True}))
    mock_http.aclose = AsyncMock()
    client._http = mock_http

    await client.request("GET", "/user")
    await client.request("GET", "/user")
    await client.request("GET", "/orgs/org")

    assert mock_http.request.await_count == 3
    assert client._ensure_http() is mock_http
    await client.aclose()
    mock_http.aclose.assert_awaited()
    assert client._http is None


@pytest.mark.asyncio
async def test_ensure_http_creates_single_async_client(settings: Settings) -> None:
    client = GitHubClient(settings, token="tok_reuse", organisation="org")
    first = client._ensure_http()
    second = client._ensure_http()
    assert first is second
    assert isinstance(first, httpx.AsyncClient)
    await client.aclose()
    assert client._http is None


@pytest.mark.asyncio
async def test_ensure_http_ready_warms_shared_session(settings: Settings) -> None:
    client = GitHubClient(settings, token="tok_warm", organisation="org")
    assert client._http is None
    client.ensure_http_ready()
    warmed = client._http
    assert isinstance(warmed, httpx.AsyncClient)
    client.ensure_http_ready()
    assert client._http is warmed
    await client.aclose()
    assert client._http is None


@pytest.mark.asyncio
async def test_separate_clients_for_different_pats(settings: Settings) -> None:
    a = GitHubClient(settings, token="token_one", organisation="org")
    b = GitHubClient(settings, token="token_two", organisation="org")
    http_a = a._ensure_http()
    http_b = b._ensure_http()
    assert http_a is not http_b
    assert http_a.headers["Authorization"] == "Bearer token_one"
    assert http_b.headers["Authorization"] == "Bearer token_two"
    await a.aclose()
    await b.aclose()


@pytest.mark.asyncio
async def test_rate_limit_propagates_without_retry_loop(settings: Settings) -> None:
    client = GitHubClient(settings, token="tok", organisation="org")
    request = httpx.Request("GET", "https://api.github.test/user")
    limited = httpx.Response(
        403,
        headers={"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "1700000000"},
        json={"message": "API rate limit exceeded"},
        request=request,
    )
    mock_http = AsyncMock()
    mock_http.request = AsyncMock(return_value=limited)
    mock_http.aclose = AsyncMock()
    with patch.object(client, "_ensure_http", return_value=mock_http):
        with pytest.raises(GitHubRateLimitError):
            await client.request("GET", "/user")
    assert mock_http.request.await_count == 1
    await client.aclose()


@pytest.mark.asyncio
async def test_timeout_retries_then_raises(settings: Settings) -> None:
    client = GitHubClient(settings, token="tok", organisation="org")
    mock_http = AsyncMock()
    mock_http.request = AsyncMock(side_effect=httpx.TimeoutException("slow"))
    mock_http.aclose = AsyncMock()
    with patch.object(client, "_ensure_http", return_value=mock_http):
        with pytest.raises(GitHubTimeoutError):
            await client.request("GET", "/user")
    # initial + 1 retry (transient_retries=1)
    assert mock_http.request.await_count == 2
    assert client.transient_retries == 1
    await client.aclose()


@pytest.mark.asyncio
async def test_pr_detail_memo_avoids_duplicate_http(settings: Settings) -> None:
    client = GitHubClient(settings, token="tok", organisation="org")
    mock_http = AsyncMock()
    mock_http.request = AsyncMock(
        return_value=_response(json_body={"number": 7, "additions": 1, "deletions": 2})
    )
    mock_http.aclose = AsyncMock()
    with patch.object(client, "_ensure_http", return_value=mock_http):
        first = await client.get_pull_request("o", "r", 7)
        second = await client.get_pull_request("o", "r", 7)
    assert first == second
    assert mock_http.request.await_count == 1
    await client.aclose()


@pytest.mark.asyncio
async def test_compare_memo_avoids_duplicate_http(settings: Settings) -> None:
    client = GitHubClient(settings, token="tok", organisation="org")
    mock_http = AsyncMock()
    mock_http.request = AsyncMock(
        return_value=_response(json_body={"commits": [], "total_commits": 0})
    )
    mock_http.aclose = AsyncMock()
    with patch.object(client, "_ensure_http", return_value=mock_http):
        await client.compare_commits("o", "r", "aaa", "bbb")
        await client.compare_commits("o", "r", "aaa", "bbb")
    assert mock_http.request.await_count == 1
    await client.aclose()

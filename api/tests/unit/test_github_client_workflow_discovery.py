"""DORA Discovery Phase 1 — list workflows + Contents API on GitHubClient."""

from __future__ import annotations

import base64
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import httpx
import pytest
from cryptography.fernet import Fernet

from app.clients.github_client import GitHubClient
from app.core.config import Settings
from app.core.exceptions import (
    GitHubAPIError,
    GitHubPermissionError,
    GitHubRateLimitError,
    GitHubValidationError,
    NotFoundError,
)


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        credentials_encryption_key=Fernet.generate_key().decode(),
        credentials_file_path=str(tmp_path / "github_connection.enc"),
        workflow_registry_file_path=str(tmp_path / "deployment_workflow_registry.enc"),
        github_api_timeout_seconds=5.0,
        github_api_transient_retries=0,
        github_api_retry_backoff_seconds=0.0,
        github_api_base_url="https://api.github.test",
    )


def _response(
    status: int = 200,
    *,
    json_body: Any = None,
    headers: dict[str, str] | None = None,
    url: str = "https://api.github.test/repos/acme/demo/actions/workflows",
) -> httpx.Response:
    request = httpx.Request("GET", url)
    return httpx.Response(
        status,
        json=json_body if json_body is not None else {},
        headers=headers or {},
        request=request,
    )


def _client_with_http(settings: Settings, mock_http: AsyncMock) -> GitHubClient:
    client = GitHubClient(settings, token="tok_discovery", organisation="acme")
    mock_http.aclose = AsyncMock()
    client._http = mock_http
    return client


@pytest.mark.asyncio
async def test_list_workflows_returns_page_and_total(settings: Settings) -> None:
    workflows = [
        {
            "id": 101,
            "name": "CI",
            "path": ".github/workflows/ci.yml",
            "state": "active",
        },
        {
            "id": 202,
            "name": "Deploy Frontend (Production)",
            "path": ".github/workflows/production-frontend.yml",
            "state": "active",
        },
    ]
    mock_http = AsyncMock()
    mock_http.request = AsyncMock(
        return_value=_response(
            json_body={"total_count": 2, "workflows": workflows},
            headers={
                "Link": '<https://api.github.test/workflows?page=2>; rel="next"',
            },
        )
    )
    client = _client_with_http(settings, mock_http)

    page, has_next, total = await client.list_workflows(
        "acme", "demo", page=1, per_page=30
    )

    assert page == workflows
    assert has_next is True
    assert total == 2
    mock_http.request.assert_awaited_once()
    call_kwargs = mock_http.request.await_args
    assert call_kwargs.args[0] == "GET"
    assert call_kwargs.args[1] == "/repos/acme/demo/actions/workflows"
    assert call_kwargs.kwargs["params"]["page"] == 1
    assert call_kwargs.kwargs["params"]["per_page"] == 30
    await client.aclose()


@pytest.mark.asyncio
async def test_list_workflows_clamps_per_page(settings: Settings) -> None:
    mock_http = AsyncMock()
    mock_http.request = AsyncMock(
        return_value=_response(json_body={"total_count": 0, "workflows": []})
    )
    client = _client_with_http(settings, mock_http)

    await client.list_workflows("acme", "demo", page=0, per_page=500)
    params = mock_http.request.await_args.kwargs["params"]
    assert params["page"] == 1
    assert params["per_page"] == 100
    await client.aclose()


@pytest.mark.asyncio
async def test_list_workflows_requires_owner_and_repo(settings: Settings) -> None:
    client = GitHubClient(settings, token="tok", organisation="acme")
    with pytest.raises(GitHubValidationError, match="owner and name"):
        await client.list_workflows(" ", "demo")
    with pytest.raises(GitHubValidationError, match="owner and name"):
        await client.list_workflows("acme", "")
    await client.aclose()


@pytest.mark.asyncio
async def test_list_workflows_actions_permission_error(settings: Settings) -> None:
    mock_http = AsyncMock()
    mock_http.request = AsyncMock(
        return_value=_response(
            403,
            json_body={"message": "Resource not accessible by integration"},
            url="https://api.github.test/repos/acme/demo/actions/workflows",
        )
    )
    client = _client_with_http(settings, mock_http)

    with pytest.raises(GitHubPermissionError, match="Actions: Read"):
        await client.list_workflows("acme", "demo")
    await client.aclose()


@pytest.mark.asyncio
async def test_list_workflows_not_found(settings: Settings) -> None:
    mock_http = AsyncMock()
    mock_http.request = AsyncMock(
        return_value=_response(
            404,
            json_body={"message": "Not Found"},
            url="https://api.github.test/repos/acme/demo/actions/workflows",
        )
    )
    client = _client_with_http(settings, mock_http)

    with pytest.raises(NotFoundError, match="workflows were not found"):
        await client.list_workflows("acme", "demo")
    await client.aclose()


@pytest.mark.asyncio
async def test_list_workflows_rate_limit(settings: Settings) -> None:
    mock_http = AsyncMock()
    mock_http.request = AsyncMock(
        return_value=_response(
            403,
            json_body={"message": "API rate limit exceeded"},
            headers={
                "X-RateLimit-Remaining": "0",
                "X-RateLimit-Reset": "1700000000",
            },
            url="https://api.github.test/repos/acme/demo/actions/workflows",
        )
    )
    client = _client_with_http(settings, mock_http)

    with pytest.raises(GitHubRateLimitError):
        await client.list_workflows("acme", "demo")
    await client.aclose()


@pytest.mark.asyncio
async def test_list_workflows_rejects_malformed_payload(settings: Settings) -> None:
    mock_http = AsyncMock()
    mock_http.request = AsyncMock(return_value=_response(json_body=["not", "an", "object"]))
    client = _client_with_http(settings, mock_http)

    with pytest.raises(GitHubAPIError, match="Unexpected GitHub workflows response"):
        await client.list_workflows("acme", "demo")
    await client.aclose()


@pytest.mark.asyncio
async def test_get_repository_file_content_decodes_base64_yaml(
    settings: Settings,
) -> None:
    yaml_text = "name: Deploy\non:\n  push:\n    branches: [main]\n"
    encoded = base64.b64encode(yaml_text.encode("utf-8")).decode("ascii")
    # GitHub often inserts newlines in base64 payloads.
    wrapped = "\n".join(encoded[i : i + 40] for i in range(0, len(encoded), 40))
    payload = {
        "type": "file",
        "encoding": "base64",
        "size": len(yaml_text),
        "name": "production-frontend.yml",
        "path": ".github/workflows/production-frontend.yml",
        "content": wrapped,
        "sha": "abc123",
        "download_url": "https://raw.githubusercontent.com/example",
        "html_url": "https://github.com/acme/demo/blob/main/.github/workflows/production-frontend.yml",
    }
    mock_http = AsyncMock()
    mock_http.request = AsyncMock(
        return_value=_response(
            json_body=payload,
            url=(
                "https://api.github.test/repos/acme/demo/contents/"
                ".github/workflows/production-frontend.yml"
            ),
        )
    )
    client = _client_with_http(settings, mock_http)

    result = await client.get_repository_file_content(
        "acme",
        "demo",
        ".github/workflows/production-frontend.yml",
        ref="main",
    )

    assert result.path == ".github/workflows/production-frontend.yml"
    assert result.name == "production-frontend.yml"
    assert result.sha == "abc123"
    assert result.encoding == "base64"
    assert result.decoded_text == yaml_text
    assert result.type == "file"
    call_kwargs = mock_http.request.await_args
    assert call_kwargs.args[1] == (
        "/repos/acme/demo/contents/.github/workflows/production-frontend.yml"
    )
    assert call_kwargs.kwargs["params"] == {"ref": "main"}
    await client.aclose()


@pytest.mark.asyncio
async def test_get_repository_file_content_rejects_directory_listing(
    settings: Settings,
) -> None:
    mock_http = AsyncMock()
    mock_http.request = AsyncMock(
        return_value=_response(
            json_body=[
                {"type": "file", "name": "ci.yml", "path": ".github/workflows/ci.yml"},
            ],
            url="https://api.github.test/repos/acme/demo/contents/.github/workflows",
        )
    )
    client = _client_with_http(settings, mock_http)

    with pytest.raises(GitHubValidationError, match="directory"):
        await client.get_repository_file_content("acme", "demo", ".github/workflows")
    await client.aclose()


@pytest.mark.asyncio
async def test_get_repository_file_content_contents_permission_error(
    settings: Settings,
) -> None:
    mock_http = AsyncMock()
    mock_http.request = AsyncMock(
        return_value=_response(
            403,
            json_body={"message": "Resource not accessible by integration"},
            url=(
                "https://api.github.test/repos/acme/demo/contents/"
                ".github/workflows/ci.yml"
            ),
        )
    )
    client = _client_with_http(settings, mock_http)

    with pytest.raises(GitHubPermissionError, match="Contents: Read"):
        await client.get_repository_file_content(
            "acme", "demo", ".github/workflows/ci.yml"
        )
    await client.aclose()


@pytest.mark.asyncio
async def test_get_repository_file_content_not_found(settings: Settings) -> None:
    mock_http = AsyncMock()
    mock_http.request = AsyncMock(
        return_value=_response(
            404,
            json_body={"message": "Not Found"},
            url=(
                "https://api.github.test/repos/acme/demo/contents/"
                ".github/workflows/missing.yml"
            ),
        )
    )
    client = _client_with_http(settings, mock_http)

    with pytest.raises(NotFoundError, match="file or directory was not found"):
        await client.get_repository_file_content(
            "acme", "demo", ".github/workflows/missing.yml"
        )
    await client.aclose()


@pytest.mark.asyncio
async def test_get_repository_file_content_requires_path(settings: Settings) -> None:
    client = GitHubClient(settings, token="tok", organisation="acme")
    with pytest.raises(GitHubValidationError, match="file path"):
        await client.get_repository_file_content("acme", "demo", "  ")
    await client.aclose()


@pytest.mark.asyncio
async def test_pat_isolation_for_discovery_clients(settings: Settings) -> None:
    """Discovery methods reuse the same PAT-scoped HTTP client lifecycle."""
    a = GitHubClient(settings, token="token_one", organisation="acme")
    b = GitHubClient(settings, token="token_two", organisation="acme")
    http_a = a._ensure_http()
    http_b = b._ensure_http()
    assert http_a is not http_b
    assert http_a.headers["Authorization"] == "Bearer token_one"
    assert http_b.headers["Authorization"] == "Bearer token_two"
    await a.aclose()
    await b.aclose()
    assert a._http is None
    assert b._http is None

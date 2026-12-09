"""Live repository snapshot provider tests (mocked GitHubClient)."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from cryptography.fernet import Fernet

from app.change_intelligence.providers.data_mode import create_hybrid_providers
from app.change_intelligence.providers.github_live_snapshot import (
    LiveRepositorySnapshotProvider,
)
from app.change_intelligence.schemas.repository_snapshot import (
    InventoryCompleteness,
    RepositoryPathInventoryRequest,
    RepositorySnapshotRequest,
    SnapshotFileAvailability,
    SnapshotResultStatus,
    SnapshotScopeKind,
)
from app.clients.github_client import GitHubClient, RepositoryFileContent
from app.core.config import Settings
from app.core.exceptions import GitHubAuthError, GitHubPermissionError, NotFoundError


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        credentials_encryption_key=Fernet.generate_key().decode(),
        credentials_file_path=str(tmp_path / "github_connection.enc"),
        workflow_registry_file_path=str(tmp_path / "deployment_workflow_registry.enc"),
        github_api_base_url="https://api.github.test",
        ci_hybrid_repository="acme/checkout",
    )


@pytest.fixture
def github_client(settings: Settings) -> GitHubClient:
    return GitHubClient(settings, token="tok", organisation="acme")


def _file_content(
    *,
    path: str,
    text: str | None,
    size: int | None = None,
    sha: str = "blobsha",
) -> RepositoryFileContent:
    return RepositoryFileContent(
        path=path,
        name=path.rsplit("/", 1)[-1],
        sha=sha,
        size=size if size is not None else (len(text.encode()) if text else None),
        encoding="base64" if text is not None else None,
        content_base64="Zg==" if text is not None else None,
        decoded_text=text,
        download_url=None,
        html_url=None,
        type="file",
        raw={},
    )


@pytest.mark.asyncio
async def test_list_paths_uses_recursive_tree(github_client: GitHubClient) -> None:
    provider = LiveRepositorySnapshotProvider(github_client)
    github_client.get_commit = AsyncMock(
        return_value={
            "sha": "a" * 40,
            "commit": {"tree": {"sha": "treesha"}},
        }
    )
    github_client.get_git_tree = AsyncMock(
        return_value={
            "sha": "treesha",
            "truncated": False,
            "tree": [
                {"path": "src/a.py", "type": "blob", "sha": "1"},
                {"path": "src", "type": "tree", "sha": "2"},
                {"path": "README.md", "type": "blob", "sha": "3"},
            ],
        }
    )

    result = await provider.list_paths(
        RepositoryPathInventoryRequest(
            repository_id="github:repository:acme/checkout",
            revision="a" * 40,
        )
    )
    assert result.status == SnapshotResultStatus.OK
    assert result.completeness == InventoryCompleteness.COMPLETE
    assert result.paths == ["README.md", "src/a.py"]
    github_client.get_git_tree.assert_awaited_once()


@pytest.mark.asyncio
async def test_list_paths_truncated_tree_is_partial(github_client: GitHubClient) -> None:
    provider = LiveRepositorySnapshotProvider(github_client)
    github_client.get_commit = AsyncMock(
        return_value={"sha": "b" * 40, "commit": {"tree": {"sha": "t"}}}
    )
    github_client.get_git_tree = AsyncMock(
        return_value={
            "truncated": True,
            "tree": [{"path": "only.py", "type": "blob", "sha": "1"}],
        }
    )
    result = await provider.list_paths(
        RepositoryPathInventoryRequest(
            repository_id="acme/checkout",
            revision="b" * 40,
        )
    )
    assert result.status == SnapshotResultStatus.PARTIAL
    assert result.completeness == InventoryCompleteness.PARTIAL
    assert any("truncated" in item.lower() for item in result.limitations)


@pytest.mark.asyncio
async def test_get_snapshot_available_missing_truncated_binary(
    github_client: GitHubClient,
) -> None:
    provider = LiveRepositorySnapshotProvider(github_client, max_text_bytes=20)
    github_client.get_commit = AsyncMock(
        return_value={"sha": "c" * 40, "commit": {"tree": {"sha": "t"}}}
    )

    async def _content(owner, repo, path, *, ref=None):
        if path == "ok.py":
            return _file_content(path=path, text="print(1)\n")
        if path == "missing.py":
            raise NotFoundError("Repository file or directory was not found")
        if path == "big.py":
            return _file_content(path=path, text="x" * 100)
        if path == "bin.dat":
            return _file_content(path=path, text="a\x00b")
        raise AssertionError(path)

    github_client.get_repository_file_content = AsyncMock(side_effect=_content)

    result = await provider.get_snapshot(
        RepositorySnapshotRequest(
            repository_id="github:repository:acme/checkout",
            revision="c" * 40,
            paths=["ok.py", "missing.py", "big.py", "bin.dat"],
            scope=SnapshotScopeKind.SELECTED_PATHS,
        )
    )
    by_path = {item.path: item for item in result.files}
    assert by_path["ok.py"].availability == SnapshotFileAvailability.AVAILABLE
    assert by_path["missing.py"].availability == SnapshotFileAvailability.MISSING
    assert by_path["big.py"].availability == SnapshotFileAvailability.TRUNCATED
    assert by_path["big.py"].content_truncated is True
    assert by_path["bin.dat"].availability == SnapshotFileAvailability.BINARY
    assert by_path["bin.dat"].content is None
    assert result.status == SnapshotResultStatus.PARTIAL
    assert result.coverage.complete_repository_snapshot is False


@pytest.mark.asyncio
async def test_get_snapshot_permission_denied_is_honest(
    github_client: GitHubClient,
) -> None:
    provider = LiveRepositorySnapshotProvider(github_client)
    github_client.get_commit = AsyncMock(
        side_effect=GitHubPermissionError(
            "GitHub token lacks repository Contents: Read permission"
        )
    )
    result = await provider.get_snapshot(
        RepositorySnapshotRequest(
            repository_id="acme/checkout",
            revision="d" * 40,
            paths=["src/a.py"],
        )
    )
    assert result.status == SnapshotResultStatus.PARTIAL
    assert result.files == []
    assert any("permission" in item.lower() for item in result.coverage.limitations)


@pytest.mark.asyncio
async def test_list_paths_auth_error_is_conservative(
    github_client: GitHubClient,
) -> None:
    provider = LiveRepositorySnapshotProvider(github_client)
    github_client.get_commit = AsyncMock(side_effect=GitHubAuthError())
    result = await provider.list_paths(
        RepositoryPathInventoryRequest(
            repository_id="acme/checkout",
            revision="a" * 40,
        )
    )
    assert result.status == SnapshotResultStatus.PARTIAL
    assert result.paths == []
    assert result.completeness == InventoryCompleteness.UNAVAILABLE
    assert any("authentication" in item.lower() for item in result.limitations)
    assert any("must not be treated" in item.lower() for item in result.limitations)


@pytest.mark.asyncio
async def test_get_snapshot_auth_error_is_conservative(
    github_client: GitHubClient,
) -> None:
    provider = LiveRepositorySnapshotProvider(github_client)
    github_client.get_commit = AsyncMock(side_effect=GitHubAuthError())
    result = await provider.get_snapshot(
        RepositorySnapshotRequest(
            repository_id="acme/checkout",
            revision="d" * 40,
            paths=["src/a.py"],
        )
    )
    assert result.status == SnapshotResultStatus.PARTIAL
    assert result.files == []
    assert any("authentication" in item.lower() for item in result.coverage.limitations)


@pytest.mark.asyncio
async def test_oversized_github_body_omission_is_unsupported_not_empty(
    github_client: GitHubClient,
) -> None:
    provider = LiveRepositorySnapshotProvider(github_client)
    github_client.get_commit = AsyncMock(
        return_value={"sha": "e" * 40, "commit": {"tree": {"sha": "t"}}}
    )
    github_client.get_repository_file_content = AsyncMock(
        return_value=_file_content(path="huge.py", text=None, size=2_000_000)
    )
    result = await provider.get_snapshot(
        RepositorySnapshotRequest(
            repository_id="acme/checkout",
            revision="e" * 40,
            paths=["huge.py"],
        )
    )
    item = result.files[0]
    assert item.availability == SnapshotFileAvailability.UNSUPPORTED
    assert item.content is None
    assert "unavailable" in (item.message or "").lower()


def test_hybrid_wires_live_snapshot_when_client_present(
    github_client: GitHubClient, settings: Settings
) -> None:
    from app.change_intelligence.analysis.test_discovery import (
        SnapshotBackedTestDiscoveryProvider,
    )

    providers = create_hybrid_providers(
        world="unit", github_client=github_client, settings=settings
    )
    assert isinstance(providers.repository_snapshot, LiveRepositorySnapshotProvider)
    assert isinstance(providers.test_discovery, SnapshotBackedTestDiscoveryProvider)
    assert providers.test_discovery._snapshots is providers.repository_snapshot


def test_hybrid_without_client_does_not_fall_back_to_mock_snapshot(
    settings: Settings,
) -> None:
    from app.change_intelligence.providers.hybrid_runtime import HybridConfigurationError

    with pytest.raises(HybridConfigurationError, match="no mock GitHub fallback"):
        create_hybrid_providers(world="unit", settings=settings, github_client=None)

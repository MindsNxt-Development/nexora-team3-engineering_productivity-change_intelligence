"""Live ``RepositorySnapshotProvider`` using GitHub Contents + Git Trees APIs.

Supports Module 7 path inventory and selected-path snapshots. Incomplete trees,
oversized files, binaries, missing paths, and permission failures are reported
honestly — never inventing content or full-tree coverage.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from app.change_intelligence.providers.github_live_mapping import parse_repository_ref
from app.change_intelligence.schemas.repository_snapshot import (
    InventoryCompleteness,
    RepositoryFileSnapshot,
    RepositoryPathInventoryRequest,
    RepositoryPathInventoryResult,
    RepositorySnapshotRequest,
    RepositorySnapshotResult,
    SnapshotCoverage,
    SnapshotFileAvailability,
    SnapshotResultStatus,
    SnapshotScopeKind,
)
from app.clients.github_client import GitHubClient, RepositoryFileContent
from app.core.exceptions import (
    GitHubAPIError,
    GitHubAuthError,
    GitHubPermissionError,
    GitHubRateLimitError,
    GitHubTimeoutError,
    GitHubUnavailableError,
    GitHubValidationError,
    NotFoundError,
)

_AUTH_LIMITATIONS = (
    "GitHub authentication failed — inventory/snapshot evidence unavailable",
    "Missing evidence must not be treated as empty or passing",
)

logger = logging.getLogger(__name__)

# Soft analysis cap — larger text is returned as truncated with a limitation.
_MAX_TEXT_BYTES = 512_000
# GitHub Contents API omits base64 bodies above ~1 MiB.
_GITHUB_CONTENTS_SOFT_LIMIT = 1_000_000
# Bound Contents fan-out wall time without inventing fewer paths than requested.
_DEFAULT_CONTENTS_CONCURRENCY = 8


class LiveRepositorySnapshotProvider:
    """GitHub-backed repository path inventory and selected-path snapshots."""

    def __init__(
        self,
        client: GitHubClient,
        *,
        max_text_bytes: int = _MAX_TEXT_BYTES,
        contents_concurrency: int = _DEFAULT_CONTENTS_CONCURRENCY,
    ) -> None:
        self._client = client
        if int(max_text_bytes) < 1:
            raise ValueError("max_text_bytes must be >= 1")
        self._max_text_bytes = int(max_text_bytes)
        if int(contents_concurrency) < 1:
            raise ValueError("contents_concurrency must be >= 1")
        self._contents_concurrency = int(contents_concurrency)
        self._tree_cache: dict[tuple[str, str, str], dict[str, Any]] = {}
        # Request-scoped Contents cache: (owner, repo, revision, path) → snapshot.
        self._content_cache: dict[
            tuple[str, str, str, str], RepositoryFileSnapshot
        ] = {}

    async def list_paths(
        self, request: RepositoryPathInventoryRequest
    ) -> RepositoryPathInventoryResult:
        try:
            owner, repo = parse_repository_ref(request.repository_id)
        except ValueError as exc:
            return RepositoryPathInventoryResult(
                repository_id=request.repository_id,
                revision=request.revision,
                status=SnapshotResultStatus.REPOSITORY_NOT_FOUND,
                paths=[],
                completeness=InventoryCompleteness.UNAVAILABLE,
                limitations=["repository_id is not a resolvable owner/repo identity"],
                message=str(exc),
            )

        try:
            tree_payload, commit_sha, limitations = await self._load_tree(
                owner, repo, request.revision
            )
        except NotFoundError as exc:
            return RepositoryPathInventoryResult(
                repository_id=request.repository_id,
                revision=request.revision,
                status=SnapshotResultStatus.REVISION_NOT_FOUND,
                paths=[],
                completeness=InventoryCompleteness.UNAVAILABLE,
                limitations=["Revision or repository was not found via GitHub"],
                message=str(exc),
            )
        except GitHubAuthError as exc:
            return RepositoryPathInventoryResult(
                repository_id=request.repository_id,
                revision=request.revision,
                status=SnapshotResultStatus.PARTIAL,
                paths=[],
                completeness=InventoryCompleteness.UNAVAILABLE,
                limitations=list(_AUTH_LIMITATIONS),
                message=str(exc),
            )
        except GitHubPermissionError as exc:
            return RepositoryPathInventoryResult(
                repository_id=request.repository_id,
                revision=request.revision,
                status=SnapshotResultStatus.PARTIAL,
                paths=[],
                completeness=InventoryCompleteness.UNAVAILABLE,
                limitations=[
                    "Contents/Trees permission denied — inventory unavailable",
                    "Missing inventory must not be treated as empty coverage",
                ],
                message=str(exc),
            )
        except (
            GitHubRateLimitError,
            GitHubTimeoutError,
            GitHubUnavailableError,
            GitHubAPIError,
            GitHubValidationError,
        ) as exc:
            return RepositoryPathInventoryResult(
                repository_id=request.repository_id,
                revision=request.revision,
                status=SnapshotResultStatus.PARTIAL,
                paths=[],
                completeness=InventoryCompleteness.UNAVAILABLE,
                limitations=["GitHub tree inventory could not be retrieved"],
                message=str(exc),
            )

        paths = _blob_paths(tree_payload)
        truncated = bool(tree_payload.get("truncated"))
        if truncated:
            limitations.append(
                "GitHub recursive tree response was truncated; inventory is incomplete"
            )
        completeness = (
            InventoryCompleteness.PARTIAL
            if truncated
            else InventoryCompleteness.COMPLETE
        )
        limitations.extend(
            [
                f"Inventory resolved at commit {commit_sha}",
                "Inventory completeness does not imply selected-path snapshot coverage",
            ]
        )
        return RepositoryPathInventoryResult(
            repository_id=request.repository_id,
            revision=request.revision,
            status=(
                SnapshotResultStatus.PARTIAL
                if truncated
                else SnapshotResultStatus.OK
            ),
            paths=paths,
            completeness=completeness,
            limitations=list(dict.fromkeys(limitations)),
            message=None,
        )

    async def get_snapshot(
        self, request: RepositorySnapshotRequest
    ) -> RepositorySnapshotResult:
        if request.scope != SnapshotScopeKind.SELECTED_PATHS:
            return self._empty_snapshot(
                request,
                status=SnapshotResultStatus.PARTIAL,
                message=f"Unsupported snapshot scope: {request.scope}",
                limitations=[
                    "Only selected_paths scope is implemented by the live provider",
                    "Selected-path results never imply a complete repository snapshot",
                ],
            )

        try:
            owner, repo = parse_repository_ref(request.repository_id)
        except ValueError as exc:
            return self._empty_snapshot(
                request,
                status=SnapshotResultStatus.REPOSITORY_NOT_FOUND,
                message=str(exc),
                limitations=["repository_id is not a resolvable owner/repo identity"],
            )

        ordered_paths = _dedupe_paths(request.paths)
        if not ordered_paths:
            coverage = SnapshotCoverage(
                repository_id=request.repository_id,
                revision=request.revision,
                scope=SnapshotScopeKind.SELECTED_PATHS,
                paths_requested=[],
                paths_returned=[],
                complete_repository_snapshot=False,
                limitations=[
                    "Empty selected_paths request returns no files",
                    "Selected-path results never imply a complete repository snapshot",
                ],
            )
            return RepositorySnapshotResult(
                repository_id=request.repository_id,
                revision=request.revision,
                status=SnapshotResultStatus.OK,
                files=[],
                coverage=coverage,
                message=None,
            )

        # Probe revision existence once via commit lookup.
        try:
            commit = await self._client.get_commit(owner, repo, request.revision)
            commit_sha = str(commit.get("sha") or request.revision)
        except NotFoundError as exc:
            return self._empty_snapshot(
                request,
                status=SnapshotResultStatus.REVISION_NOT_FOUND,
                message=str(exc),
                limitations=["Revision or repository was not found via GitHub"],
            )
        except GitHubAuthError as exc:
            return self._empty_snapshot(
                request,
                status=SnapshotResultStatus.PARTIAL,
                message=str(exc),
                limitations=list(_AUTH_LIMITATIONS),
            )
        except GitHubPermissionError as exc:
            return self._empty_snapshot(
                request,
                status=SnapshotResultStatus.PARTIAL,
                message=str(exc),
                limitations=[
                    "Contents permission denied — snapshot unavailable",
                    "Missing file evidence must not be treated as analyzed",
                ],
            )
        except (
            GitHubRateLimitError,
            GitHubTimeoutError,
            GitHubUnavailableError,
            GitHubAPIError,
            GitHubValidationError,
        ) as exc:
            return self._empty_snapshot(
                request,
                status=SnapshotResultStatus.PARTIAL,
                message=str(exc),
                limitations=["GitHub commit lookup failed for snapshot revision"],
            )

        limitations = [
            f"Snapshot resolved at commit {commit_sha}",
            "Selected-path results never imply a complete repository snapshot",
        ]
        started = time.monotonic()
        logger.info(
            "live_snapshot get_snapshot paths=%s concurrency=%s revision=%s",
            len(ordered_paths),
            self._contents_concurrency,
            request.revision[:12],
        )
        sem = asyncio.Semaphore(self._contents_concurrency)

        async def _fetch(path: str) -> tuple[RepositoryFileSnapshot, list[str], bool]:
            cache_key = (owner, repo, request.revision, path)
            cached = self._content_cache.get(cache_key)
            if cached is not None:
                return cached, [], False
            path_limitations: list[str] = []
            path_partial = False
            async with sem:
                try:
                    content = await self._client.get_repository_file_content(
                        owner, repo, path, ref=request.revision
                    )
                    file_snap = self._map_file_content(path, request.revision, content)
                except NotFoundError:
                    file_snap = RepositoryFileSnapshot(
                        path=path,
                        revision=request.revision,
                        availability=SnapshotFileAvailability.MISSING,
                        content=None,
                        message="Path not found at revision",
                    )
                except GitHubAuthError as exc:
                    path_partial = True
                    file_snap = RepositoryFileSnapshot(
                        path=path,
                        revision=request.revision,
                        availability=SnapshotFileAvailability.UNSUPPORTED,
                        content=None,
                        message=str(exc),
                    )
                    path_limitations.append(
                        f"GitHub authentication failed for path '{path}' — "
                        "missing evidence must not be treated as empty"
                    )
                except GitHubPermissionError as exc:
                    path_partial = True
                    file_snap = RepositoryFileSnapshot(
                        path=path,
                        revision=request.revision,
                        availability=SnapshotFileAvailability.UNSUPPORTED,
                        content=None,
                        message=f"Permission denied: {exc}",
                    )
                    path_limitations.append(f"Permission denied for path '{path}'")
                except GitHubValidationError as exc:
                    file_snap = RepositoryFileSnapshot(
                        path=path,
                        revision=request.revision,
                        availability=SnapshotFileAvailability.UNSUPPORTED,
                        content=None,
                        message=str(exc),
                    )
                    path_partial = True
                except (
                    GitHubRateLimitError,
                    GitHubTimeoutError,
                    GitHubUnavailableError,
                    GitHubAPIError,
                ) as exc:
                    path_partial = True
                    file_snap = RepositoryFileSnapshot(
                        path=path,
                        revision=request.revision,
                        availability=SnapshotFileAvailability.UNSUPPORTED,
                        content=None,
                        message=str(exc),
                    )
                    path_limitations.append(f"GitHub error for path '{path}': {exc}")
            self._content_cache[cache_key] = file_snap
            return file_snap, path_limitations, path_partial

        fetched = await asyncio.gather(*[_fetch(path) for path in ordered_paths])
        files: list[RepositoryFileSnapshot] = []
        available: list[str] = []
        missing: list[str] = []
        truncated: list[str] = []
        binary: list[str] = []
        unsupported: list[str] = []
        partial = False
        for file_snap, path_limitations, path_partial in fetched:
            files.append(file_snap)
            limitations.extend(path_limitations)
            partial = partial or path_partial
            if file_snap.availability == SnapshotFileAvailability.AVAILABLE:
                available.append(file_snap.path)
            elif file_snap.availability == SnapshotFileAvailability.MISSING:
                missing.append(file_snap.path)
            elif file_snap.availability == SnapshotFileAvailability.TRUNCATED:
                truncated.append(file_snap.path)
                partial = True
            elif file_snap.availability == SnapshotFileAvailability.BINARY:
                binary.append(file_snap.path)
            else:
                unsupported.append(file_snap.path)
                partial = True
        logger.info(
            "live_snapshot get_snapshot done paths=%s elapsed=%.2fs partial=%s",
            len(ordered_paths),
            time.monotonic() - started,
            partial,
        )

        coverage = SnapshotCoverage(
            repository_id=request.repository_id,
            revision=request.revision,
            scope=SnapshotScopeKind.SELECTED_PATHS,
            paths_requested=list(ordered_paths),
            paths_returned=[item.path for item in files],
            available_paths=available,
            missing_paths=missing,
            truncated_paths=truncated,
            binary_paths=binary,
            unsupported_paths=unsupported,
            complete_repository_snapshot=False,
            limitations=list(dict.fromkeys(limitations)),
        )
        status = (
            SnapshotResultStatus.PARTIAL if partial else SnapshotResultStatus.OK
        )
        return RepositorySnapshotResult(
            repository_id=request.repository_id,
            revision=request.revision,
            status=status,
            files=files,
            coverage=coverage,
            message=None,
        )

    def _map_file_content(
        self,
        path: str,
        revision: str,
        content: RepositoryFileContent,
    ) -> RepositoryFileSnapshot:
        size = content.size
        text = content.decoded_text
        sha = content.sha

        if text is None:
            if size is not None and size >= _GITHUB_CONTENTS_SOFT_LIMIT:
                return RepositoryFileSnapshot(
                    path=path,
                    revision=revision,
                    availability=SnapshotFileAvailability.UNSUPPORTED,
                    content=None,
                    byte_size=size,
                    sha=sha,
                    language_hint=_language_hint(path),
                    message=(
                        "GitHub Contents API omitted body for oversized file; "
                        "content is unavailable and must not be treated as empty"
                    ),
                )
            # Likely binary or undecodable.
            return RepositoryFileSnapshot(
                path=path,
                revision=revision,
                availability=SnapshotFileAvailability.BINARY,
                content=None,
                byte_size=size,
                sha=sha,
                language_hint=_language_hint(path),
                message="File content is binary or could not be decoded as UTF-8 text",
            )

        if "\x00" in text:
            return RepositoryFileSnapshot(
                path=path,
                revision=revision,
                availability=SnapshotFileAvailability.BINARY,
                content=None,
                byte_size=size if size is not None else len(text.encode("utf-8", "replace")),
                sha=sha,
                language_hint=_language_hint(path),
                message="Decoded content contains NUL bytes; treated as binary",
            )

        encoded_len = len(text.encode("utf-8", errors="replace"))
        if encoded_len > self._max_text_bytes:
            # Keep a usable prefix; mark truncated so Module 7 does not assume complete AST.
            cut = text.encode("utf-8", errors="replace")[: self._max_text_bytes]
            partial = cut.decode("utf-8", errors="ignore")
            return RepositoryFileSnapshot(
                path=path,
                revision=revision,
                availability=SnapshotFileAvailability.TRUNCATED,
                content=partial,
                content_truncated=True,
                byte_size=size if size is not None else encoded_len,
                sha=sha,
                language_hint=_language_hint(path),
                message=(
                    f"Text truncated to {self._max_text_bytes} bytes for analysis; "
                    "do not treat as a complete file snapshot"
                ),
            )

        return RepositoryFileSnapshot(
            path=path,
            revision=revision,
            availability=SnapshotFileAvailability.AVAILABLE,
            content=text,
            content_truncated=False,
            byte_size=size if size is not None else encoded_len,
            sha=sha,
            language_hint=_language_hint(path),
        )

    async def _load_tree(
        self, owner: str, repo: str, revision: str
    ) -> tuple[dict[str, Any], str, list[str]]:
        cache_key = (owner, repo, revision)
        cached = self._tree_cache.get(cache_key)
        if cached is not None:
            return cached["tree"], cached["sha"], list(cached["limitations"])

        commit = await self._client.get_commit(owner, repo, revision)
        commit_sha = str(commit.get("sha") or revision)
        tree_meta = commit.get("commit", {}).get("tree") if isinstance(commit.get("commit"), dict) else None
        if not isinstance(tree_meta, dict) or not tree_meta.get("sha"):
            # Some payloads nest tree at top-level for git commit objects.
            tree_meta = commit.get("tree") if isinstance(commit.get("tree"), dict) else None
        tree_sha = str((tree_meta or {}).get("sha") or "").strip()
        if not tree_sha:
            raise GitHubAPIError("GitHub commit payload did not include a tree SHA.")

        tree = await self._client.get_git_tree(
            owner, repo, tree_sha, recursive=True
        )
        limitations: list[str] = []
        self._tree_cache[cache_key] = {
            "tree": tree,
            "sha": commit_sha,
            "limitations": limitations,
        }
        return tree, commit_sha, limitations

    @staticmethod
    def _empty_snapshot(
        request: RepositorySnapshotRequest,
        *,
        status: SnapshotResultStatus,
        message: str | None,
        limitations: list[str],
    ) -> RepositorySnapshotResult:
        coverage = SnapshotCoverage(
            repository_id=request.repository_id,
            revision=request.revision,
            scope=request.scope,
            paths_requested=list(request.paths),
            paths_returned=[],
            complete_repository_snapshot=False,
            limitations=list(dict.fromkeys(limitations)),
        )
        return RepositorySnapshotResult(
            repository_id=request.repository_id,
            revision=request.revision,
            status=status,
            files=[],
            coverage=coverage,
            message=message,
        )


def create_live_repository_snapshot_provider(
    client: GitHubClient,
    *,
    max_text_bytes: int = _MAX_TEXT_BYTES,
) -> LiveRepositorySnapshotProvider:
    return LiveRepositorySnapshotProvider(client, max_text_bytes=max_text_bytes)


def _blob_paths(tree_payload: dict[str, Any]) -> list[str]:
    entries = tree_payload.get("tree")
    if not isinstance(entries, list):
        return []
    paths: list[str] = []
    for item in entries:
        if not isinstance(item, dict):
            continue
        if str(item.get("type") or "") != "blob":
            continue
        path = str(item.get("path") or "").strip()
        if path:
            paths.append(path)
    return sorted(paths)


def _dedupe_paths(paths: list[str]) -> list[str]:
    seen: set[str] = set()
    ordered: list[str] = []
    for path in paths:
        text = str(path or "").strip().lstrip("/")
        if not text or text in seen:
            continue
        seen.add(text)
        ordered.append(text)
    return ordered


def _language_hint(path: str) -> str | None:
    lower = path.lower()
    if lower.endswith(".py"):
        return "python"
    if lower.endswith((".ts", ".tsx")):
        return "typescript"
    if lower.endswith((".js", ".jsx")):
        return "javascript"
    if lower.endswith(".go"):
        return "go"
    if lower.endswith((".java",)):
        return "java"
    return None

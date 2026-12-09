"""Explicit live-PR → mock-task mapping for Hybrid mode (Phase 3).

Mapping is configuration-owned only. Titles, filenames, branch names, and
GitHub actor logins are never used as clues. Unmapped / ambiguous /
conflicting outcomes reuse the same ``ReferenceResolution`` statuses as mock
Team 2 providers so ``RelationshipMappingService`` behaviour is unchanged.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from app.change_intelligence.providers.contracts import (
    ProjectTaskProvider,
    ReferenceResolution,
)
from app.change_intelligence.providers.github_live_mapping import (
    normalize_full_name,
    parse_repository_ref,
    repository_id_for,
)
from app.change_intelligence.schemas.context import (
    ProjectContext,
    ResolutionStatus,
    TaskActivityContext,
    TaskContext,
)


@dataclass(frozen=True)
class HybridPrTaskMappingEntry:
    """One explicit repository + PR → mock task association."""

    repository_full_name: str
    pull_request_number: int
    task_ids: tuple[str, ...]
    status: ResolutionStatus | None = None
    message: str | None = None

    @property
    def repository_id(self) -> str:
        return repository_id_for(self.repository_full_name)

    def key(self) -> tuple[str, int]:
        return (self.repository_id, int(self.pull_request_number))


@dataclass(frozen=True)
class HybridPrTaskMapping:
    """Lookup table of explicit hybrid PR→task associations."""

    entries: tuple[HybridPrTaskMappingEntry, ...] = ()

    def lookup(
        self, repository_id: str, pull_request_number: int
    ) -> HybridPrTaskMappingEntry | None:
        try:
            owner, repo = parse_repository_ref(repository_id)
            canonical = repository_id_for(f"{owner}/{repo}")
        except ValueError:
            canonical = str(repository_id or "").strip()
        number = int(pull_request_number)
        for entry in self.entries:
            if entry.repository_id == canonical and entry.pull_request_number == number:
                return entry
        return None


def parse_hybrid_pr_task_mapping(raw: str | None) -> HybridPrTaskMapping:
    """Parse ``CI_HYBRID_PR_TASK_MAP`` JSON into a mapping table.

    Accepted shapes (JSON):

    - Object map: ``{"owner/repo#42": "team2:task:…", "owner/repo#43": ["a","b"]}``
    - List of objects: ``[{"repository":"owner/repo","pull_request":42,"task_ids":["…"]}]``

    Empty / whitespace → empty mapping (all live PRs unmapped unless listed).
    """
    text = (raw or "").strip()
    if not text:
        return HybridPrTaskMapping()
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(
            "CI_HYBRID_PR_TASK_MAP must be valid JSON "
            '(object map or list of {repository, pull_request, task_ids}).'
        ) from exc
    if isinstance(payload, dict):
        return HybridPrTaskMapping(
            entries=tuple(_entry_from_map_item(key, value) for key, value in payload.items())
        )
    if isinstance(payload, list):
        return HybridPrTaskMapping(
            entries=tuple(_entry_from_object(item) for item in payload)
        )
    raise ValueError("CI_HYBRID_PR_TASK_MAP JSON must be an object or array.")


def _entry_from_map_item(key: Any, value: Any) -> HybridPrTaskMappingEntry:
    text = str(key or "").strip()
    if "#" not in text:
        raise ValueError(
            f"Hybrid map key {key!r} must look like 'owner/repo#123'."
        )
    repo_part, number_part = text.rsplit("#", 1)
    try:
        number = int(number_part)
    except ValueError as exc:
        raise ValueError(f"Hybrid map key {key!r} has a non-integer PR number.") from exc
    task_ids, status, message = _parse_task_value(value)
    return HybridPrTaskMappingEntry(
        repository_full_name=normalize_full_name(repo_part),
        pull_request_number=number,
        task_ids=task_ids,
        status=status,
        message=message,
    )


def _entry_from_object(item: Any) -> HybridPrTaskMappingEntry:
    if not isinstance(item, dict):
        raise ValueError("Hybrid map list items must be objects.")
    repository = item.get("repository") or item.get("repository_full_name")
    number = item.get("pull_request") or item.get("pull_request_number")
    if repository is None or number is None:
        raise ValueError(
            "Hybrid map objects require 'repository' and 'pull_request'."
        )
    task_ids, status, message = _parse_task_value(
        item.get("task_ids", item.get("task_id"))
    )
    raw_status = item.get("status")
    if raw_status is not None and str(raw_status).strip():
        status = ResolutionStatus(str(raw_status).strip().lower())
    if item.get("message"):
        message = str(item["message"])
    return HybridPrTaskMappingEntry(
        repository_full_name=normalize_full_name(str(repository)),
        pull_request_number=int(number),
        task_ids=task_ids,
        status=status,
        message=message,
    )


def _parse_task_value(
    value: Any,
) -> tuple[tuple[str, ...], ResolutionStatus | None, str | None]:
    if value is None:
        return (), None, None
    if isinstance(value, str):
        text = value.strip()
        return ((text,) if text else ()), None, None
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        ids = tuple(str(item).strip() for item in value if str(item).strip())
        return ids, None, None
    if isinstance(value, dict):
        ids_raw = value.get("task_ids", value.get("task_id"))
        ids, _, _ = _parse_task_value(ids_raw)
        status = None
        if value.get("status"):
            status = ResolutionStatus(str(value["status"]).strip().lower())
        message = str(value["message"]) if value.get("message") else None
        return ids, status, message
    raise ValueError(f"Unsupported hybrid task map value: {value!r}")


class HybridMappedProjectTaskProvider:
    """Mock Team 2 provider with an explicit live-PR mapping overlay.

    Non-GitHub methods delegate unchanged. ``resolve_task_for_pull_request``
    consults the hybrid map first. Entries that are present (including empty
    ``task_ids``) are authoritative. Unlisted PRs fall through to the inner
    mock/e2e Team 2 association so hybrid-without-live-client keeps Shopcore
    fixture links. Live repository IDs never match mock fixture keys, so
    unlisted live PRs still resolve as ``MISSING`` without inference.
    """

    def __init__(
        self,
        inner: ProjectTaskProvider,
        mapping: HybridPrTaskMapping | None = None,
    ) -> None:
        self._inner = inner
        self._mapping = mapping or HybridPrTaskMapping()

    @property
    def mapping(self) -> HybridPrTaskMapping:
        return self._mapping

    async def list_projects(
        self, organization_id: str | None = None
    ) -> list[ProjectContext]:
        return await self._inner.list_projects(organization_id)

    async def get_project(self, project_id: str) -> ProjectContext | None:
        return await self._inner.get_project(project_id)

    async def list_tasks(self, project_id: str | None = None) -> list[TaskContext]:
        return await self._inner.list_tasks(project_id)

    async def get_task(self, task_id: str) -> TaskContext | None:
        return await self._inner.get_task(task_id)

    async def list_task_activity(self, task_id: str) -> list[TaskActivityContext]:
        return await self._inner.list_task_activity(task_id)

    async def resolve_task_for_pull_request(
        self, repository_id: str, pull_request_number: int
    ) -> ReferenceResolution[TaskContext]:
        entry = self._mapping.lookup(repository_id, pull_request_number)
        if entry is None:
            return await self._inner.resolve_task_for_pull_request(
                repository_id, pull_request_number
            )
        return await self._resolution_for_entry(entry)

    async def _resolution_for_entry(
        self, entry: HybridPrTaskMappingEntry
    ) -> ReferenceResolution[TaskContext]:
        forced = entry.status
        task_ids = entry.task_ids

        if forced == ResolutionStatus.CONFLICTING:
            return ReferenceResolution(
                status=ResolutionStatus.CONFLICTING,
                candidate_source_ids=task_ids,
                message=entry.message
                or "Hybrid mapping marks this pull request as conflicting.",
            )
        if forced == ResolutionStatus.AMBIGUOUS:
            return ReferenceResolution(
                status=ResolutionStatus.AMBIGUOUS,
                candidate_source_ids=task_ids,
                message=entry.message
                or "Hybrid mapping lists multiple candidate mock tasks.",
            )
        if forced == ResolutionStatus.MISSING or not task_ids:
            return ReferenceResolution(
                status=ResolutionStatus.MISSING,
                candidate_source_ids=task_ids,
                message=entry.message
                or "Hybrid mapping explicitly leaves this pull request unmapped.",
            )
        if forced == ResolutionStatus.UNAVAILABLE:
            return ReferenceResolution(
                status=ResolutionStatus.UNAVAILABLE,
                candidate_source_ids=task_ids,
                message=entry.message or "Hybrid mapping is unavailable.",
            )

        if len(task_ids) > 1:
            return ReferenceResolution(
                status=ResolutionStatus.AMBIGUOUS,
                candidate_source_ids=task_ids,
                message=entry.message
                or "Hybrid mapping lists multiple candidate mock tasks.",
            )

        task_id = task_ids[0]
        task = await self._inner.get_task(task_id)
        if task is None:
            return ReferenceResolution(
                status=ResolutionStatus.MISSING,
                source_id=task_id,
                message=(
                    entry.message
                    or "Hybrid mapping references a mock Team 2 task that was not found."
                ),
            )
        return ReferenceResolution(
            status=ResolutionStatus.RESOLVED,
            source_id=task.task_id,
            value=task,
            message=entry.message
            or "Resolved from an explicit hybrid PR-to-mock-task mapping.",
        )

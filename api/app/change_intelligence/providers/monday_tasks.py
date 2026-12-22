"""Monday.com task provider.

Loads tasks from every configured board into one snapshot. Columns are matched
by title, because column ids differ from board to board. The adapter never
guesses a task from a pull request.
"""

from __future__ import annotations

import re
from typing import Any

import httpx

from app.change_intelligence.providers.contracts import ReferenceResolution
from app.change_intelligence.providers.task_links import (
    parse_pull_request_refs,
    repository_id_from_text,
)
from app.change_intelligence.providers.errors import ProviderError
from app.change_intelligence.schemas.context import (
    ProjectContext,
    ResolutionStatus,
    SourceSystem,
    TaskActivityContext,
    TaskContext,
)

_DEFAULT_API_URL = "https://api.monday.com/v2"
_ITEMS_QUERY = """
query ($ids: [ID!], $cursor: String) {
  boards(ids: $ids) {
    id
    name
    items_page(limit: 100, cursor: $cursor) {
      cursor
      items {
        id
        name
        column_values {
          text
          value
          column { title }
        }
        updates(limit: 20) {
          text_body
        }
      }
    }
  }
}
"""


def _split_lines(text: str) -> list[str]:
    values: list[str] = []
    for raw in (text or "").replace(";", "\n").splitlines():
        line = re.sub(r"^\s*\d+[\.\)]\s*", "", raw).strip()
        if line and line not in values:
            values.append(line)
    return values


def parse_board_ids(board_ids: str, board_id: str = "") -> list[str]:
    """Return unique board ids. ``MONDAY_BOARD_IDS`` wins over the single-board fallback."""
    found: list[str] = []
    for part in (board_ids or "").split(","):
        item = part.strip()
        if item and item not in found:
            found.append(item)
    if found:
        return found
    single = (board_id or "").strip()
    return [single] if single else []


def _split_paths(text: str) -> list[str]:
    values: list[str] = []
    for raw in re.split(r"[\n,]", text or ""):
        path = raw.strip()
        if path and path not in values:
            values.append(path)
    return values


class MondayProjectTaskProvider:
    """Live Monday adapter. Selected with ``CI_TASK_PROVIDER=monday``."""

    def __init__(
        self,
        *,
        api_token: str | None = None,
        board_id: str | None = None,
        board_ids: str | None = None,
        api_url: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        from app.core.config import get_settings

        settings = get_settings()
        self._token = (
            api_token if api_token is not None else settings.monday_api_token or ""
        ).strip()
        single = board_id if board_id is not None else settings.monday_board_id or ""
        many = board_ids if board_ids is not None else settings.monday_board_ids or ""
        if board_id is not None and board_ids is None:
            many = ""
        self._board_ids = parse_board_ids(many, single)
        self._board_id = self._board_ids[0] if self._board_ids else ""
        self._api_url = (
            api_url
            if api_url is not None
            else (settings.monday_api_url or _DEFAULT_API_URL)
        ).strip()
        self._transport = transport
        self._cache: list[TaskContext] | None = None
        self._duplicate_task_ids: frozenset[str] = frozenset()
        self._duplicate_conflicts: tuple[str, ...] = ()
        self._board_names: dict[str, str] = {}
        self._board_name = "Monday board"

    def _unavailable(self) -> ProviderError:
        return ProviderError(
            SourceSystem.TEAM2,
            "Monday task provider is selected but MONDAY_API_TOKEN or MONDAY_BOARD_IDS is not configured.",
        )

    def _configured(self) -> bool:
        return bool(self._token and self._board_ids)

    async def _graphql(self, variables: dict[str, Any]) -> dict[str, Any]:
        if not self._configured():
            raise self._unavailable()
        async with httpx.AsyncClient(timeout=30.0, transport=self._transport) as http:
            response = await http.post(
                self._api_url,
                headers={
                    "Authorization": self._token,
                    "Content-Type": "application/json",
                },
                json={"query": _ITEMS_QUERY, "variables": variables},
            )
        response.raise_for_status()
        payload = response.json()
        if payload.get("errors"):
            raise ProviderError(SourceSystem.TEAM2, "Monday task provider request failed.")
        return payload.get("data") or {}

    def _task_from_item(self, item: dict[str, Any], project_id: str) -> TaskContext | None:
        columns = {
            str((value.get("column") or {}).get("title") or ""): value
            for value in item.get("column_values") or []
        }

        def _text(title: str) -> str:
            cell = columns.get(title) or {}
            return str(cell.get("text") or "")

        task_id = _text("Task ID").strip()
        title = str(item.get("name") or "").strip()
        if not task_id or not title:
            return None
        status = _text("Status").strip() or "unknown"
        assignee = _text("Assignee").strip() or None
        repository = repository_id_from_text(_text("Repository"))
        link_cell = columns.get("PR Link") or {}
        link_blob = " ".join(
            part
            for part in (str(link_cell.get("text") or ""), str(link_cell.get("value") or ""))
            if part
        )
        update_blob = "\n".join(
            str(update.get("text_body") or "")
            for update in item.get("updates") or []
        )
        linked = parse_pull_request_refs(f"{link_blob}\n{update_blob}")
        return TaskContext(
            task_id=task_id,
            project_id=project_id,
            title=title,
            description=_text("Description").strip() or None,
            acceptance_criteria=_split_lines(_text("Acceptance Criteria")),
            allowed_paths=_split_paths(_text("Allowed Paths")),
            repository_ids=[repository] if repository else [],
            linked_pull_requests=linked,
            status=status,
            assignee_employee_id=assignee,
        )

    async def _load_board(self, board_id: str) -> list[TaskContext]:
        project_id = f"monday:board:{board_id}"
        tasks: list[TaskContext] = []
        cursor: str | None = None
        while True:
            data = await self._graphql({"ids": [board_id], "cursor": cursor})
            boards = data.get("boards") or []
            if not boards:
                break
            board = boards[0]
            name = str(board.get("name") or "Monday board")
            self._board_names[board_id] = name
            self._board_name = name
            page = board.get("items_page") or {}
            for item in page.get("items") or []:
                task = self._task_from_item(item, project_id)
                if task is not None:
                    tasks.append(task)
            cursor = page.get("cursor")
            if not cursor:
                break
        return tasks

    async def _load_tasks(self) -> list[TaskContext]:
        if self._cache is not None:
            return self._cache
        tasks: list[TaskContext] = []
        for board_id in self._board_ids:
            tasks.extend(await self._load_board(board_id))
        locations: dict[str, list[str]] = {}
        for task in tasks:
            locations.setdefault(task.task_id, []).append(task.project_id)
        duplicates = {
            task_id: boards for task_id, boards in locations.items() if len(boards) > 1
        }
        self._duplicate_task_ids = frozenset(duplicates)
        self._duplicate_conflicts = tuple(
            f"Task ID {task_id} appears on {', '.join(boards)}; it is a data-quality conflict."
            for task_id, boards in sorted(duplicates.items())
        )
        self._cache = tasks
        return tasks

    async def duplicate_task_ids(self) -> frozenset[str]:
        await self._load_tasks()
        return self._duplicate_task_ids

    async def data_quality_conflicts(self) -> tuple[str, ...]:
        await self._load_tasks()
        return self._duplicate_conflicts

    async def list_projects(
        self, organization_id: str | None = None
    ) -> list[ProjectContext]:
        if not self._configured():
            raise self._unavailable()
        await self._load_tasks()
        return [
            ProjectContext(
                project_id=f"monday:board:{board_id}",
                organization_id=organization_id or "monday",
                name=self._board_names.get(board_id, "Monday board"),
                status="active",
            )
            for board_id in self._board_ids
        ]

    async def get_project(self, project_id: str) -> ProjectContext | None:
        projects = await self.list_projects()
        return next((item for item in projects if item.project_id == project_id), None)

    async def list_tasks(self, project_id: str | None = None) -> list[TaskContext]:
        tasks = await self._load_tasks()
        if project_id:
            return [item for item in tasks if item.project_id == project_id]
        return list(tasks)

    async def get_task(self, task_id: str) -> TaskContext | None:
        wanted = (task_id or "").strip()
        matches = [item for item in await self._load_tasks() if item.task_id == wanted]
        if len(matches) != 1:
            # A repeated Task ID is a conflict. Do not silently keep the first item.
            return None
        return matches[0]

    async def list_task_activity(self, task_id: str) -> list[TaskActivityContext]:
        if not self._configured():
            raise self._unavailable()
        return []

    async def resolve_task_for_pull_request(
        self, repository_id: str, pull_request_number: int
    ) -> ReferenceResolution[TaskContext]:
        if not self._configured():
            raise self._unavailable()
        return ReferenceResolution(
            status=ResolutionStatus.MISSING,
            message="no task linked",
        )

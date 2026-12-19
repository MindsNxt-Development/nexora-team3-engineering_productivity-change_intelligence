"""Monday.com task provider.

Loads tasks from a configured board. Column titles are configuration, not
repository-specific rules. The adapter never guesses a task from a pull request.
"""

from __future__ import annotations

import re
from typing import Any

import httpx

from app.change_intelligence.providers.contracts import ReferenceResolution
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
          column { title }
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
        api_url: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        from app.core.config import get_settings

        settings = get_settings()
        self._token = (
            api_token if api_token is not None else settings.monday_api_token or ""
        ).strip()
        self._board_id = (
            board_id if board_id is not None else settings.monday_board_id or ""
        ).strip()
        self._api_url = (
            api_url
            if api_url is not None
            else (settings.monday_api_url or _DEFAULT_API_URL)
        ).strip()
        self._transport = transport
        self._cache: list[TaskContext] | None = None
        self._board_name = "Monday board"

    def _unavailable(self) -> ProviderError:
        return ProviderError(
            SourceSystem.TEAM2,
            "Monday task provider is selected but MONDAY_API_TOKEN or MONDAY_BOARD_ID is not configured.",
        )

    def _configured(self) -> bool:
        return bool(self._token and self._board_id)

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
            str((value.get("column") or {}).get("title") or ""): str(value.get("text") or "")
            for value in item.get("column_values") or []
        }
        task_id = (columns.get("Task ID") or "").strip()
        title = str(item.get("name") or "").strip()
        if not task_id or not title:
            return None
        status = (columns.get("Status") or "unknown").strip() or "unknown"
        assignee = (columns.get("Assignee") or "").strip() or None
        return TaskContext(
            task_id=task_id,
            project_id=project_id,
            title=title,
            description=(columns.get("Description") or "").strip() or None,
            acceptance_criteria=_split_lines(columns.get("Acceptance Criteria") or ""),
            allowed_paths=_split_paths(columns.get("Allowed Paths") or ""),
            status=status,
            assignee_employee_id=assignee,
        )

    async def _load_tasks(self) -> list[TaskContext]:
        if self._cache is not None:
            return self._cache
        project_id = f"monday:board:{self._board_id}"
        tasks: list[TaskContext] = []
        cursor: str | None = None
        while True:
            data = await self._graphql({"ids": [self._board_id], "cursor": cursor})
            boards = data.get("boards") or []
            if not boards:
                break
            board = boards[0]
            self._board_name = str(board.get("name") or self._board_name)
            page = board.get("items_page") or {}
            for item in page.get("items") or []:
                task = self._task_from_item(item, project_id)
                if task is not None:
                    tasks.append(task)
            cursor = page.get("cursor")
            if not cursor:
                break
        self._cache = tasks
        return tasks

    async def list_projects(
        self, organization_id: str | None = None
    ) -> list[ProjectContext]:
        if not self._configured():
            raise self._unavailable()
        await self._load_tasks()
        return [
            ProjectContext(
                project_id=f"monday:board:{self._board_id}",
                organization_id=organization_id or "monday",
                name=self._board_name,
                status="active",
            )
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
        for item in await self._load_tasks():
            if item.task_id == wanted:
                return item
        return None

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

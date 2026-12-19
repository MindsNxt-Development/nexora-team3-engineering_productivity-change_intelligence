"""Monday task provider adapter.

The provider interface is the same ``ProjectTaskProvider`` used by the mock
Team 2 provider. This adapter fails clearly until Monday credentials and a
board mapping are configured. It never guesses a task from a pull request.
"""

from __future__ import annotations

import os

from app.change_intelligence.providers.contracts import ReferenceResolution
from app.change_intelligence.providers.errors import ProviderError
from app.change_intelligence.schemas.context import (
    ProjectContext,
    ResolutionStatus,
    SourceSystem,
    TaskActivityContext,
    TaskContext,
)


class MondayProjectTaskProvider:
    """Unconfigured Monday adapter. Selected with ``CI_TASK_PROVIDER=monday``."""

    def _unavailable(self) -> ProviderError:
        return ProviderError(
            SourceSystem.TEAM2,
            "Monday task provider is selected but MONDAY_API_TOKEN is not configured.",
        )

    def _configured(self) -> bool:
        return bool((os.environ.get("MONDAY_API_TOKEN") or "").strip())

    async def list_projects(
        self, organization_id: str | None = None
    ) -> list[ProjectContext]:
        if not self._configured():
            raise self._unavailable()
        return []

    async def get_project(self, project_id: str) -> ProjectContext | None:
        if not self._configured():
            raise self._unavailable()
        return None

    async def list_tasks(self, project_id: str | None = None) -> list[TaskContext]:
        if not self._configured():
            raise self._unavailable()
        return []

    async def get_task(self, task_id: str) -> TaskContext | None:
        if not self._configured():
            raise self._unavailable()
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

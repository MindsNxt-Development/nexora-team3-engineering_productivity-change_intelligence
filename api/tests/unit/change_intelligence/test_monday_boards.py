"""Monday adapter loads every configured board and maps columns by title."""

from __future__ import annotations

import json

import httpx
import pytest

from app.change_intelligence.providers.monday_tasks import (
    MondayProjectTaskProvider,
    parse_board_ids,
)
from app.core.config import get_settings


def _item(name: str, task_id: str, titles: dict[str, str]) -> dict:
    return {
        "id": name,
        "name": name,
        "column_values": [
            {"text": value, "value": None, "column": {"title": title}}
            for title, value in {"Task ID": task_id, **titles}.items()
        ],
        "updates": [],
    }


def _transport(boards: dict[str, dict]) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content.decode())
        board_id = str(payload["variables"]["ids"][0])
        board = boards[board_id]
        return httpx.Response(
            200,
            json={
                "data": {
                    "boards": [
                        {
                            "id": board_id,
                            "name": board["name"],
                            "items_page": {"cursor": None, "items": board["items"]},
                        }
                    ]
                }
            },
        )

    return httpx.MockTransport(handler)


def test_board_ids_prefer_the_comma_separated_setting() -> None:
    assert parse_board_ids("5033024870, 5033062203", "1") == [
        "5033024870",
        "5033062203",
    ]
    assert parse_board_ids("", "5033024870") == ["5033024870"]
    assert parse_board_ids("  , ", "9") == ["9"]


def test_settings_read_monday_board_ids(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MONDAY_BOARD_IDS", "5033024870,5033062203")
    monkeypatch.setenv("MONDAY_BOARD_ID", "1")
    get_settings.cache_clear()
    settings = get_settings()
    assert settings.monday_board_ids == "5033024870,5033062203"
    assert settings.monday_board_id == "1"
    get_settings.cache_clear()


@pytest.mark.asyncio
async def test_columns_are_mapped_by_title_when_ids_differ() -> None:
    boards = {
        "11": {
            "name": "Board A",
            "items": [
                _item(
                    "Half day",
                    "team3:task:half-day-leave",
                    {
                        "Description": "Half days",
                        "Acceptance Criteria": "Counts as 0.5 days.",
                        "Status": "To Do",
                        "Assignee": "Ada",
                        "Allowed Paths": "leave/half_day.py",
                        "Repository": "Nishty-00/leave-management-demo",
                        "PR Link": "",
                    },
                )
            ],
        }
    }
    provider = MondayProjectTaskProvider(
        api_token="token",
        board_ids="11",
        transport=_transport(boards),
    )
    tasks = await provider.list_tasks()
    assert len(tasks) == 1
    task = tasks[0]
    assert task.task_id == "team3:task:half-day-leave"
    assert task.description == "Half days"
    assert task.acceptance_criteria == ["Counts as 0.5 days."]
    assert task.status == "To Do"
    assert task.assignee_employee_id == "Ada"
    assert task.allowed_paths == ["leave/half_day.py"]
    assert task.repository_ids == ["github:repository:nishty-00/leave-management-demo"]
    assert task.project_id == "monday:board:11"


@pytest.mark.asyncio
async def test_all_boards_load_into_one_snapshot_and_duplicates_conflict() -> None:
    boards = {
        "11": {
            "name": "Board A",
            "items": [_item("One", "team3:task:shared", {"Status": "To Do"})],
        },
        "22": {
            "name": "Board B",
            "items": [
                _item("Two", "team3:task:shared", {"Status": "Done"}),
                _item("Three", "team3:task:unique", {"Status": "To Do"}),
            ],
        },
    }
    provider = MondayProjectTaskProvider(
        api_token="token",
        board_ids="11,22",
        transport=_transport(boards),
    )
    tasks = await provider.list_tasks()
    assert {task.task_id for task in tasks} == {
        "team3:task:shared",
        "team3:task:unique",
    }
    assert len(tasks) == 3
    projects = await provider.list_projects()
    assert [project.project_id for project in projects] == [
        "monday:board:11",
        "monday:board:22",
    ]
    assert await provider.duplicate_task_ids() == frozenset({"team3:task:shared"})
    conflicts = await provider.data_quality_conflicts()
    assert conflicts and "team3:task:shared" in conflicts[0]
    assert "data-quality conflict" in conflicts[0]
    assert await provider.get_task("team3:task:shared") is None
    unique = await provider.get_task("team3:task:unique")
    assert unique is not None and unique.project_id == "monday:board:22"


@pytest.mark.asyncio
async def test_single_board_id_remains_the_fallback() -> None:
    boards = {
        "33": {
            "name": "Only",
            "items": [_item("Solo", "team3:task:solo", {"Status": "To Do"})],
        }
    }
    provider = MondayProjectTaskProvider(
        api_token="token",
        board_id="33",
        transport=_transport(boards),
    )
    tasks = await provider.list_tasks()
    assert [task.task_id for task in tasks] == ["team3:task:solo"]

"""Offline library-scope regression harness.

Loads captured GitHub trees into CheckoutSourceRecords and replays recorded
LLM judge replies. Production GitHub ingestion is not involved.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.change_intelligence.providers.e2e_checkout_fixture import (
    LIBRARY_REPOSITORY_ID,
    LIBRARY_TASK_ID,
    CheckoutSourceRecords,
    PullRequestRecord,
    SOURCE_TIME,
    build_checkout_source_records,
)
from app.change_intelligence.schemas.context import RepositoryContext
from app.llm.models import LLMCompletion, LLMCompletionRequest
from app.llm.service import LLMService

FIXTURE_ROOT = Path(__file__).resolve().parents[2] / "fixtures" / "library_scope"
BASE_SHA = "375b450bfa840b527c7b8ce6fbfbe1e780cb2572"
PR1_SHA = "dbdf7952f680dec3efe4324069238b3772b57bf9"
PR2_SHA = "ab9657bce58f7b557dda5b0100e265e122b1c478"
PR3_SHA = "pr3-format-book-availability-fixture"
GENERATED_AT = datetime(2026, 12, 19, 7, 0, tzinfo=UTC)
LIBRARY_REPO_NAME = "Nishty-00/library-manament-demo"
AC_IDS = {
    1: f"req:ac:{LIBRARY_TASK_ID}:1",
    2: f"req:ac:{LIBRARY_TASK_ID}:2",
    3: f"req:ac:{LIBRARY_TASK_ID}:3",
    4: f"req:ac:{LIBRARY_TASK_ID}:4",
}


def library_pull_request_id(number: int) -> str:
    return f"github:pull_request:nishty-00/library-manament-demo:{number}"


def _tree(root: Path) -> dict[str, str]:
    files: dict[str, str] = {}
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        if path.name.startswith("."):
            relative = path.relative_to(root).as_posix()
            if relative != ".gitignore":
                continue
        files[path.relative_to(root).as_posix()] = path.read_text(encoding="utf-8")
    return files


def _meta(name: str) -> dict[str, Any]:
    return json.loads((FIXTURE_ROOT / name).read_text(encoding="utf-8"))


def library_source_records() -> CheckoutSourceRecords:
    """Checkout records with the library repository overlaid for PR 1–3."""
    records = build_checkout_source_records().clone()
    records.repository = RepositoryContext(
        repository_id=LIBRARY_REPOSITORY_ID,
        full_name=LIBRARY_REPO_NAME,
        default_branch="main",
        updated_at=SOURCE_TIME,
    )
    records.base_revision = BASE_SHA
    records.base_branch_tip = BASE_SHA
    records.revisions = {
        BASE_SHA: _tree(FIXTURE_ROOT / "base"),
        PR1_SHA: _tree(FIXTURE_ROOT / "pr1"),
        PR2_SHA: _tree(FIXTURE_ROOT / "pr2"),
        PR3_SHA: _tree(FIXTURE_ROOT / "pr3"),
    }
    pr1 = _meta("pr1_meta.json")
    pr2 = _meta("pr2_meta.json")
    pr3 = _meta("pr3_meta.json")
    records.pull_requests = {
        1: PullRequestRecord(
            number=1,
            title=pr1["title"],
            body=pr1["body"] or "",
            head_branch=pr1["head_ref"],
            head_revision=PR1_SHA,
            creator_login=pr1["user"],
            commit_message=pr1["title"],
            commit_author_login=pr1["user"],
            contributor_logins=[],
            created_at=SOURCE_TIME,
            task_reference=LIBRARY_TASK_ID,
        ),
        2: PullRequestRecord(
            number=2,
            title=pr2["title"],
            body=pr2["body"] or "",
            head_branch=pr2["head_ref"],
            head_revision=PR2_SHA,
            creator_login=pr2["user"],
            commit_message=pr2["title"],
            commit_author_login=pr2["user"],
            contributor_logins=[],
            created_at=SOURCE_TIME,
            task_reference=LIBRARY_TASK_ID,
        ),
        3: PullRequestRecord(
            number=3,
            title=pr3["title"],
            body=pr3["body"] or "",
            head_branch=pr3["head_ref"],
            head_revision=PR3_SHA,
            creator_login=pr3["user"],
            commit_message=pr3["title"],
            commit_author_login=pr3["user"],
            contributor_logins=[],
            created_at=SOURCE_TIME,
            task_reference=LIBRARY_TASK_ID,
        ),
    }
    records.pull_request_tasks = {1: LIBRARY_TASK_ID, 2: LIBRARY_TASK_ID, 3: LIBRARY_TASK_ID}
    records.ci_runs = {}
    return records


def recorded_replies(pr_number: int) -> dict[str, str]:
    path = FIXTURE_ROOT / "recorded_replies" / f"pr{pr_number}.json"
    if not path.exists():
        return {}
    payload = json.loads(path.read_text(encoding="utf-8"))
    return {key: value if isinstance(value, str) else json.dumps(value) for key, value in payload.items()}


class RecordedScopeJudge:
    """Replay captured per-requirement judge replies. No network."""

    model = "recorded-scope-judge"
    provider_name = "recorded"

    def __init__(self, replies: dict[str, str]) -> None:
        self.replies = replies
        self.prompts: dict[str, str] = {}

    async def complete(self, request: LLMCompletionRequest) -> LLMCompletion:
        user = request.messages[-1].content if request.messages else ""
        requirement_id = _requirement_id_from_prompt(user)
        if requirement_id:
            self.prompts[requirement_id] = user
            reply = self.replies.get(requirement_id)
            if reply is None:
                reply = json.dumps({"assessments": [], "relations": []})
            return LLMCompletion(content=reply, model=self.model, finish_reason="stop")
        return LLMCompletion(content="{}", model=self.model, finish_reason="stop")

    def connection_report(self, **kwargs: object) -> object:
        raise AssertionError(kwargs)


def recorded_llm(pr_number: int) -> LLMService:
    return LLMService(RecordedScopeJudge(recorded_replies(pr_number)))


def _requirement_id_from_prompt(prompt: str) -> str | None:
    try:
        payload = json.loads(prompt)
    except json.JSONDecodeError:
        return None
    requirement = payload.get("requirement") if isinstance(payload, dict) else None
    if isinstance(requirement, dict):
        value = requirement.get("requirement_id")
        if isinstance(value, str) and value:
            return value
    return None

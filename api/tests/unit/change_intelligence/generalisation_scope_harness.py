"""Generalisation fixtures written before any live judge run.

Each case has its own repository, task, and pull request. The harness does not
consult library fixture maps or domain word lists.
"""

from __future__ import annotations

from pathlib import Path

from app.change_intelligence.providers.e2e_checkout_fixture import (
    LIBRARY_PROJECT_ID,
    SOURCE_TIME,
    SRUSHTI_EMPLOYEE_ID,
    TASK_CREATOR_ID,
    CheckoutSourceRecords,
    PullRequestRecord,
    build_checkout_source_records,
)
from app.change_intelligence.schemas.context import RepositoryContext, TaskContext

FIXTURE_ROOT = Path(__file__).resolve().parents[2] / "fixtures" / "generalisation_scope"

CASES = {
    "g1": {
        "repo": "example/payments-window",
        "task_id": "team2:task:refund-window",
        "title": "Allow refunds only within 30 days of payment",
        "description": "Refunds are allowed only within 30 days of payment.",
        "acceptance_criteria": [
            "Refunds are allowed only within 30 days of payment.",
        ],
        "pr_title": "Reject refunds older than 30 days",
        "expected": "in_scope",
        "base": "payments/base",
        "head": "g1/head",
    },
    "g2": {
        "repo": "example/payments-window",
        "task_id": "team2:task:refund-window",
        "title": "Allow refunds only within 30 days of payment",
        "description": "Refunds are allowed only within 30 days of payment.",
        "acceptance_criteria": [
            "Refunds are allowed only within 30 days of payment.",
        ],
        "pr_title": "Restyle invoice PDF header",
        "expected": "out_of_scope",
        "base": "payments/base",
        "head": "g2/head",
    },
    "g3": {
        "repo": "example/payments-window",
        "task_id": "team2:task:refund-window",
        "title": "Allow refunds only within 30 days of payment",
        "description": "Refunds are allowed only within 30 days of payment.",
        "acceptance_criteria": [
            "Refunds are allowed only within 30 days of payment.",
        ],
        "pr_title": "Enforce the refund window and rename a logging helper",
        "expected": "partially_in_scope",
        "base": "payments/base",
        "head": "g3/head",
    },
    "g4": {
        "repo": "example/session-timeout",
        "task_id": "team2:task:session-timeout",
        "title": "Expire a session after 15 minutes of inactivity",
        "description": "Expire a session after 15 minutes of inactivity.",
        "acceptance_criteria": [
            "A session expires after 15 minutes of inactivity.",
        ],
        "pr_title": "Expire inactive sessions after 15 minutes",
        "expected": "in_scope",
        "base": "session/base",
        "head": "g4/head",
    },
}


def _tree(root: Path) -> dict[str, str]:
    files: dict[str, str] = {}
    for path in sorted(root.rglob("*")):
        if path.is_file():
            files[path.relative_to(root).as_posix()] = path.read_text(encoding="utf-8")
    return files


def generalisation_records(case_id: str) -> tuple[CheckoutSourceRecords, dict]:
    case = CASES[case_id]
    records = build_checkout_source_records().clone()
    repo_id = f"github:repository:{case['repo']}"
    records.repository = RepositoryContext(
        repository_id=repo_id,
        full_name=case["repo"],
        default_branch="main",
        updated_at=SOURCE_TIME,
    )
    records.tasks[case["task_id"]] = TaskContext(
        task_id=case["task_id"],
        project_id=LIBRARY_PROJECT_ID,
        repository_ids=[repo_id],
        title=case["title"],
        description=case["description"],
        acceptance_criteria=list(case["acceptance_criteria"]),
        status="in_progress",
        assignee_employee_id=SRUSHTI_EMPLOYEE_ID,
        created_by_employee_id=TASK_CREATOR_ID,
        updated_at=SOURCE_TIME,
    )
    base_sha = f"{case_id}-base"
    head_sha = f"{case_id}-head"
    records.base_revision = base_sha
    records.base_branch_tip = base_sha
    records.revisions = {
        base_sha: _tree(FIXTURE_ROOT / case["base"]),
        head_sha: _tree(FIXTURE_ROOT / case["head"]),
    }
    records.pull_requests = {
        1: PullRequestRecord(
            number=1,
            title=case["pr_title"],
            body=f"Implements {case['task_id']}",
            head_branch=f"feature/{case_id}",
            head_revision=head_sha,
            creator_login="fixture",
            commit_message=case["pr_title"],
            commit_author_login="fixture",
            contributor_logins=[],
            created_at=SOURCE_TIME,
            task_reference=case["task_id"],
        )
    }
    records.pull_request_tasks = {1: case["task_id"]}
    records.ci_runs = {}
    return records, case

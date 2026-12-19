"""Explicit pull-request to task linking.

A task id is taken only from an explicit identifier in the pull-request title,
body, or head branch. The configured PR-to-task map is a fallback. Nothing is
guessed from repository names, file paths, or domain words.
"""

from __future__ import annotations

import os
import re

from app.change_intelligence.schemas.context import (
    TaskReferenceContext,
    TaskReferenceLocation,
)

# Default accepts source-qualified ids such as ``team2:task:example-id``.
_DEFAULT_TASK_ID_PATTERN = r"\b(?:[a-z][a-z0-9_-]*:task:[A-Za-z0-9._:-]+)\b"


def task_id_pattern() -> re.Pattern[str]:
    raw = (os.environ.get("CI_TASK_ID_PATTERN") or _DEFAULT_TASK_ID_PATTERN).strip()
    return re.compile(raw)


def extract_explicit_task_ids(*texts: str | None) -> list[str]:
    """Return distinct explicit task ids found in the supplied texts."""
    pattern = task_id_pattern()
    found: list[str] = []
    for text in texts:
        if not text:
            continue
        for match in pattern.findall(text):
            task_id = match if isinstance(match, str) else match[0]
            if task_id and task_id not in found:
                found.append(task_id)
    return found


def task_references_from_pull_request(
    *,
    title: str | None,
    body: str | None,
    head_branch: str | None,
) -> list[TaskReferenceContext]:
    """Build PR metadata references from explicit task ids only."""
    references: list[TaskReferenceContext] = []
    for task_id in extract_explicit_task_ids(title, body):
        references.append(
            TaskReferenceContext(
                task_id=task_id,
                location=TaskReferenceLocation.PULL_REQUEST_METADATA,
            )
        )
    branch_ids = extract_explicit_task_ids(head_branch)
    known = {item.task_id for item in references}
    for task_id in branch_ids:
        if task_id in known:
            continue
        references.append(
            TaskReferenceContext(
                task_id=task_id,
                location=TaskReferenceLocation.BRANCH_METADATA,
            )
        )
    return references

"""Parse pull-request references from task text.

Accepted forms: ``owner/repo#12``, a GitHub pull-request URL, and ``PR #12``
when the same text also names ``owner/repo``. Nothing is guessed from titles.
"""

from __future__ import annotations

import re

_URL = re.compile(
    r"https?://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)/pull/(\d+)",
    re.IGNORECASE,
)
_HASH = re.compile(r"\b([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)#(\d+)\b")
_PR_NUMBER = re.compile(r"\bPR\s*#(\d+)\b", re.IGNORECASE)
_REPO = re.compile(r"\b([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)\b")
_TASK_LINE = re.compile(r"(?im)^\s*Task:\s*(\S+)\s*$")


def repository_id_from_text(text: str) -> str | None:
    """Canonical repository id when ``text`` is exactly ``owner/repo``."""
    raw = (text or "").strip().strip("/")
    if raw.count("/") != 1 or " " in raw:
        return None
    owner, repo = raw.split("/", 1)
    if not owner or not repo:
        return None
    return f"github:repository:{owner.lower()}/{repo.lower()}"


def parse_pull_request_refs(text: str) -> list[str]:
    """Distinct ``owner/repo#number`` references found in ``text``."""
    found: list[str] = []

    def _add(owner: str, repo: str, number: str) -> None:
        ref = f"{owner.lower()}/{repo.lower()}#{int(number)}"
        if ref not in found:
            found.append(ref)

    blob = text or ""
    for match in _URL.finditer(blob):
        _add(match.group(1), match.group(2), match.group(3))
    for match in _HASH.finditer(blob):
        owner, repo = match.group(1).split("/", 1)
        _add(owner, repo, match.group(2))
    repos = []
    stripped = _URL.sub(" ", blob)
    for match in _REPO.finditer(stripped):
        name = match.group(1).lower()
        if name not in repos and name.count("/") == 1:
            repos.append(name)
    if len(repos) == 1:
        owner, repo = repos[0].split("/", 1)
        for match in _PR_NUMBER.finditer(blob):
            _add(owner, repo, match.group(1))
    return found


def task_ids_from_pull_request_text(text: str) -> list[str]:
    """Task ids declared on ``Task: <id>`` lines."""
    found: list[str] = []
    for match in _TASK_LINE.finditer(text or ""):
        task_id = match.group(1).strip()
        if task_id and task_id not in found:
            found.append(task_id)
    return found

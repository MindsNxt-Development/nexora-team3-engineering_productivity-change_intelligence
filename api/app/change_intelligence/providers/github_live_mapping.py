"""Map live GitHub REST payloads into Change Intelligence canonical contexts.

IDs are deterministic and reversible for ``owner/repo`` identities. Task
references are taken only from an explicit task id in the title, body, or
head branch. Domain words and repository names are never treated as a link.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from app.change_intelligence.providers.task_link import (
    task_references_from_pull_request,
)
from app.change_intelligence.schemas.context import (
    BranchContext,
    ChangedFileContext,
    CommitContext,
    GitHubActorContext,
    PullRequestContext,
    PullRequestReviewContext,
    RepositoryContext,
    SourceSystem,
)

_REPOSITORY_PREFIX = "github:repository:"
_PULL_REQUEST_PREFIX = "github:pull_request:"
_USER_PREFIX = "github:user:"
_REVIEW_PREFIX = "github:review:"


def normalize_full_name(full_name: str) -> str:
    """Return lowercase ``owner/repo`` or raise ``ValueError``."""
    text = str(full_name or "").strip().strip("/")
    if text.count("/") != 1:
        raise ValueError(f"Expected owner/repo full name, got {full_name!r}.")
    owner, repo = text.split("/", 1)
    owner = owner.strip().lower()
    repo = repo.strip().lower()
    if not owner or not repo:
        raise ValueError(f"Expected owner/repo full name, got {full_name!r}.")
    return f"{owner}/{repo}"


def repository_id_for(full_name: str) -> str:
    """Canonical repository id: ``github:repository:owner/repo``."""
    return f"{_REPOSITORY_PREFIX}{normalize_full_name(full_name)}"


def pull_request_id_for(full_name: str, number: int) -> str:
    """Canonical PR id: ``github:pull_request:owner/repo:number``."""
    return f"{_PULL_REQUEST_PREFIX}{normalize_full_name(full_name)}:{int(number)}"


def review_id_for(full_name: str, review_id: int | str) -> str:
    return f"{_REVIEW_PREFIX}{normalize_full_name(full_name)}:{review_id}"


def parse_repository_ref(repository_id: str) -> tuple[str, str]:
    """Resolve ``github:repository:owner/repo`` or bare ``owner/repo`` to owner, repo."""
    text = str(repository_id or "").strip()
    if text.startswith(_REPOSITORY_PREFIX):
        text = text[len(_REPOSITORY_PREFIX) :]
    owner, repo = normalize_full_name(text).split("/", 1)
    return owner, repo


def parse_datetime(value: Any) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value
    text = str(value).strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None


def map_actor(payload: Any) -> GitHubActorContext | None:
    if not isinstance(payload, dict):
        return None
    login = str(payload.get("login") or "").strip() or None
    name = str(payload.get("name") or "").strip() or None
    if login is None and name is None:
        source_id = payload.get("id")
        if source_id is None:
            return None
        return GitHubActorContext(source_id=f"{_USER_PREFIX}{source_id}")
    return GitHubActorContext(
        login=login,
        name=name,
        source_id=f"{_USER_PREFIX}{login}" if login else None,
    )


def map_commit_author(payload: dict[str, Any]) -> GitHubActorContext | None:
    author = map_actor(payload.get("author"))
    if author is not None:
        return author
    commit = payload.get("commit") if isinstance(payload.get("commit"), dict) else {}
    nested = commit.get("author") if isinstance(commit.get("author"), dict) else {}
    name = str(nested.get("name") or "").strip() or None
    email = str(nested.get("email") or "").strip() or None
    if name is None and email is None:
        return None
    return GitHubActorContext(login=None, name=name or email, source_id=None)


def map_repository(payload: dict[str, Any]) -> RepositoryContext:
    full_name = str(payload.get("full_name") or "").strip()
    if not full_name and payload.get("name") and isinstance(payload.get("owner"), dict):
        owner = str(payload["owner"].get("login") or "").strip()
        name = str(payload.get("name") or "").strip()
        if owner and name:
            full_name = f"{owner}/{name}"
    if not full_name:
        raise ValueError("GitHub repository payload missing full_name.")
    default_branch = str(payload.get("default_branch") or "").strip() or "main"
    return RepositoryContext(
        repository_id=repository_id_for(full_name),
        full_name=normalize_full_name(full_name),
        default_branch=default_branch,
        updated_at=parse_datetime(payload.get("updated_at")),
        source=SourceSystem.GITHUB,
    )


def map_branch(
    *,
    repository_id: str,
    name: str,
    commit_sha: str,
) -> BranchContext:
    branch = str(name or "").strip()
    sha = str(commit_sha or "").strip()
    if not branch or not sha:
        raise ValueError("Branch name and commit SHA are required.")
    return BranchContext(
        repository_id=repository_id,
        name=branch,
        commit_sha=sha,
        task_references=[],
        source=SourceSystem.GITHUB,
    )


def map_pull_request(
    payload: dict[str, Any],
    *,
    repository_id: str | None = None,
    full_name: str | None = None,
) -> PullRequestContext:
    number = int(payload.get("number") or 0)
    if number < 1:
        raise ValueError("GitHub pull request payload missing number.")
    base = payload.get("base") if isinstance(payload.get("base"), dict) else {}
    head = payload.get("head") if isinstance(payload.get("head"), dict) else {}
    repo_full_name = full_name
    if not repo_full_name:
        base_repo = base.get("repo") if isinstance(base.get("repo"), dict) else {}
        repo_full_name = str(base_repo.get("full_name") or "").strip()
    if not repo_full_name and repository_id:
        owner, repo = parse_repository_ref(repository_id)
        repo_full_name = f"{owner}/{repo}"
    if not repo_full_name:
        raise ValueError("Unable to resolve repository full_name for pull request.")
    resolved_repo_id = repository_id or repository_id_for(repo_full_name)
    title = str(payload.get("title") or "").strip() or f"Pull request #{number}"
    body = payload.get("body")
    state = str(payload.get("state") or "").strip() or "open"
    base_branch = str(base.get("ref") or "").strip() or "main"
    head_branch = str(head.get("ref") or "").strip() or "unknown"
    creator = map_actor(payload.get("user"))
    return PullRequestContext(
        pull_request_id=pull_request_id_for(repo_full_name, number),
        repository_id=resolved_repo_id,
        number=number,
        title=title,
        body=(str(body) if body is not None and str(body).strip() != "" else None),
        state=state,
        created_at=parse_datetime(payload.get("created_at")),
        updated_at=parse_datetime(payload.get("updated_at")),
        merged_at=parse_datetime(payload.get("merged_at")),
        creator=creator,
        contributors=[creator] if creator is not None else [],
        task_references=task_references_from_pull_request(
            title=title,
            body=None if body is None else str(body),
            head_branch=head_branch,
        ),
        base_branch=base_branch,
        head_branch=head_branch,
        source=SourceSystem.GITHUB,
    )


def map_commit(payload: dict[str, Any], *, repository_id: str) -> CommitContext:
    sha = str(payload.get("sha") or "").strip()
    if not sha:
        raise ValueError("GitHub commit payload missing sha.")
    commit = payload.get("commit") if isinstance(payload.get("commit"), dict) else {}
    message = str(commit.get("message") or payload.get("message") or "")
    authored_at = None
    author_block = commit.get("author") if isinstance(commit.get("author"), dict) else {}
    authored_at = parse_datetime(author_block.get("date"))
    return CommitContext(
        commit_sha=sha,
        repository_id=repository_id,
        message=message,
        authored_at=authored_at,
        author=map_commit_author(payload),
        source=SourceSystem.GITHUB,
    )


def map_changed_file(payload: dict[str, Any]) -> ChangedFileContext:
    path = str(payload.get("filename") or "").strip()
    if not path:
        raise ValueError("GitHub changed-file payload missing filename.")
    status = str(payload.get("status") or "").strip() or "unknown"
    patch = payload.get("patch")
    return ChangedFileContext(
        path=path,
        status=status,
        additions=max(0, int(payload.get("additions") or 0)),
        deletions=max(0, int(payload.get("deletions") or 0)),
        diff=(str(patch) if patch is not None and str(patch) != "" else None),
        source=SourceSystem.GITHUB,
    )


def map_review(
    payload: dict[str, Any],
    *,
    repository_id: str,
    full_name: str,
    pull_request_number: int,
) -> PullRequestReviewContext:
    review_id = payload.get("id")
    if review_id is None:
        raise ValueError("GitHub review payload missing id.")
    state = str(payload.get("state") or "").strip() or "PENDING"
    body = payload.get("body")
    commit_id = payload.get("commit_id")
    return PullRequestReviewContext(
        review_id=review_id_for(full_name, review_id),
        repository_id=repository_id,
        pull_request_number=int(pull_request_number),
        reviewer=map_actor(payload.get("user")),
        state=state,
        commit_sha=(str(commit_id) if commit_id else None),
        submitted_at=parse_datetime(payload.get("submitted_at")),
        body=(str(body) if body is not None and str(body).strip() != "" else None),
        source=SourceSystem.GITHUB,
    )


def merge_contributors(
    *actors: GitHubActorContext | None,
) -> list[GitHubActorContext]:
    """Deduplicate actors by login, then source_id, preserving order."""
    seen: set[str] = set()
    result: list[GitHubActorContext] = []
    for actor in actors:
        if actor is None:
            continue
        key = (actor.login or "").lower() or (actor.source_id or "") or id(actor)
        key_str = str(key)
        if key_str in seen:
            continue
        seen.add(key_str)
        result.append(actor)
    return result

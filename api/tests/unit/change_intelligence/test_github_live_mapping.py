"""Unit tests for live GitHub → canonical context mapping."""

from __future__ import annotations

import pytest

from app.change_intelligence.providers.github_live_mapping import (
    map_changed_file,
    map_commit,
    map_pull_request,
    map_repository,
    map_review,
    merge_contributors,
    normalize_full_name,
    parse_repository_ref,
    pull_request_id_for,
    repository_id_for,
)
from app.change_intelligence.schemas.context import GitHubActorContext, SourceSystem


def test_repository_ids_are_reversible() -> None:
    assert repository_id_for("Acme/Test-Repo") == "github:repository:acme/test-repo"
    assert parse_repository_ref("github:repository:acme/test-repo") == ("acme", "test-repo")
    assert parse_repository_ref("acme/test-repo") == ("acme", "test-repo")
    assert pull_request_id_for("acme/test-repo", 12) == (
        "github:pull_request:acme/test-repo:12"
    )


def test_normalize_full_name_rejects_invalid() -> None:
    with pytest.raises(ValueError):
        normalize_full_name("noslash")
    with pytest.raises(ValueError):
        normalize_full_name("a/b/c")


def test_map_repository_and_pull_request_preserve_github_source() -> None:
    repo = map_repository(
        {
            "full_name": "acme/checkout",
            "default_branch": "main",
            "updated_at": "2026-01-02T03:04:05Z",
        }
    )
    assert repo.repository_id == "github:repository:acme/checkout"
    assert repo.source == SourceSystem.GITHUB

    pr = map_pull_request(
        {
            "number": 7,
            "title": "Reserve inventory",
            "body": "Implements reservation",
            "state": "open",
            "user": {"login": "mina"},
            "base": {"ref": "main", "sha": "a" * 40, "repo": {"full_name": "acme/checkout"}},
            "head": {"ref": "feature/reserve", "sha": "b" * 40},
            "created_at": "2026-01-02T03:04:05Z",
        },
        repository_id=repo.repository_id,
        full_name=repo.full_name,
    )
    assert pr.pull_request_id == "github:pull_request:acme/checkout:7"
    assert pr.task_references == []
    assert pr.creator is not None
    assert pr.creator.login == "mina"
    assert pr.creator.source_id == "github:user:mina"
    assert pr.base_branch == "main"
    assert pr.head_branch == "feature/reserve"


def test_map_commit_file_and_review() -> None:
    repo_id = "github:repository:acme/checkout"
    commit = map_commit(
        {
            "sha": "c" * 40,
            "commit": {
                "message": "Add reserve()",
                "author": {"name": "Sam", "date": "2026-01-02T04:00:00Z"},
            },
            "author": {"login": "sam-ortiz"},
        },
        repository_id=repo_id,
    )
    assert commit.commit_sha == "c" * 40
    assert commit.author is not None
    assert commit.author.login == "sam-ortiz"

    changed = map_changed_file(
        {
            "filename": "src/reserve.py",
            "status": "modified",
            "additions": 3,
            "deletions": 1,
            "patch": "@@ -1 +1 @@\n+reserve()",
        }
    )
    assert changed.path == "src/reserve.py"
    assert changed.diff is not None
    assert changed.source == SourceSystem.GITHUB

    review = map_review(
        {
            "id": 99,
            "state": "APPROVED",
            "user": {"login": "dana-li"},
            "commit_id": "c" * 40,
            "submitted_at": "2026-01-02T05:00:00Z",
            "body": "LGTM",
        },
        repository_id=repo_id,
        full_name="acme/checkout",
        pull_request_number=7,
    )
    assert review.review_id == "github:review:acme/checkout:99"
    assert review.reviewer is not None
    assert review.reviewer.login == "dana-li"


def test_merge_contributors_dedupes_by_login() -> None:
    merged = merge_contributors(
        GitHubActorContext(login="mina", source_id="github:user:mina"),
        GitHubActorContext(login="Mina", source_id="github:user:Mina"),
        GitHubActorContext(login="sam", source_id="github:user:sam"),
        None,
    )
    assert [actor.login for actor in merged] == ["mina", "sam"]

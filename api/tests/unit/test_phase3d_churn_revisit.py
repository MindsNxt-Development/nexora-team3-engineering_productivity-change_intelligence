"""Module 3 Phase 3d — Code Churn and File Revisit Rate tests."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from app.clients.github_client import GitHubClient
from app.core.config import Settings
from app.dependencies import github_client, settings_dependency
from app.main import app
from app.services.churn_revisit_service import ChurnRevisitService, normalize_repo_path
from app.services.credential_store import CredentialStore, StoredGitHubConnection
from app.services.github_integration_service import GitHubIntegrationService

PAT = "github_pat_module3_phase3d_churn_secret"
ORG = "acme"
REPO = "widgets"


def _pr_list_item(
    number: int,
    *,
    merged: str | None,
    state: str = "closed",
    draft: bool = False,
    title: str | None = None,
    user: str = "octocat",
) -> dict[str, Any]:
    return {
        "number": number,
        "title": title or f"PR {number}",
        "body": "",
        "state": state,
        "draft": draft,
        "user": {"login": user, "avatar_url": "https://avatars.githubusercontent.com/u/1"},
        "created_at": "2024-05-01T10:00:00Z",
        "updated_at": merged or "2024-06-01T10:00:00Z",
        "closed_at": merged,
        "merged_at": merged,
        "html_url": f"https://github.com/{ORG}/{REPO}/pull/{number}",
        "base": {"ref": "main", "sha": "b" * 40},
        "head": {"ref": f"feature/{number}", "sha": "a" * 40},
    }


def _pr_detail(
    number: int,
    *,
    merged: str,
    additions: int | None = 10,
    deletions: int | None = 2,
    files: int | None = 1,
    draft: bool = False,
) -> dict[str, Any]:
    payload = _pr_list_item(number, merged=merged, draft=draft)
    payload.update(
        {
            "merged": True,
            "additions": additions,
            "deletions": deletions,
            "changed_files": files,
            "commits": 1,
            "comments": 0,
            "review_comments": 0,
        }
    )
    return payload


def _file(
    filename: str,
    *,
    status: str = "modified",
    additions: int = 1,
    deletions: int = 1,
    previous: str | None = None,
    patch: str | None = "@@",
) -> dict[str, Any]:
    return {
        "filename": filename,
        "status": status,
        "additions": additions,
        "deletions": deletions,
        "changes": additions + deletions,
        "previous_filename": previous,
        "patch": patch,
    }


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    key = Fernet.generate_key().decode()
    path = tmp_path / "github_connection.enc"
    cfg = Settings(
        credentials_encryption_key=key,
        credentials_file_path=str(path),
        workflow_registry_file_path=str(tmp_path / "deployment_workflow_registry.enc"),
        github_api_timeout_seconds=5.0,
        github_api_transient_retries=0,
        metrics_revisit_window_days=30,
        metrics_churn_max_closed_pages=3,
        metrics_churn_closed_per_page=30,
        metrics_churn_max_prs=50,
        metrics_churn_max_detail_fetches=50,
        metrics_revisit_max_file_prs=50,
        metrics_revisit_max_file_pages_per_pr=2,
        deployments_max_pages_per_workflow=1,
    )
    CredentialStore(cfg).save(
        StoredGitHubConnection(
            organisation=ORG,
            personal_access_token=PAT,
            account_login="octocat",
            organisation_name="Acme",
            membership_verified=True,
        )
    )
    return cfg


@pytest.fixture
def client(settings: Settings) -> TestClient:
    app.dependency_overrides[settings_dependency] = lambda: settings
    app.dependency_overrides[github_client] = (
        lambda: GitHubIntegrationService(settings).build_client()
    )
    yield TestClient(app)
    app.dependency_overrides.clear()


def _range():
    return (
        datetime(2024, 6, 1, tzinfo=timezone.utc),
        datetime(2024, 6, 30, tzinfo=timezone.utc),
    )


async def _compute(mock: AsyncMock, settings: Settings):
    service = ChurnRevisitService(mock, settings)
    start, end = _range()
    return await service.compute(ORG, REPO, range_from=start, range_to=end)


def test_normalize_repo_path() -> None:
    assert normalize_repo_path(r"src\\auth.py") == "src/auth.py"
    assert normalize_repo_path("/src/auth.py") == "src/auth.py"


@pytest.mark.asyncio
async def test_single_merged_pr_churn(settings: Settings) -> None:
    mock = AsyncMock(spec=GitHubClient)
    mock.list_pull_requests = AsyncMock(
        return_value=([_pr_list_item(1, merged="2024-06-10T12:00:00Z")], False)
    )
    mock.get_pull_request = AsyncMock(
        return_value=_pr_detail(1, merged="2024-06-10T12:00:00Z", additions=10, deletions=3)
    )
    mock.list_pull_request_files = AsyncMock(
        return_value=([_file("a.py", additions=10, deletions=3)], False)
    )
    result = await _compute(mock, settings)
    assert result.code_churn.available is True
    assert result.code_churn.total_churn == 13
    assert result.code_churn.total_additions == 10
    assert result.code_churn.total_deletions == 3
    assert result.code_churn.eligible_pr_count == 1
    assert result.code_churn.measured_pr_count == 1
    assert result.code_churn.average_churn_per_pr == 13
    assert result.code_churn.median_churn_per_pr == 13


@pytest.mark.asyncio
async def test_multiple_merged_prs_churn(settings: Settings) -> None:
    mock = AsyncMock(spec=GitHubClient)
    mock.list_pull_requests = AsyncMock(
        return_value=(
            [
                _pr_list_item(1, merged="2024-06-05T12:00:00Z"),
                _pr_list_item(2, merged="2024-06-12T12:00:00Z"),
            ],
            False,
        )
    )

    async def detail(owner, repo, number):
        if number == 1:
            return _pr_detail(1, merged="2024-06-05T12:00:00Z", additions=4, deletions=1)
        return _pr_detail(2, merged="2024-06-12T12:00:00Z", additions=6, deletions=2)

    mock.get_pull_request = AsyncMock(side_effect=detail)
    mock.list_pull_request_files = AsyncMock(return_value=([], False))
    result = await _compute(mock, settings)
    assert result.code_churn.total_churn == 13
    assert result.code_churn.average_churn_per_pr == pytest.approx(6.5)
    assert result.code_churn.median_churn_per_pr == pytest.approx(6.5)


@pytest.mark.asyncio
async def test_open_closed_unmerged_draft_excluded(settings: Settings) -> None:
    mock = AsyncMock(spec=GitHubClient)
    mock.list_pull_requests = AsyncMock(
        return_value=(
            [
                _pr_list_item(1, merged=None, state="open"),
                _pr_list_item(2, merged=None, state="closed"),
                _pr_list_item(3, merged="2024-06-10T12:00:00Z", draft=True),
                _pr_list_item(4, merged="2024-06-10T12:00:00Z"),
            ],
            False,
        )
    )
    mock.get_pull_request = AsyncMock(
        return_value=_pr_detail(4, merged="2024-06-10T12:00:00Z", additions=1, deletions=1)
    )
    mock.list_pull_request_files = AsyncMock(return_value=([], False))
    result = await _compute(mock, settings)
    assert result.code_churn.eligible_pr_count == 1
    assert result.code_churn.pull_requests[0].number == 4


@pytest.mark.asyncio
async def test_outside_period_and_utc_boundaries(settings: Settings) -> None:
    mock = AsyncMock(spec=GitHubClient)
    mock.list_pull_requests = AsyncMock(
        return_value=(
            [
                _pr_list_item(1, merged="2024-05-31T23:00:00Z"),
                _pr_list_item(2, merged="2024-06-01T00:00:00Z"),
                _pr_list_item(3, merged="2024-06-29T23:00:00Z"),
                _pr_list_item(4, merged="2024-06-30T00:00:00Z"),
            ],
            False,
        )
    )

    async def detail(owner, repo, number):
        return _pr_detail(number, merged=f"2024-06-0{number}T00:00:00Z", additions=1, deletions=0)

    mock.get_pull_request = AsyncMock(side_effect=detail)
    mock.list_pull_request_files = AsyncMock(return_value=([], False))
    result = await _compute(mock, settings)
    # Window [Jun 1, Jun 30): includes 2 and 3; 1 is lookback-only; 4 excluded.
    nums = {p.number for p in result.code_churn.pull_requests}
    assert nums == {2, 3}


@pytest.mark.asyncio
async def test_missing_size_incomplete(settings: Settings) -> None:
    mock = AsyncMock(spec=GitHubClient)
    mock.list_pull_requests = AsyncMock(
        return_value=([_pr_list_item(1, merged="2024-06-10T12:00:00Z")], False)
    )
    mock.get_pull_request = AsyncMock(
        return_value=_pr_detail(
            1, merged="2024-06-10T12:00:00Z", additions=None, deletions=None
        )
    )
    mock.list_pull_request_files = AsyncMock(return_value=([], False))
    result = await _compute(mock, settings)
    assert result.code_churn.available is False
    assert result.code_churn.value is None
    assert result.code_churn.missing_size_pr_count == 1
    assert result.code_churn.sample_complete is False
    assert any("missing" in w.lower() for w in result.code_churn.warnings)


@pytest.mark.asyncio
async def test_file_level_not_double_counted(settings: Settings) -> None:
    mock = AsyncMock(spec=GitHubClient)
    mock.list_pull_requests = AsyncMock(
        return_value=([_pr_list_item(1, merged="2024-06-10T12:00:00Z")], False)
    )
    mock.get_pull_request = AsyncMock(
        return_value=_pr_detail(1, merged="2024-06-10T12:00:00Z", additions=5, deletions=5)
    )
    mock.list_pull_request_files = AsyncMock(
        return_value=(
            [
                _file("a.py", additions=5, deletions=0),
                _file("b.py", additions=0, deletions=5),
            ],
            False,
        )
    )
    result = await _compute(mock, settings)
    # PR-level 5+5=10, not sum of files twice.
    assert result.code_churn.total_churn == 10


@pytest.mark.asyncio
async def test_zero_churn_complete(settings: Settings) -> None:
    mock = AsyncMock(spec=GitHubClient)
    mock.list_pull_requests = AsyncMock(return_value=([], False))
    result = await _compute(mock, settings)
    assert result.code_churn.available is True
    assert result.code_churn.value == 0
    assert result.code_churn.sample_complete is True


@pytest.mark.asyncio
async def test_incomplete_pagination_unavailable(settings: Settings) -> None:
    mock = AsyncMock(spec=GitHubClient)

    async def list_prs(*args, **kwargs):
        page = kwargs["page"]
        return ([_pr_list_item(page, merged="2024-06-10T12:00:00Z")], True)

    mock.list_pull_requests = AsyncMock(side_effect=list_prs)
    mock.get_pull_request = AsyncMock(
        side_effect=lambda o, r, n: _pr_detail(n, merged="2024-06-10T12:00:00Z")
    )
    mock.list_pull_request_files = AsyncMock(return_value=([], False))
    result = await _compute(mock, settings)
    assert result.code_churn.available is False
    assert result.code_churn.value is None
    # Measured aggregates are retained for transparency; value stays null.
    assert result.code_churn.measured_pr_count == result.code_churn.eligible_pr_count
    assert result.code_churn.missing_size_pr_count == 0
    assert result.code_churn.total_churn is not None
    assert "identification" in (result.code_churn.reason or "").lower()
    assert "size retrieval" not in (result.code_churn.reason or "").lower()
    assert result.truncated is True


@pytest.mark.asyncio
async def test_file_enrichment_cap_aligned_with_churn_max_prs(settings: Settings) -> None:
    """In-window sample at churn max must not be failed solely by a lower file cap."""
    mock = AsyncMock(spec=GitHubClient)
    count = settings.metrics_churn_max_prs
    assert settings.metrics_revisit_max_file_prs >= count
    items = [
        _pr_list_item(i, merged=f"2024-06-{(i % 28) + 1:02d}T12:00:00Z")
        for i in range(1, count + 1)
    ]
    mock.list_pull_requests = AsyncMock(return_value=(items, False))
    mock.get_pull_request = AsyncMock(
        side_effect=lambda o, r, n: _pr_detail(
            n, merged=f"2024-06-{(n % 28) + 1:02d}T12:00:00Z"
        )
    )
    mock.list_pull_request_files = AsyncMock(
        side_effect=lambda o, r, n, **kwargs: (
            [_file(f"src/file_{n}.py")],
            False,
        )
    )
    result = await _compute(mock, settings)
    assert result.code_churn.available is True
    assert result.code_churn.eligible_pr_count == count
    assert result.code_churn.measured_pr_count == count
    assert result.file_revisit_rate.available is True
    assert result.file_revisit_rate.lookback_pr_count == 0
    assert result.file_revisit_rate.sample_complete is True
    assert not any("file enrichment capped" in note.lower() for note in result.truncation_notes)


@pytest.mark.asyncio
async def test_file_revisit_two_prs(settings: Settings) -> None:
    mock = AsyncMock(spec=GitHubClient)
    mock.list_pull_requests = AsyncMock(
        return_value=(
            [
                _pr_list_item(10, merged="2024-06-01T12:00:00Z"),
                _pr_list_item(15, merged="2024-06-10T12:00:00Z"),
            ],
            False,
        )
    )
    mock.get_pull_request = AsyncMock(
        side_effect=lambda o, r, n: _pr_detail(n, merged="2024-06-10T12:00:00Z")
    )

    async def files(owner, repo, number, **kwargs):
        return ([_file("src/auth.py")], False)

    mock.list_pull_request_files = AsyncMock(side_effect=files)
    result = await _compute(mock, settings)
    fr = result.file_revisit_rate
    assert fr.available is True
    assert fr.unique_files_touched == 1
    assert fr.unique_files_revisited == 1
    assert fr.value == 100.0
    assert fr.revisit_window_days == 30


@pytest.mark.asyncio
async def test_same_file_within_one_pr_not_revisit(settings: Settings) -> None:
    mock = AsyncMock(spec=GitHubClient)
    mock.list_pull_requests = AsyncMock(
        return_value=([_pr_list_item(1, merged="2024-06-10T12:00:00Z")], False)
    )
    mock.get_pull_request = AsyncMock(
        return_value=_pr_detail(1, merged="2024-06-10T12:00:00Z")
    )
    mock.list_pull_request_files = AsyncMock(
        return_value=(
            [_file("src/auth.py"), _file("src/auth.py", additions=2, deletions=0)],
            False,
        )
    )
    result = await _compute(mock, settings)
    assert result.file_revisit_rate.unique_files_revisited == 0
    assert result.file_revisit_rate.value == 0.0


@pytest.mark.asyncio
async def test_revisit_after_30_days_excluded(settings: Settings) -> None:
    mock = AsyncMock(spec=GitHubClient)
    mock.list_pull_requests = AsyncMock(
        return_value=(
            [
                _pr_list_item(1, merged="2024-06-01T12:00:00Z"),
                _pr_list_item(2, merged="2024-07-05T12:00:00Z"),  # outside to=Jun30
            ],
            False,
        )
    )
    # Only PR1 in window; no second touch in sample for window files from later PR outside.
    mock.get_pull_request = AsyncMock(
        return_value=_pr_detail(1, merged="2024-06-01T12:00:00Z")
    )
    mock.list_pull_request_files = AsyncMock(return_value=([_file("a.py")], False))
    result = await _compute(mock, settings)
    assert result.file_revisit_rate.unique_files_revisited == 0


@pytest.mark.asyncio
async def test_exact_30_day_boundary_counts(settings: Settings) -> None:
    mock = AsyncMock(spec=GitHubClient)
    mock.list_pull_requests = AsyncMock(
        return_value=(
            [
                _pr_list_item(1, merged="2024-06-01T12:00:00Z"),
                _pr_list_item(2, merged="2024-07-01T12:00:00Z"),
            ],
            False,
        )
    )
    # to is Jun 30 — PR2 is outside window. Use both inside window with exactly 30 days.
    mock.list_pull_requests = AsyncMock(
        return_value=(
            [
                _pr_list_item(1, merged="2024-06-01T00:00:00Z"),
                _pr_list_item(2, merged="2024-07-01T00:00:00Z"),  # outside [Jun1, Jun30)
            ],
            False,
        )
    )
    # Adjust: both in June with 30-day span ending Jun 30 exclusive — use May 20 lookback + Jun 19
    mock.list_pull_requests = AsyncMock(
        return_value=(
            [
                _pr_list_item(1, merged="2024-05-20T00:00:00Z"),  # lookback
                _pr_list_item(2, merged="2024-06-19T00:00:00Z"),  # exactly 30 days later
            ],
            False,
        )
    )
    mock.get_pull_request = AsyncMock(
        side_effect=lambda o, r, n: _pr_detail(
            n, merged="2024-06-19T00:00:00Z" if n == 2 else "2024-05-20T00:00:00Z"
        )
    )
    mock.list_pull_request_files = AsyncMock(return_value=([_file("a.py")], False))
    result = await _compute(mock, settings)
    assert result.file_revisit_rate.unique_files_revisited == 1
    assert result.file_revisit_rate.value == 100.0


@pytest.mark.asyncio
async def test_lookback_establishes_previous_modification(settings: Settings) -> None:
    mock = AsyncMock(spec=GitHubClient)
    mock.list_pull_requests = AsyncMock(
        return_value=(
            [
                _pr_list_item(1, merged="2024-05-20T12:00:00Z"),
                _pr_list_item(2, merged="2024-06-10T12:00:00Z"),
            ],
            False,
        )
    )
    mock.get_pull_request = AsyncMock(
        side_effect=lambda o, r, n: _pr_detail(
            n, merged="2024-06-10T12:00:00Z" if n == 2 else "2024-05-20T12:00:00Z"
        )
    )
    mock.list_pull_request_files = AsyncMock(return_value=([_file("svc.py")], False))
    result = await _compute(mock, settings)
    assert result.file_revisit_rate.lookback_pr_count == 1
    assert result.file_revisit_rate.unique_files_revisited == 1
    # Lookback-only PR #1 must not require detail fetch; only in-window #2.
    detail_numbers = [c.args[2] for c in mock.get_pull_request.await_args_list]
    assert detail_numbers == [2]
    assert mock.list_pull_request_files.await_count >= 2


@pytest.mark.asyncio
async def test_lookback_only_skips_unused_pr_detail_fetch(settings: Settings) -> None:
    mock = AsyncMock(spec=GitHubClient)
    mock.list_pull_requests = AsyncMock(
        return_value=(
            [
                _pr_list_item(1, merged="2024-05-15T12:00:00Z"),
                _pr_list_item(2, merged="2024-05-20T12:00:00Z"),
                _pr_list_item(3, merged="2024-06-10T12:00:00Z"),
            ],
            False,
        )
    )
    mock.get_pull_request = AsyncMock(
        return_value=_pr_detail(3, merged="2024-06-10T12:00:00Z", additions=5, deletions=1)
    )
    mock.list_pull_request_files = AsyncMock(return_value=([_file("x.py")], False))
    result = await _compute(mock, settings)
    assert result.code_churn.available is True
    assert result.code_churn.measured_pr_count == 1
    assert mock.get_pull_request.await_count == 1
    assert mock.get_pull_request.await_args.args[2] == 3
    # Files still enriched for lookback + in-window.
    assert mock.list_pull_request_files.await_count == 3
    assert result.pr_detail_requests == 1
    assert result.pr_file_requests == 3


@pytest.mark.asyncio
async def test_rename_with_previous_filename(settings: Settings) -> None:
    mock = AsyncMock(spec=GitHubClient)
    mock.list_pull_requests = AsyncMock(
        return_value=(
            [
                _pr_list_item(1, merged="2024-06-01T12:00:00Z"),
                _pr_list_item(2, merged="2024-06-10T12:00:00Z"),
            ],
            False,
        )
    )
    mock.get_pull_request = AsyncMock(
        side_effect=lambda o, r, n: _pr_detail(n, merged="2024-06-10T12:00:00Z")
    )

    async def files(owner, repo, number, **kwargs):
        if number == 1:
            return ([_file("old_name.py")], False)
        return (
            [
                _file(
                    "new_name.py",
                    status="renamed",
                    previous="old_name.py",
                    additions=1,
                    deletions=1,
                )
            ],
            False,
        )

    mock.list_pull_request_files = AsyncMock(side_effect=files)
    result = await _compute(mock, settings)
    assert result.file_revisit_rate.unique_files_touched == 1
    assert result.file_revisit_rate.unique_files_revisited == 1


@pytest.mark.asyncio
async def test_ambiguous_rename_incomplete(settings: Settings) -> None:
    mock = AsyncMock(spec=GitHubClient)
    mock.list_pull_requests = AsyncMock(
        return_value=([_pr_list_item(1, merged="2024-06-10T12:00:00Z")], False)
    )
    mock.get_pull_request = AsyncMock(
        return_value=_pr_detail(1, merged="2024-06-10T12:00:00Z")
    )
    mock.list_pull_request_files = AsyncMock(
        return_value=(
            [_file("new.py", status="renamed", previous=None)],
            False,
        )
    )
    result = await _compute(mock, settings)
    assert result.file_revisit_rate.available is False
    assert result.file_revisit_rate.value is None
    assert any("previous_filename" in w for w in result.file_revisit_rate.warnings)


@pytest.mark.asyncio
async def test_multiple_revisits_counted_once(settings: Settings) -> None:
    mock = AsyncMock(spec=GitHubClient)
    mock.list_pull_requests = AsyncMock(
        return_value=(
            [
                _pr_list_item(1, merged="2024-06-01T12:00:00Z"),
                _pr_list_item(2, merged="2024-06-05T12:00:00Z"),
                _pr_list_item(3, merged="2024-06-08T12:00:00Z"),
            ],
            False,
        )
    )
    mock.get_pull_request = AsyncMock(
        side_effect=lambda o, r, n: _pr_detail(n, merged="2024-06-08T12:00:00Z")
    )
    mock.list_pull_request_files = AsyncMock(return_value=([_file("a.py")], False))
    result = await _compute(mock, settings)
    assert result.file_revisit_rate.unique_files_revisited == 1
    assert result.file_revisit_rate.value == 100.0


@pytest.mark.asyncio
async def test_different_files_independent_and_case_sensitive(settings: Settings) -> None:
    mock = AsyncMock(spec=GitHubClient)
    mock.list_pull_requests = AsyncMock(
        return_value=(
            [
                _pr_list_item(1, merged="2024-06-01T12:00:00Z"),
                _pr_list_item(2, merged="2024-06-05T12:00:00Z"),
            ],
            False,
        )
    )
    mock.get_pull_request = AsyncMock(
        side_effect=lambda o, r, n: _pr_detail(n, merged="2024-06-05T12:00:00Z")
    )

    async def files(owner, repo, number, **kwargs):
        if number == 1:
            return ([_file("Auth.py"), _file("other.py")], False)
        return ([_file("auth.py")], False)  # different case → distinct

    mock.list_pull_request_files = AsyncMock(side_effect=files)
    result = await _compute(mock, settings)
    assert result.file_revisit_rate.unique_files_touched == 3
    assert result.file_revisit_rate.unique_files_revisited == 0


@pytest.mark.asyncio
async def test_missing_files_incomplete_no_false_zero(settings: Settings) -> None:
    mock = AsyncMock(spec=GitHubClient)
    mock.list_pull_requests = AsyncMock(
        return_value=([_pr_list_item(1, merged="2024-06-10T12:00:00Z")], False)
    )
    mock.get_pull_request = AsyncMock(
        return_value=_pr_detail(1, merged="2024-06-10T12:00:00Z")
    )
    mock.list_pull_request_files = AsyncMock(side_effect=Exception("boom"))
    result = await _compute(mock, settings)
    assert result.file_revisit_rate.available is False
    assert result.file_revisit_rate.value is None
    assert result.file_revisit_rate.value != 0


@pytest.mark.asyncio
async def test_binary_file_path_counted_no_invented_lines(settings: Settings) -> None:
    mock = AsyncMock(spec=GitHubClient)
    mock.list_pull_requests = AsyncMock(
        return_value=([_pr_list_item(1, merged="2024-06-10T12:00:00Z")], False)
    )
    mock.get_pull_request = AsyncMock(
        return_value=_pr_detail(1, merged="2024-06-10T12:00:00Z", additions=0, deletions=0)
    )
    mock.list_pull_request_files = AsyncMock(
        return_value=(
            [_file("photo.png", additions=0, deletions=0, patch=None)],
            False,
        )
    )
    result = await _compute(mock, settings)
    assert result.code_churn.total_churn == 0
    assert result.file_revisit_rate.unique_files_touched == 1


def test_engineering_metrics_api_includes_churn(client: TestClient) -> None:
    mock = AsyncMock(spec=GitHubClient)
    mock.get_repository = AsyncMock(return_value={"id": 1, "name": REPO})
    mock.list_workflow_runs = AsyncMock(return_value=([], False))
    mock.list_pull_requests = AsyncMock(
        return_value=([_pr_list_item(1, merged="2024-06-10T12:00:00Z")], False)
    )
    mock.get_pull_request = AsyncMock(
        return_value=_pr_detail(1, merged="2024-06-10T12:00:00Z", additions=7, deletions=3)
    )
    mock.list_pull_request_files = AsyncMock(return_value=([_file("a.py")], False))
    mock.compare_commits = AsyncMock(return_value={"commits": [], "total_commits": 0})
    app.dependency_overrides[github_client] = lambda: mock

    response = client.get(
        f"/api/v1/analytics/repositories/{ORG}/{REPO}/engineering-metrics",
        params={"from": "2024-06-01", "to": "2024-06-30"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["code_churn"]["total_churn"] == 10
    assert body["code_churn"]["total_additions"] == 7
    assert body["code_churn"]["total_deletions"] == 3
    assert "file_revisit_rate" in body
    assert body["file_revisit_rate"]["revisit_window_days"] == 30

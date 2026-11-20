"""Module 3 Priority 4 — bounded concurrent PR detail retrieval."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from cryptography.fernet import Fernet

from app.clients.github_client import GitHubClient
from app.core.config import Settings
from app.core.exceptions import GitHubRateLimitError
from app.services.churn_revisit_service import ChurnRevisitService
from app.services.credential_store import CredentialStore, StoredGitHubConnection

PAT = "github_pat_module3_detail_concurrency_secret"
ORG = "acme"
REPO = "widgets"


def _pr_list_item(number: int, *, merged: str) -> dict[str, Any]:
    return {
        "number": number,
        "title": f"PR {number}",
        "body": "",
        "state": "closed",
        "draft": False,
        "user": {"login": "octocat", "avatar_url": "https://avatars.githubusercontent.com/u/1"},
        "created_at": "2024-05-01T10:00:00Z",
        "updated_at": merged,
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
    additions: int | None = 3,
    deletions: int | None = 1,
) -> dict[str, Any]:
    payload = _pr_list_item(number, merged=merged)
    payload.update(
        {
            "merged": True,
            "additions": additions,
            "deletions": deletions,
            "changed_files": 1,
            "commits": 1,
            "comments": 0,
            "review_comments": 0,
        }
    )
    return payload


def _file(filename: str) -> dict[str, Any]:
    return {
        "filename": filename,
        "status": "modified",
        "additions": 1,
        "deletions": 1,
        "changes": 2,
        "previous_filename": None,
        "patch": "@@",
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
        github_api_transient_retries=1,
        github_api_retry_backoff_seconds=0.0,
        metrics_revisit_window_days=30,
        metrics_churn_max_closed_pages=3,
        metrics_churn_closed_per_page=30,
        metrics_churn_max_prs=50,
        metrics_churn_max_detail_fetches=50,
        metrics_revisit_max_file_prs=50,
        metrics_revisit_max_file_pages_per_pr=2,
        metrics_files_per_page=100,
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


def _range() -> tuple[datetime, datetime]:
    return (
        datetime(2024, 6, 1, tzinfo=timezone.utc),
        datetime(2024, 6, 30, tzinfo=timezone.utc),
    )


async def _compute(mock: AsyncMock, settings: Settings):
    service = ChurnRevisitService(mock, settings)
    start, end = _range()
    return await service.compute(ORG, REPO, range_from=start, range_to=end)


def _base_mock(pr_numbers: list[int], *, merged_map: dict[int, str] | None = None) -> AsyncMock:
    merged = merged_map or {
        n: f"2024-06-{min(10 + i, 28):02d}T12:00:00Z" for i, n in enumerate(pr_numbers)
    }
    mock = AsyncMock(spec=GitHubClient)
    mock.ensure_http_ready = MagicMock()
    mock.list_pull_requests = AsyncMock(
        return_value=(
            [_pr_list_item(n, merged=merged[n]) for n in pr_numbers],
            False,
        )
    )
    mock.get_pull_request = AsyncMock(
        side_effect=lambda o, r, n: _pr_detail(n, merged=merged[n])
    )
    mock.list_pull_request_files = AsyncMock(
        side_effect=lambda o, r, n, **kwargs: ([_file(f"{n}.py")], False)
    )
    return mock


@pytest.mark.asyncio
async def test_peak_concurrent_detail_tasks_never_exceed_3(settings: Settings) -> None:
    pr_numbers = list(range(1, 8))
    mock = _base_mock(pr_numbers)
    in_flight = 0
    peak = 0
    lock = asyncio.Lock()

    async def detail(owner, repo, number):
        nonlocal in_flight, peak
        async with lock:
            in_flight += 1
            peak = max(peak, in_flight)
            assert in_flight <= 3
        await asyncio.sleep(0.04)
        async with lock:
            in_flight -= 1
        return _pr_detail(number, merged=f"2024-06-10T12:00:00Z")

    mock.get_pull_request = AsyncMock(side_effect=detail)
    result = await _compute(mock, settings)
    assert peak == 3
    assert result.max_observed_detail_concurrency == 3
    assert result.code_churn.available is True
    mock.ensure_http_ready.assert_called()


@pytest.mark.asyncio
async def test_multiple_prs_enrich_successfully_in_parallel(settings: Settings) -> None:
    pr_numbers = [1, 2, 3, 4]
    mock = _base_mock(pr_numbers)
    loop = asyncio.get_running_loop()

    async def detail(owner, repo, number):
        await asyncio.sleep(0.05)
        return _pr_detail(number, merged=f"2024-06-10T12:00:00Z", additions=number, deletions=1)

    mock.get_pull_request = AsyncMock(side_effect=detail)
    t0 = loop.time()
    result = await _compute(mock, settings)
    elapsed = loop.time() - t0
    # Sequential detail sleeps alone would be ~0.20s; concurrency finishes sooner.
    assert elapsed < 0.22
    assert result.max_observed_detail_concurrency >= 2
    assert result.pr_detail_requests == 4
    assert result.code_churn.measured_pr_count == 4
    # additions+deletions: (1+1)+(2+1)+(3+1)+(4+1) = 14
    assert result.code_churn.total_churn == 14


@pytest.mark.asyncio
async def test_one_pr_detail_fails_others_still_complete(settings: Settings) -> None:
    pr_numbers = [1, 2, 3, 4]
    mock = _base_mock(pr_numbers)

    async def detail(owner, repo, number):
        if number == 2:
            raise RuntimeError("detail boom")
        await asyncio.sleep(0.01)
        return _pr_detail(number, merged=f"2024-06-10T12:00:00Z", additions=5, deletions=1)

    mock.get_pull_request = AsyncMock(side_effect=detail)
    result = await _compute(mock, settings)
    assert result.pr_detail_requests == 4
    assert result.code_churn.available is False
    assert result.code_churn.value is None
    assert result.code_churn.missing_size_pr_count == 1
    assert result.code_churn.measured_pr_count == 3
    assert result.code_churn.sample_complete is False
    # Successful PR sizes retained in samples.
    measured = [s for s in result.code_churn.pull_requests if s.size_available]
    assert len(measured) == 3


@pytest.mark.asyncio
async def test_rate_limit_keeps_churn_incomplete_under_concurrency(
    settings: Settings,
) -> None:
    pr_numbers = [1, 2, 3]
    mock = _base_mock(pr_numbers)

    async def detail(owner, repo, number):
        if number == 2:
            raise GitHubRateLimitError("rate limited", retry_after=1)
        return _pr_detail(number, merged=f"2024-06-10T12:00:00Z")

    mock.get_pull_request = AsyncMock(side_effect=detail)
    result = await _compute(mock, settings)
    assert result.code_churn.available is False
    assert result.code_churn.value is None
    assert result.code_churn.sample_complete is False
    assert result.pr_detail_requests == 3


@pytest.mark.asyncio
async def test_transient_retry_under_concurrent_detail_retrieval(
    settings: Settings,
) -> None:
    client = GitHubClient(settings, token=PAT, organisation=ORG)
    attempts: dict[str, int] = {}
    in_flight = 0
    peak = 0
    lock = asyncio.Lock()

    async def fake_request(method: str, path: str, **kwargs):
        nonlocal in_flight, peak
        if path.endswith("/pulls") or path.rstrip("/").endswith("/pulls"):
            return httpx.Response(
                200,
                json=[
                    _pr_list_item(1, merged="2024-06-10T12:00:00Z"),
                    _pr_list_item(2, merged="2024-06-12T12:00:00Z"),
                    _pr_list_item(3, merged="2024-06-14T12:00:00Z"),
                ],
                request=httpx.Request(method, f"https://api.github.test{path}"),
                headers={"link": ""},
            )
        if "/files" in path:
            number = int(path.split("/pulls/")[1].split("/")[0])
            return httpx.Response(
                200,
                json=[_file(f"{number}.py")],
                request=httpx.Request(method, f"https://api.github.test{path}"),
                headers={"link": ""},
            )

        # PR detail
        async with lock:
            in_flight += 1
            peak = max(peak, in_flight)
        try:
            number = int(path.rstrip("/").split("/")[-1])
            key = path
            attempts[key] = attempts.get(key, 0) + 1
            if attempts[key] == 1 and number == 1:
                return httpx.Response(
                    502,
                    json={"message": "bad gateway"},
                    request=httpx.Request(method, f"https://api.github.test{path}"),
                )
            await asyncio.sleep(0.02)
            return httpx.Response(
                200,
                json=_pr_detail(number, merged="2024-06-12T12:00:00Z"),
                request=httpx.Request(method, f"https://api.github.test{path}"),
            )
        finally:
            async with lock:
                in_flight -= 1

    mock_http = AsyncMock()
    mock_http.request = AsyncMock(side_effect=fake_request)
    mock_http.aclose = AsyncMock()
    client._http = mock_http

    service = ChurnRevisitService(client, settings)
    start, end = _range()
    result = await service.compute(ORG, REPO, range_from=start, range_to=end)
    await client.aclose()

    assert peak <= 3
    assert result.max_observed_detail_concurrency <= 3
    assert client.transient_retries >= 1
    assert result.code_churn.available is True
    assert result.pr_detail_requests == 3


@pytest.mark.asyncio
async def test_lookback_only_prs_skip_detail_retrieval(settings: Settings) -> None:
    merged = {
        1: "2024-05-15T12:00:00Z",  # lookback
        2: "2024-05-20T12:00:00Z",  # lookback
        3: "2024-06-10T12:00:00Z",  # in-window
    }
    mock = _base_mock([1, 2, 3], merged_map=merged)
    result = await _compute(mock, settings)
    assert mock.get_pull_request.await_count == 1
    assert mock.get_pull_request.await_args.args[2] == 3
    assert result.pr_detail_requests == 1
    assert mock.list_pull_request_files.await_count == 3
    assert result.max_observed_detail_concurrency == 1


@pytest.mark.asyncio
async def test_request_counters_and_memoization(settings: Settings) -> None:
    """Service counters count get_pull_request invocations; client memo avoids duplicate HTTP."""
    client = GitHubClient(settings, token=PAT, organisation=ORG)
    http_calls = 0

    async def fake_request(method: str, path: str, **kwargs):
        nonlocal http_calls
        http_calls += 1
        if path.endswith("/pulls"):
            return httpx.Response(
                200,
                json=[
                    _pr_list_item(1, merged="2024-06-10T12:00:00Z"),
                    _pr_list_item(2, merged="2024-06-12T12:00:00Z"),
                ],
                request=httpx.Request(method, f"https://api.github.test{path}"),
                headers={"link": ""},
            )
        if "/files" in path:
            number = int(path.split("/pulls/")[1].split("/")[0])
            return httpx.Response(
                200,
                json=[_file(f"{number}.py")],
                request=httpx.Request(method, f"https://api.github.test{path}"),
                headers={"link": ""},
            )
        number = int(path.rstrip("/").split("/")[-1])
        return httpx.Response(
            200,
            json=_pr_detail(number, merged="2024-06-12T12:00:00Z", additions=4, deletions=2),
            request=httpx.Request(method, f"https://api.github.test{path}"),
        )

    mock_http = AsyncMock()
    mock_http.request = AsyncMock(side_effect=fake_request)
    mock_http.aclose = AsyncMock()
    client._http = mock_http

    # Seed memo for PR 1 — compute should still count a service detail request,
    # but HTTP should not be repeated for that PR.
    await client.get_pull_request(ORG, REPO, 1)
    http_before_compute = http_calls

    service = ChurnRevisitService(client, settings)
    start, end = _range()
    result = await service.compute(ORG, REPO, range_from=start, range_to=end)
    await client.aclose()

    assert result.pr_detail_requests == 2
    # list (1) already done before compute for PR1 detail; during compute:
    # list pulls + detail PR2 (+ maybe PR1 cache miss none) + 2 file calls
    detail_http_during = http_calls - http_before_compute
    # 1 list + 1 uncached detail (PR2) + 2 files = 4; PR1 detail is memoized
    assert detail_http_during == 4
    assert result.code_churn.total_churn == 12  # (4+2)*2


@pytest.mark.asyncio
async def test_code_churn_matches_sequential_golden_fixture(settings: Settings) -> None:
    pr_numbers = [1, 2, 3]
    sizes = {1: (10, 2), 2: (4, 1), 3: (6, 3)}
    mock = _base_mock(pr_numbers)

    async def detail(owner, repo, number):
        add, delete = sizes[number]
        return _pr_detail(
            number,
            merged=f"2024-06-{10 + number}T12:00:00Z",
            additions=add,
            deletions=delete,
        )

    mock.get_pull_request = AsyncMock(side_effect=detail)
    result = await _compute(mock, settings)
    assert result.code_churn.available is True
    assert result.code_churn.sample_complete is True
    assert result.code_churn.total_additions == 20
    assert result.code_churn.total_deletions == 6
    assert result.code_churn.total_churn == 26
    assert result.code_churn.value == 26
    assert result.code_churn.eligible_pr_count == 3
    assert result.code_churn.measured_pr_count == 3
    assert result.code_churn.average_churn_per_pr == pytest.approx(26 / 3)
    assert result.code_churn.median_churn_per_pr == 9  # sorted churns 5, 9, 12
    by_number = {s.number: s for s in result.code_churn.pull_requests}
    assert by_number[1].additions == 10 and by_number[1].deletions == 2
    assert by_number[2].churn == 5
    assert by_number[3].churn == 9


@pytest.mark.asyncio
async def test_file_revisit_completeness_unchanged_with_detail_concurrency(
    settings: Settings,
) -> None:
    settings.metrics_revisit_max_file_pages_per_pr = 2
    mock = _base_mock([10, 11])

    async def files(owner, repo, number, **kwargs):
        page = kwargs.get("page", 1)
        return ([_file(f"f{number}-p{page}.py")], True)

    mock.list_pull_request_files = AsyncMock(side_effect=files)
    result = await _compute(mock, settings)
    assert result.file_revisit_rate.available is False
    assert result.file_revisit_rate.sample_complete is False
    assert result.code_churn.available is True


@pytest.mark.asyncio
async def test_detail_and_file_phases_do_not_overlap(settings: Settings) -> None:
    pr_numbers = [1, 2, 3, 4]
    mock = _base_mock(pr_numbers)
    detail_windows: list[tuple[float, float]] = []
    file_windows: list[tuple[float, float]] = []
    lock = asyncio.Lock()
    loop = asyncio.get_running_loop()

    async def detail(owner, repo, number):
        start = loop.time()
        await asyncio.sleep(0.03)
        end = loop.time()
        async with lock:
            detail_windows.append((start, end))
        return _pr_detail(number, merged=f"2024-06-10T12:00:00Z")

    async def files(owner, repo, number, **kwargs):
        start = loop.time()
        await asyncio.sleep(0.03)
        end = loop.time()
        async with lock:
            file_windows.append((start, end))
        return ([_file(f"{number}.py")], False)

    mock.get_pull_request = AsyncMock(side_effect=detail)
    mock.list_pull_request_files = AsyncMock(side_effect=files)
    result = await _compute(mock, settings)

    assert detail_windows and file_windows
    last_detail_end = max(end for _, end in detail_windows)
    first_file_start = min(start for start, _ in file_windows)
    assert first_file_start >= last_detail_end
    assert result.max_observed_detail_concurrency == 3
    assert result.max_observed_file_concurrency == 3


@pytest.mark.asyncio
async def test_file_concurrency_remains_capped_at_3(settings: Settings) -> None:
    pr_numbers = list(range(1, 8))
    mock = _base_mock(pr_numbers)
    in_flight = 0
    peak = 0
    lock = asyncio.Lock()

    async def files(owner, repo, number, **kwargs):
        nonlocal in_flight, peak
        async with lock:
            in_flight += 1
            peak = max(peak, in_flight)
            assert in_flight <= 3
        await asyncio.sleep(0.03)
        async with lock:
            in_flight -= 1
        return ([_file(f"{number}.py")], False)

    mock.list_pull_request_files = AsyncMock(side_effect=files)
    result = await _compute(mock, settings)
    assert peak == 3
    assert result.max_observed_file_concurrency == 3
    assert result.max_observed_detail_concurrency <= 3


@pytest.mark.asyncio
async def test_detail_budget_preserved_under_concurrency(settings: Settings) -> None:
    settings.metrics_churn_max_detail_fetches = 2
    pr_numbers = [1, 2, 3, 4]
    mock = _base_mock(pr_numbers)
    result = await _compute(mock, settings)
    assert mock.get_pull_request.await_count == 2
    assert result.pr_detail_requests == 2
    assert result.code_churn.available is False
    assert result.code_churn.missing_size_pr_count == 2
    assert any("request budget" in w.lower() for s in result.code_churn.pull_requests for w in s.warnings)

"""Module 3 Phase 2 — bounded concurrent PR file retrieval."""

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

PAT = "github_pat_module3_file_concurrency_secret"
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


def _pr_detail(number: int, *, merged: str) -> dict[str, Any]:
    payload = _pr_list_item(number, merged=merged)
    payload.update(
        {
            "merged": True,
            "additions": 3,
            "deletions": 1,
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


def _base_mock(pr_numbers: list[int]) -> AsyncMock:
    merged = {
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
    return mock


@pytest.mark.asyncio
async def test_peak_concurrent_file_tasks_never_exceed_3(settings: Settings) -> None:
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
        await asyncio.sleep(0.04)
        async with lock:
            in_flight -= 1
        return ([_file(f"{number}.py")], False)

    mock.list_pull_request_files = AsyncMock(side_effect=files)
    result = await _compute(mock, settings)
    assert peak == 3
    assert result.max_observed_file_concurrency == 3
    assert peak <= 3
    assert result.file_revisit_rate.available is True
    mock.ensure_http_ready.assert_called()


@pytest.mark.asyncio
async def test_multiple_prs_retrieve_successfully_in_parallel(settings: Settings) -> None:
    pr_numbers = [1, 2, 3, 4]
    mock = _base_mock(pr_numbers)
    started: list[float] = []
    loop = asyncio.get_running_loop()

    async def files(owner, repo, number, **kwargs):
        started.append(loop.time())
        await asyncio.sleep(0.05)
        return ([_file(f"p{number}.py")], False)

    mock.list_pull_request_files = AsyncMock(side_effect=files)
    t0 = loop.time()
    result = await _compute(mock, settings)
    elapsed = loop.time() - t0
    # Sequential would be ~0.20s of file sleeps alone; parallel with 3 slots finishes sooner.
    assert elapsed < 0.18
    assert result.max_observed_file_concurrency >= 2
    assert result.pr_file_requests == 4
    assert result.file_revisit_rate.unique_files_touched == 4
    assert mock.list_pull_request_files.await_count == 4


@pytest.mark.asyncio
async def test_one_pr_fails_others_still_complete(settings: Settings) -> None:
    pr_numbers = [1, 2, 3, 4]
    mock = _base_mock(pr_numbers)

    async def files(owner, repo, number, **kwargs):
        if number == 2:
            raise RuntimeError("files boom")
        await asyncio.sleep(0.01)
        return ([_file(f"{number}.py")], False)

    mock.list_pull_request_files = AsyncMock(side_effect=files)
    result = await _compute(mock, settings)
    assert result.pr_file_requests == 4
    assert result.truncated is True
    assert result.file_revisit_rate.available is False
    assert result.file_revisit_rate.value is None
    assert result.file_revisit_rate.sample_complete is False
    # Successful PRs still contributed identifiable paths before incompleteness gated the metric.
    assert any("unavailable" in n.lower() or "truncated" in n.lower() for n in result.truncation_notes)


@pytest.mark.asyncio
async def test_rate_limit_keeps_revisit_incomplete_under_concurrency(
    settings: Settings,
) -> None:
    pr_numbers = [1, 2, 3]
    mock = _base_mock(pr_numbers)

    async def files(owner, repo, number, **kwargs):
        if number == 2:
            raise GitHubRateLimitError("rate limited", retry_after=1)
        return ([_file(f"{number}.py")], False)

    mock.list_pull_request_files = AsyncMock(side_effect=files)
    result = await _compute(mock, settings)
    assert result.file_revisit_rate.available is False
    assert result.file_revisit_rate.value is None
    assert result.truncated is True
    assert result.pr_file_requests == 3


@pytest.mark.asyncio
async def test_transient_retry_under_concurrent_file_retrieval(settings: Settings) -> None:
    """Real GitHubClient retries remain accurate when file calls overlap."""
    client = GitHubClient(settings, token=PAT, organisation=ORG)
    attempts: dict[str, int] = {}
    in_flight = 0
    peak = 0
    lock = asyncio.Lock()

    async def fake_request(method: str, path: str, **kwargs):
        nonlocal in_flight, peak
        if "/files" not in path:
            if path.endswith("/pulls") or "/pulls?" in path:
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
            # PR detail
            number = int(path.rstrip("/").split("/")[-1])
            return httpx.Response(
                200,
                json=_pr_detail(number, merged="2024-06-12T12:00:00Z"),
                request=httpx.Request(method, f"https://api.github.test{path}"),
            )

        async with lock:
            in_flight += 1
            peak = max(peak, in_flight)
        try:
            key = path
            attempts[key] = attempts.get(key, 0) + 1
            if attempts[key] == 1 and path.endswith("/1/files"):
                return httpx.Response(
                    502,
                    json={"message": "bad gateway"},
                    request=httpx.Request(method, f"https://api.github.test{path}"),
                )
            await asyncio.sleep(0.02)
            number = int(path.split("/pulls/")[1].split("/")[0])
            return httpx.Response(
                200,
                json=[_file(f"{number}.py")],
                request=httpx.Request(method, f"https://api.github.test{path}"),
                headers={"link": ""},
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
    assert result.max_observed_file_concurrency <= 3
    assert client.transient_retries >= 1
    assert result.file_revisit_rate.available is True
    assert result.pr_file_requests == 3


@pytest.mark.asyncio
async def test_pagination_within_pr_remains_sequential(settings: Settings) -> None:
    settings.metrics_revisit_max_file_pages_per_pr = 2
    pr_numbers = [1, 2, 3]
    mock = _base_mock(pr_numbers)
    active_page: dict[int, int] = {}
    page_sequences: dict[int, list[int]] = {n: [] for n in pr_numbers}
    lock = asyncio.Lock()

    async def files(owner, repo, number, **kwargs):
        page = kwargs.get("page", 1)
        async with lock:
            assert number not in active_page, (
                f"PR {number} started page {page} while page "
                f"{active_page[number]} still in flight"
            )
            active_page[number] = page
            page_sequences[number].append(page)
        await asyncio.sleep(0.03)
        async with lock:
            del active_page[number]
        if page == 1:
            return ([_file(f"{number}-p1.py")], True)
        return ([_file(f"{number}-p2.py")], False)

    mock.list_pull_request_files = AsyncMock(side_effect=files)
    result = await _compute(mock, settings)
    for number in pr_numbers:
        assert page_sequences[number] == [1, 2]
    assert result.pr_file_requests == 6
    assert result.max_observed_file_concurrency == 3


@pytest.mark.asyncio
async def test_results_deterministic_regardless_of_completion_order(
    settings: Settings,
) -> None:
    pr_numbers = [1, 2, 3, 4, 5]
    delays = {1: 0.08, 2: 0.01, 3: 0.05, 4: 0.02, 5: 0.03}
    mock = _base_mock(pr_numbers)

    async def files(owner, repo, number, **kwargs):
        await asyncio.sleep(delays[number])
        return ([_file(f"unique-{number}.py")], False)

    mock.list_pull_request_files = AsyncMock(side_effect=files)
    result = await _compute(mock, settings)
    assert result.pr_file_requests == 5
    assert result.file_revisit_rate.unique_files_touched == 5
    assert result.file_revisit_rate.unique_files_revisited == 0
    assert result.file_revisit_rate.value == 0.0
    assert result.code_churn.measured_pr_count == 5
    assert result.code_churn.total_churn == 5 * 4  # additions+deletions from detail


@pytest.mark.asyncio
async def test_request_counters_reflect_actual_file_calls(settings: Settings) -> None:
    pr_numbers = [1, 2, 3]
    mock = _base_mock(pr_numbers)
    call_count = 0

    async def files(owner, repo, number, **kwargs):
        nonlocal call_count
        page = kwargs.get("page", 1)
        call_count += 1
        if number == 1 and page == 1:
            return ([_file("a.py")], True)
        if number == 1 and page == 2:
            return ([_file("b.py")], False)
        return ([_file(f"{number}.py")], False)

    mock.list_pull_request_files = AsyncMock(side_effect=files)
    result = await _compute(mock, settings)
    assert call_count == 4
    assert result.pr_file_requests == 4
    assert result.requests_used == result.closed_pr_list_requests + result.pr_detail_requests + result.pr_file_requests


@pytest.mark.asyncio
async def test_truncation_and_selective_extra_page_still_correct(
    settings: Settings,
) -> None:
    settings.metrics_revisit_max_file_pages_per_pr = 2
    mock = _base_mock([10, 11])

    async def files(owner, repo, number, **kwargs):
        page = kwargs.get("page", 1)
        return ([_file(f"f{number}-p{page}.py")], True)

    mock.list_pull_request_files = AsyncMock(side_effect=files)
    result = await _compute(mock, settings)
    # 2 PRs × (2 base pages + 1 selective extra) = 6
    assert result.pr_file_requests == 6
    assert result.truncated is True
    assert result.file_revisit_rate.available is False
    assert result.file_revisit_rate.sample_complete is False


@pytest.mark.asyncio
async def test_file_revisit_strict_when_any_required_retrieval_incomplete(
    settings: Settings,
) -> None:
    mock = _base_mock([1, 2, 3])

    async def files(owner, repo, number, **kwargs):
        if number == 3:
            raise TimeoutError("slow")
        return ([_file("shared.py")], False)

    mock.list_pull_request_files = AsyncMock(side_effect=files)
    result = await _compute(mock, settings)
    assert result.file_revisit_rate.available is False
    assert result.file_revisit_rate.value is None
    assert result.file_revisit_rate.sample_complete is False
    assert any("incomplete" in w.lower() for w in result.file_revisit_rate.warnings)

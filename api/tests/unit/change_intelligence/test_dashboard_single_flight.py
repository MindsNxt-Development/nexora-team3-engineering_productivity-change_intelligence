"""Metadata-first dashboard: single-flight loads, explicit per-PR analysis, reuse,
stale detection, and retry. No network and no language-model calls."""

from __future__ import annotations

import asyncio

import pytest
from fastapi.testclient import TestClient

from app.change_intelligence.providers.e2e_checkout_fixture import (
    build_checkout_source_records,
)
from app.change_intelligence.schemas.poc_dashboard import (
    PocDashboardResponse,
    PocPullRequest,
    PocScopeView,
    PocSemanticScopeView,
)
from app.change_intelligence.services import poc_dashboard
from app.change_intelligence.services.single_flight import SingleFlight
from app.main import app


@pytest.fixture(autouse=True)
def _clean_cache():
    poc_dashboard.clear_poc_dashboard_cache()
    yield
    poc_dashboard.clear_poc_dashboard_cache()


def _dashboard(label: str) -> PocDashboardResponse:
    return PocDashboardResponse(
        data_source=label,
        hierarchy_notes=[],
        pull_requests=[],
        last_run_at=None,
        generated_at=None,
    )


# --- single-flight on the dashboard request ---------------------------------


@pytest.mark.asyncio
async def test_identical_concurrent_requests_share_one_build(monkeypatch) -> None:
    release = asyncio.Event()
    calls: list[dict] = []

    async def _build(**kwargs):
        calls.append(kwargs)
        await release.wait()
        return _dashboard("shared")

    monkeypatch.setattr(poc_dashboard, "build_poc_dashboard", _build)
    first = asyncio.create_task(
        poc_dashboard.get_poc_dashboard(data_mode="mock", repository="acme/shop", pull_request_number=3)
    )
    second = asyncio.create_task(
        poc_dashboard.get_poc_dashboard(data_mode="mock", repository="acme/shop", pull_request_number=3)
    )
    await asyncio.sleep(0)
    release.set()
    a, b = await asyncio.gather(first, second)
    assert len(calls) == 1
    assert a is b
    await poc_dashboard.get_poc_dashboard(data_mode="mock", repository="acme/shop", pull_request_number=3)
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_different_pull_requests_build_independently(monkeypatch) -> None:
    started: dict[int, asyncio.Event] = {1: asyncio.Event(), 2: asyncio.Event()}
    release = asyncio.Event()

    async def _build(**kwargs):
        started[kwargs["pull_request_number"]].set()
        await release.wait()
        return _dashboard(f"pr{kwargs['pull_request_number']}")

    monkeypatch.setattr(poc_dashboard, "build_poc_dashboard", _build)
    one = asyncio.create_task(poc_dashboard.get_poc_dashboard(data_mode="mock", pull_request_number=1))
    two = asyncio.create_task(poc_dashboard.get_poc_dashboard(data_mode="mock", pull_request_number=2))
    await asyncio.wait_for(started[1].wait(), timeout=1)
    await asyncio.wait_for(started[2].wait(), timeout=1)
    release.set()
    a, b = await asyncio.gather(one, two)
    assert (a.data_source, b.data_source) == ("pr1", "pr2")


@pytest.mark.asyncio
async def test_failed_build_is_shared_then_a_later_attempt_runs_again(monkeypatch) -> None:
    release = asyncio.Event()
    calls = {"n": 0}

    async def _build(**kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            await release.wait()
            raise RuntimeError("provider down")
        return _dashboard("recovered")

    monkeypatch.setattr(poc_dashboard, "build_poc_dashboard", _build)
    first = asyncio.create_task(poc_dashboard.get_poc_dashboard(data_mode="mock", pull_request_number=4))
    second = asyncio.create_task(poc_dashboard.get_poc_dashboard(data_mode="mock", pull_request_number=4))
    await asyncio.sleep(0)
    release.set()
    results = await asyncio.gather(first, second, return_exceptions=True)
    assert all(isinstance(item, RuntimeError) for item in results)
    assert calls["n"] == 1
    recovered = await poc_dashboard.get_poc_dashboard(data_mode="mock", pull_request_number=4)
    assert recovered.data_source == "recovered"
    assert calls["n"] == 2


@pytest.mark.asyncio
async def test_analysis_does_not_join_a_plain_view(monkeypatch) -> None:
    release = asyncio.Event()
    seen: list[bool] = []

    async def _build(**kwargs):
        seen.append(kwargs["analyse"])
        await release.wait()
        return _dashboard("x")

    monkeypatch.setattr(poc_dashboard, "build_poc_dashboard", _build)
    plain = asyncio.create_task(poc_dashboard.get_poc_dashboard(data_mode="mock", pull_request_number=5))
    forced = asyncio.create_task(
        poc_dashboard.get_poc_dashboard(data_mode="mock", pull_request_number=5, analyse=True)
    )
    await asyncio.sleep(0)
    release.set()
    await asyncio.gather(plain, forced)
    assert sorted(seen) == [False, True]


@pytest.mark.asyncio
async def test_cancelled_caller_does_not_cancel_the_shared_work() -> None:
    flights: SingleFlight[str, str] = SingleFlight()
    release = asyncio.Event()
    runs = {"n": 0}

    async def _work() -> str:
        runs["n"] += 1
        await release.wait()
        return "done"

    first = asyncio.create_task(flights.run("k", _work))
    second = asyncio.create_task(flights.run("k", _work))
    await asyncio.sleep(0)
    first.cancel()
    release.set()
    assert await second == "done"
    assert runs["n"] == 1
    assert flights.in_flight("k") is False


@pytest.mark.asyncio
async def test_analyse_without_a_pull_request_is_rejected() -> None:
    with pytest.raises(poc_dashboard.AnalysisRequestError):
        await poc_dashboard.get_poc_dashboard(data_mode="mock", analyse=True)


def test_route_rejects_analyse_without_a_pull_request() -> None:
    with TestClient(app) as client:
        response = client.get(
            "/api/v1/change-intelligence/poc/dashboard",
            params={"data_mode": "mock", "analyse": "true"},
        )
    assert response.status_code == 422


# --- metadata-first analysis through the real mock builder -------------------


class _CountingPipeline:
    def __init__(self) -> None:
        self.runs: list[int] = []
        self.fail_next: set[int] = set()

    async def run(self, request):
        self.runs.append(request.pull_request_number)
        await asyncio.sleep(0)
        failed = request.pull_request_number in self.fail_next
        self.fail_next.discard(request.pull_request_number)
        return (request, failed)


def _row_for(result) -> PocPullRequest:
    request, failed = result
    scope = PocScopeView(
        semantic=PocSemanticScopeView(
            available=True,
            overall="insufficient_evidence",
            summary="Scope.",
            requirements=[],
            scope_decision={
                "scope_verdict": None if failed else "in_scope",
                "analysis_status": "analysis_failed" if failed else "ok",
                "analysis_failure_reason": "AI provider unavailable: rate limit" if failed else None,
            },
        )
    )
    return PocPullRequest(
        id=f"r:{request.pull_request_number}",
        pull_request_number=request.pull_request_number,
        title=f"PR {request.pull_request_number}",
        repository_name="shopcore/checkout",
        base_revision=request.base_revision,
        head_revision=request.head_revision,
        readiness_status="ready",
        scope=scope,
    )


@pytest.fixture
def counting_pipeline(monkeypatch) -> _CountingPipeline:
    pipeline = _CountingPipeline()
    created = {"n": 0}

    def _create(**_):
        created["n"] += 1
        return pipeline

    monkeypatch.setattr(poc_dashboard, "create_acceptance_pipeline", _create)
    monkeypatch.setattr(poc_dashboard, "build_llm_service", lambda *a, **k: None)
    monkeypatch.setattr(poc_dashboard, "_present", _row_for)
    pipeline.created = created  # type: ignore[attr-defined]
    return pipeline


def _numbers() -> list[int]:
    return sorted(build_checkout_source_records().pull_requests)


def _states(dashboard: PocDashboardResponse) -> dict[int, str | None]:
    return {row.pull_request_number: row.analysis_state for row in dashboard.pull_requests}


@pytest.mark.asyncio
async def test_overview_lists_every_pr_without_analysis(counting_pipeline) -> None:
    numbers = _numbers()
    overview = await poc_dashboard.get_poc_dashboard(data_mode="mock")
    assert [row.pull_request_number for row in overview.pull_requests] == numbers
    assert set(_states(overview).values()) == {"not_analysed"}
    assert counting_pipeline.runs == []
    assert counting_pipeline.created["n"] == 0
    row = overview.pull_requests[0]
    assert row.head_revision
    assert row.files_changed == len(row.files) > 0
    assert row.readiness_status is None
    # Not analysed is not an insufficient-evidence verdict.
    assert row.scope.semantic is None


@pytest.mark.asyncio
async def test_overview_refresh_reloads_metadata_only(counting_pipeline) -> None:
    await poc_dashboard.get_poc_dashboard(data_mode="mock")
    refreshed = await poc_dashboard.get_poc_dashboard(data_mode="mock", refresh=True)
    assert set(_states(refreshed).values()) == {"not_analysed"}
    assert counting_pipeline.runs == []


@pytest.mark.asyncio
async def test_opening_an_unanalysed_pr_does_not_analyse(counting_pipeline) -> None:
    first = _numbers()[0]
    report = await poc_dashboard.get_poc_dashboard(data_mode="mock", pull_request_number=first)
    assert _states(report) == {first: "not_analysed"}
    assert counting_pipeline.runs == []


@pytest.mark.asyncio
async def test_analysing_one_pr_analyses_only_that_pr(counting_pipeline) -> None:
    numbers = _numbers()
    target = numbers[0]
    analysed = await poc_dashboard.get_poc_dashboard(
        data_mode="mock", pull_request_number=target, analyse=True
    )
    assert counting_pipeline.runs == [target]
    assert _states(analysed) == {target: "analysed"}
    assert analysed.pull_requests[0].readiness_status == "ready"

    overview = await poc_dashboard.get_poc_dashboard(data_mode="mock")
    states = _states(overview)
    assert states[target] == "analysed"
    assert all(states[number] == "not_analysed" for number in numbers[1:])
    assert counting_pipeline.runs == [target]


@pytest.mark.asyncio
async def test_opening_an_analysed_pr_reuses_the_stored_result(counting_pipeline) -> None:
    target = _numbers()[1]
    analysed = await poc_dashboard.get_poc_dashboard(
        data_mode="mock", pull_request_number=target, analyse=True
    )
    poc_dashboard._cache.clear()
    report = await poc_dashboard.get_poc_dashboard(data_mode="mock", pull_request_number=target)
    overview = await poc_dashboard.get_poc_dashboard(data_mode="mock")
    assert counting_pipeline.runs == [target]
    assert report.pull_requests[0] == analysed.pull_requests[0]
    assert next(
        row for row in overview.pull_requests if row.pull_request_number == target
    ) == analysed.pull_requests[0]


@pytest.mark.asyncio
async def test_refresh_reanalyses_only_the_selected_pr(counting_pipeline) -> None:
    numbers = _numbers()
    for number in numbers[:2]:
        await poc_dashboard.get_poc_dashboard(
            data_mode="mock", pull_request_number=number, analyse=True
        )
    await poc_dashboard.get_poc_dashboard(
        data_mode="mock", pull_request_number=numbers[1], refresh=True
    )
    assert counting_pipeline.runs == [numbers[0], numbers[1], numbers[1]]


@pytest.mark.asyncio
async def test_concurrent_analysis_of_one_pr_runs_once(counting_pipeline) -> None:
    target = _numbers()[0]
    await asyncio.gather(
        poc_dashboard.get_poc_dashboard(data_mode="mock", pull_request_number=target, analyse=True),
        poc_dashboard.get_poc_dashboard(
            data_mode="mock", pull_request_number=target, repository="shopcore/checkout", analyse=True
        ),
    )
    assert counting_pipeline.runs == [target]


@pytest.mark.asyncio
async def test_new_head_commit_marks_analysis_stale(monkeypatch, counting_pipeline) -> None:
    target = _numbers()[0]
    await poc_dashboard.get_poc_dashboard(data_mode="mock", pull_request_number=target, analyse=True)
    original = build_checkout_source_records()
    old_head = original.pull_requests[target].head_revision

    def _moved():
        records = build_checkout_source_records()
        new_head = f"{old_head}-amended"
        records.revisions[new_head] = dict(records.revisions[old_head])
        records.pull_requests[target].head_revision = new_head
        return records

    monkeypatch.setattr(poc_dashboard, "build_checkout_source_records", _moved)
    overview = await poc_dashboard.get_poc_dashboard(data_mode="mock", refresh=True)
    row = next(item for item in overview.pull_requests if item.pull_request_number == target)
    assert row.analysis_state == "stale"
    assert row.head_revision == f"{old_head}-amended"
    assert row.analysed_head_revision == old_head
    assert row.readiness_status is None
    assert counting_pipeline.runs == [target]

    reanalysed = await poc_dashboard.get_poc_dashboard(
        data_mode="mock", pull_request_number=target, analyse=True
    )
    assert reanalysed.pull_requests[0].analysis_state == "analysed"
    assert reanalysed.pull_requests[0].analysed_head_revision == f"{old_head}-amended"
    assert counting_pipeline.runs == [target, target]


@pytest.mark.asyncio
async def test_failed_analysis_is_shown_and_can_be_retried(counting_pipeline) -> None:
    target = _numbers()[2]
    counting_pipeline.fail_next.add(target)
    failed = await poc_dashboard.get_poc_dashboard(
        data_mode="mock", pull_request_number=target, analyse=True
    )
    assert _states(failed) == {target: "failed"}
    assert failed.latest_refresh_failed is False

    # Viewing a failed PR shows the failure and does not retry on its own.
    poc_dashboard._cache.clear()
    viewed = await poc_dashboard.get_poc_dashboard(data_mode="mock", pull_request_number=target)
    overview = await poc_dashboard.get_poc_dashboard(data_mode="mock")
    assert _states(viewed) == {target: "failed"}
    assert _states(overview)[target] == "failed"
    assert counting_pipeline.runs == [target]

    retried = await poc_dashboard.get_poc_dashboard(
        data_mode="mock", pull_request_number=target, analyse=True
    )
    assert _states(retried) == {target: "analysed"}
    assert counting_pipeline.runs == [target, target]


@pytest.mark.asyncio
async def test_failed_reanalysis_keeps_the_last_good_result(counting_pipeline) -> None:
    target = _numbers()[0]
    good = await poc_dashboard.get_poc_dashboard(
        data_mode="mock", pull_request_number=target, analyse=True
    )
    counting_pipeline.fail_next.add(target)
    after = await poc_dashboard.get_poc_dashboard(
        data_mode="mock", pull_request_number=target, refresh=True
    )
    assert after.latest_refresh_failed is True
    assert after.latest_refresh_failure_reason == "AI provider unavailable: rate limit"
    assert after.showing_cached_result is True
    assert after.pull_requests[0] == good.pull_requests[0]


@pytest.mark.asyncio
async def test_direct_builds_analyse_every_pr_and_store_nothing(counting_pipeline) -> None:
    numbers = _numbers()
    built = await poc_dashboard.build_poc_dashboard(data_mode="mock")
    assert counting_pipeline.runs == numbers
    assert set(_states(built).values()) == {"analysed"}
    overview = await poc_dashboard.get_poc_dashboard(data_mode="mock")
    assert set(_states(overview).values()) == {"not_analysed"}

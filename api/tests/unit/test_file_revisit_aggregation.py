"""Regression: File Revisit aggregation must use full repository counts, not the
display-capped ``files`` drilldown list (Module 3 audit, Fix 1).

All data is synthetic; no SQLite database or GitHub access is used.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.core.config import Settings
from app.schemas.engineering_metrics import (
    EngineeringMetricsResponse,
    FileRevisitRateMetric,
    FileRevisitSample,
)
from app.services.churn_revisit_service import ChurnRevisitService, _MergedPrRecord
from tests.unit import test_organisation_metrics_service as org_helpers
from tests.unit import test_unified_engineering_metrics as unified_helpers

DRILLDOWN_CAP = 100


def _samples(prefix: str, touched: int, revisited: int) -> list[FileRevisitSample]:
    """Repository drilldown exactly as the service emits it: capped at 100."""
    return [
        FileRevisitSample(
            path=f"{prefix}/file_{i:04d}.py",
            canonical_path=f"{prefix}/file_{i:04d}.py",
            revisited=i < revisited,
            touch_count=2 if i < revisited else 1,
        )
        for i in range(touched)
    ][:DRILLDOWN_CAP]


def _revisit(
    prefix: str,
    *,
    touched: int,
    revisited: int,
    complete: bool = True,
) -> FileRevisitRateMetric:
    return FileRevisitRateMetric(
        available=complete,
        value=(revisited / touched) * 100.0 if complete and touched else None,
        unique_files_touched=touched,
        unique_files_revisited=revisited,
        revisit_window_days=30,
        eligible_pr_count=3,
        lookback_pr_count=1,
        sample_complete=complete,
        reason=None if complete else "Incomplete merged-PR or changed-file sample.",
        files=_samples(prefix, touched, revisited),
    )


def _with_revisit(
    metrics: EngineeringMetricsResponse, revisit: FileRevisitRateMetric
) -> EngineeringMetricsResponse:
    return metrics.model_copy(update={"file_revisit_rate": revisit})


# --------------------------------------------------------------------------
# Repository level (unchanged behaviour)
# --------------------------------------------------------------------------


def _record(number: int, merged_at: datetime, paths: list[str]) -> _MergedPrRecord:
    return _MergedPrRecord(
        number=number,
        title=None,
        html_url=None,
        user_login=None,
        merged_at=merged_at,
        draft=False,
        files=[{"filename": p, "status": "modified"} for p in paths],
        files_complete=True,
        files_attempted=True,
    )


def test_repository_level_counts_exceed_cap_and_drilldown_stays_capped(
    settings: Settings,
) -> None:
    base = datetime(2026, 10, 2, tzinfo=timezone.utc)
    paths = [f"src/file_{i:04d}.py" for i in range(150)]
    first = _record(1, base, paths)
    # 60 of the 150 files are modified again 5 days later (within 30-day window).
    second = _record(2, base + timedelta(days=5), paths[:60])
    in_window = [first, second]

    service = ChurnRevisitService(None, settings)
    metric = service._compute_file_revisit(
        in_window=in_window,
        lookback_only=[],
        all_with_files=in_window,
        revisit_window_days=30,
        history_complete=True,
    )

    assert metric.available is True
    assert metric.sample_complete is True
    assert metric.unique_files_touched == 150
    assert metric.unique_files_revisited == 60
    assert metric.value == pytest.approx(40.0)
    assert len(metric.files) == DRILLDOWN_CAP


# --------------------------------------------------------------------------
# Organisation aggregation
# --------------------------------------------------------------------------

ORG = org_helpers.ORG
FE = org_helpers.FE
BE = org_helpers.BE


def _org_service(settings: Settings, metrics_by_repo: dict[str, EngineeringMetricsResponse]):
    repos = [org_helpers._repo(FE, repo_id=1), org_helpers._repo(BE, repo_id=2)]
    return org_helpers._service(
        settings,
        discovery=org_helpers._discovery(repos),
        metrics_by_repo=metrics_by_repo,
    )


@pytest.mark.asyncio
async def test_organisation_aggregates_full_counts_not_capped_files(
    settings: Settings,
) -> None:
    metrics = {
        f"{ORG}/{BE}": _with_revisit(
            org_helpers._metrics(owner=ORG, repo=BE),
            _revisit("be", touched=474, revisited=154),
        ),
        f"{ORG}/{FE}": _with_revisit(
            org_helpers._metrics(owner=ORG, repo=FE),
            _revisit("fe", touched=706, revisited=542),
        ),
    }
    result = await _org_service(settings, metrics).get_organisation_engineering_metrics(
        from_raw="2024-06-01", to_raw="2024-06-30"
    )

    fr = result.file_revisit_rate
    assert fr.available is True
    assert fr.sample_complete is True
    assert fr.unique_files_touched == 1180
    assert fr.unique_files_revisited == 696
    assert fr.value == pytest.approx(696 / 1180 * 100.0)  # 58.98 %, not 49.5 %
    assert len(fr.files) <= DRILLDOWN_CAP
    assert all("::" in f.canonical_path for f in fr.files)


@pytest.mark.asyncio
async def test_organisation_incomplete_repository_keeps_unavailable_semantics(
    settings: Settings,
) -> None:
    metrics = {
        f"{ORG}/{BE}": _with_revisit(
            org_helpers._metrics(owner=ORG, repo=BE),
            _revisit("be", touched=474, revisited=154),
        ),
        f"{ORG}/{FE}": _with_revisit(
            org_helpers._metrics(owner=ORG, repo=FE),
            _revisit("fe", touched=250, revisited=20, complete=False),
        ),
    }
    result = await _org_service(settings, metrics).get_organisation_engineering_metrics(
        from_raw="2024-06-01", to_raw="2024-06-30"
    )

    fr = result.file_revisit_rate
    assert fr.available is False
    assert fr.value is None
    assert fr.sample_complete is False
    # Counts still reflect the full repository populations.
    assert fr.unique_files_touched == 724
    assert fr.unique_files_revisited == 174
    assert len(fr.files) <= DRILLDOWN_CAP


# --------------------------------------------------------------------------
# Unified aggregation (all repositories and single-repository dashboard)
# --------------------------------------------------------------------------

ALPHA = "acme-org/alpha"
GAMMA = "acme-org/gamma"
BETA = "beta-org/beta"

UNIFIED_COUNTS = {
    ALPHA: (474, 154),
    GAMMA: (128, 60),
    BETA: (309, 190),
}


async def _run_unified(
    settings: Settings,
    *,
    incomplete: set[str] | None = None,
    **query,
):
    service, integration, catalogue = unified_helpers._service(settings)
    repos = [
        unified_helpers._repo(ALPHA, accessible_via=["c1"], repo_id=1),
        unified_helpers._repo(GAMMA, accessible_via=["c1"], repo_id=2),
        unified_helpers._repo(BETA, accessible_via=["c2"], repo_id=3),
    ]
    catalogue.get_catalogue = AsyncMock(return_value=unified_helpers._catalogue(repos))
    client = MagicMock()
    client.aclose = AsyncMock()
    integration.build_client_for.side_effect = lambda _id: client
    incomplete = incomplete or set()

    async def fake_metrics(owner, repo, **kwargs):
        full_name = f"{owner}/{repo}"
        touched, revisited = UNIFIED_COUNTS[full_name]
        return _with_revisit(
            unified_helpers._metrics(full_name),
            _revisit(
                full_name,
                touched=touched,
                revisited=revisited,
                complete=full_name not in incomplete,
            ),
        )

    with patch(
        "app.services.unified_engineering_metrics_service.EngineeringMetricsService.get_engineering_metrics",
        new=AsyncMock(side_effect=fake_metrics),
    ):
        return await service.get_unified_engineering_metrics(
            from_raw="2026-10-01", to_raw="2026-11-01", **query
        )


@pytest.mark.asyncio
async def test_unified_all_repositories_sum_counts(settings: Settings) -> None:
    result = await _run_unified(settings)

    fr = result.file_revisit_rate
    touched = sum(t for t, _ in UNIFIED_COUNTS.values())
    revisited = sum(r for _, r in UNIFIED_COUNTS.values())
    assert fr.available is True
    assert fr.unique_files_touched == touched == 911
    assert fr.unique_files_revisited == revisited == 404
    assert fr.value == pytest.approx(revisited / touched * 100.0)
    assert len(fr.files) == DRILLDOWN_CAP


@pytest.mark.asyncio
async def test_unified_organisation_filter_sums_member_repositories(
    settings: Settings,
) -> None:
    result = await _run_unified(settings, organisation="acme-org")

    fr = result.file_revisit_rate
    assert fr.unique_files_touched == 474 + 128
    assert fr.unique_files_revisited == 154 + 60
    assert fr.value == pytest.approx((154 + 60) / (474 + 128) * 100.0)


@pytest.mark.asyncio
async def test_unified_single_repository_matches_repository_level_value(
    settings: Settings,
) -> None:
    """Dashboard single-repo view must equal the repository endpoint (32.49 %)."""
    result = await _run_unified(settings, repository=ALPHA)

    fr = result.file_revisit_rate
    assert fr.available is True
    assert fr.unique_files_touched == 474
    assert fr.unique_files_revisited == 154
    assert fr.value == pytest.approx(154 / 474 * 100.0)  # not 22.0 %
    assert len(fr.files) == DRILLDOWN_CAP


@pytest.mark.asyncio
async def test_unified_incomplete_repository_marks_aggregate_unavailable(
    settings: Settings,
) -> None:
    result = await _run_unified(settings, incomplete={BETA})

    fr = result.file_revisit_rate
    assert fr.available is False
    assert fr.value is None
    assert fr.sample_complete is False
    assert fr.unique_files_touched == 911
    assert fr.unique_files_revisited == 404

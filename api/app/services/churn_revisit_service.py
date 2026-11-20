"""Module 3 Phase 3d / Phase 7.5 — Code Churn and File Revisit Rate.

Live path: GitHubClient PR/detail/files methods.
SQLite path (``analytics_read_from_sqlite``): persisted ``pull_requests`` +
``pull_request_files`` — the same PR-level sources the live formulas use
(not commit-level diffs). Calculation methods are unchanged.
File revisits are path-repeat signals — not bug/rework proof.
"""

from __future__ import annotations

import asyncio
import logging
import statistics
import time
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any

from app.clients.github_client import GitHubClient
from app.core.config import Settings
from app.schemas.engineering_metrics import (
    CodeChurnMetric,
    CodeChurnPrSample,
    FileRevisitRateMetric,
    FileRevisitSample,
)
from app.services.analytics_service import ensure_utc
from app.services.repository_service import map_pull_request_detail, map_pull_request_summary

if TYPE_CHECKING:
    from app.services.analytics_sqlite_provider import AnalyticsSqliteDataProvider

logger = logging.getLogger(__name__)


def normalize_repo_path(path: str | None) -> str | None:
    if path is None:
        return None
    text = str(path).strip().replace("\\", "/")
    while "//" in text:
        text = text.replace("//", "/")
    text = text.lstrip("/")
    return text or None


@dataclass
class _MergedPrRecord:
    number: int
    title: str | None
    html_url: str | None
    user_login: str | None
    merged_at: datetime
    draft: bool
    additions: int | None = None
    deletions: int | None = None
    changed_files: int | None = None
    detail_fetched: bool = False
    size_available: bool = False
    files: list[dict[str, Any]] = field(default_factory=list)
    files_complete: bool = False
    files_attempted: bool = False
    warnings: list[str] = field(default_factory=list)


@dataclass
class ChurnRevisitResult:
    code_churn: CodeChurnMetric
    file_revisit_rate: FileRevisitRateMetric
    requests_used: int
    truncated: bool
    truncation_notes: list[str]
    warnings: list[str]
    discovery_ms: float = 0.0
    pr_detail_ms: float = 0.0
    pr_files_ms: float = 0.0
    closed_pr_list_requests: int = 0
    pr_detail_requests: int = 0
    pr_file_requests: int = 0
    max_observed_file_concurrency: int = 0
    max_observed_detail_concurrency: int = 0


@dataclass(frozen=True, slots=True)
class _FileEnrichTaskResult:
    """Per-PR file enrichment outcome for safe aggregation under concurrency."""

    requests: int
    truncated: bool


@dataclass(frozen=True, slots=True)
class _DetailEnrichTaskResult:
    """Per-PR detail enrichment outcome for safe aggregation under concurrency."""

    requests: int


class _ConcurrencyPeakTracker:
    """Track peak in-flight tasks while a semaphore bounds concurrency."""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self.current = 0
        self.peak = 0

    async def __aenter__(self) -> _ConcurrencyPeakTracker:
        async with self._lock:
            self.current += 1
            if self.current > self.peak:
                self.peak = self.current
        return self

    async def __aexit__(self, *args: object) -> None:
        async with self._lock:
            self.current -= 1


class ChurnRevisitService:
    def __init__(
        self,
        github_client: GitHubClient | None,
        settings: Settings,
        *,
        sqlite_provider: AnalyticsSqliteDataProvider | None = None,
    ) -> None:
        self._github = github_client
        self._settings = settings
        self._sqlite_provider = sqlite_provider
        self._requests_used = 0
        self._closed_pr_list_requests = 0
        self._pr_detail_requests = 0
        self._pr_file_requests = 0

    def _sqlite_enabled(self, owner: str | None = None, repo: str | None = None) -> bool:
        from app.services.analytics_sqlite_cutover import uses_sqlite_for_repository

        if owner is None or repo is None:
            return bool(self._settings.analytics_read_from_sqlite)
        return uses_sqlite_for_repository(self._settings, owner, repo)

    def _ensure_sqlite_provider(self) -> AnalyticsSqliteDataProvider:
        if self._sqlite_provider is None:
            from app.services.analytics_sqlite_provider import AnalyticsSqliteDataProvider

            self._sqlite_provider = AnalyticsSqliteDataProvider(self._settings)
        return self._sqlite_provider

    def _require_github(self) -> GitHubClient:
        if self._github is None:
            raise RuntimeError(
                "GitHubClient is required when analytics_read_from_sqlite is false."
            )
        return self._github

    async def compute(
        self,
        owner: str,
        repo: str,
        *,
        range_from: datetime,
        range_to: datetime,
    ) -> ChurnRevisitResult:
        self._requests_used = 0
        self._closed_pr_list_requests = 0
        self._pr_detail_requests = 0
        self._pr_file_requests = 0
        if self._sqlite_enabled(owner, repo):
            return await self._compute_from_sqlite(
                owner, repo, range_from=range_from, range_to=range_to
            )
        return await self._compute_live(
            owner, repo, range_from=range_from, range_to=range_to
        )

    async def _compute_from_sqlite(
        self,
        owner: str,
        repo: str,
        *,
        range_from: datetime,
        range_to: datetime,
    ) -> ChurnRevisitResult:
        """Phase 7.5 — Code Churn / File Revisit from persisted PR graph only."""
        warnings: list[str] = [
            "Phase 7.5: Code Churn and File Revisit use SQLite-persisted pull "
            "request graph (analytics_read_from_sqlite=true)."
        ]
        truncation_notes: list[str] = []
        revisit_window = self._settings.metrics_revisit_window_days
        lookback_from = ensure_utc(range_from) - timedelta(days=revisit_window)
        discovery_started = time.perf_counter()
        graph = self._ensure_sqlite_provider().collect_churn_revisit_graph(
            owner=owner,
            repo=repo,
            lookback_from=lookback_from,
            range_to=ensure_utc(range_to),
        )
        warnings.extend(graph.notes)
        discovery_ms = (time.perf_counter() - discovery_started) * 1000.0

        records: list[_MergedPrRecord] = []
        for pr in graph.merged_prs:
            merged_at = ensure_utc(pr.merged_at) if pr.merged_at is not None else None
            if merged_at is None:
                continue
            file_rows = graph.files_by_pr_id.get(pr.id, [])
            files = [
                {
                    "filename": row.filename,
                    "status": row.status,
                    "previous_filename": row.previous_filename,
                    "additions": row.additions,
                    "deletions": row.deletions,
                    "changes": row.changes,
                }
                for row in file_rows
            ]
            size_available = pr.additions is not None and pr.deletions is not None
            files_attempted = (
                pr.files_synced_at is not None
                or bool(pr.files_complete)
                or bool(files)
            )
            records.append(
                _MergedPrRecord(
                    number=int(pr.number),
                    title=pr.title,
                    html_url=pr.html_url,
                    user_login=pr.user_login,
                    merged_at=merged_at,
                    draft=bool(pr.draft),
                    additions=pr.additions,
                    deletions=pr.deletions,
                    changed_files=pr.changed_files,
                    detail_fetched=pr.detail_synced_at is not None or size_available,
                    size_available=size_available,
                    files=files,
                    files_complete=bool(pr.files_complete),
                    files_attempted=files_attempted,
                )
            )

        records.sort(key=lambda r: (r.merged_at, r.number))
        in_window = [
            r
            for r in records
            if ensure_utc(range_from) <= r.merged_at < ensure_utc(range_to)
        ]
        lookback_only = [
            r
            for r in records
            if lookback_from <= r.merged_at < ensure_utc(range_from)
        ]
        file_targets = in_window + lookback_only

        # Sync incompleteness maps to live truncation/history flags — no silent complete.
        list_truncated = graph.pr_collection_incomplete or graph.data_missing
        files_truncated = graph.files_incomplete or any(
            (r.files_attempted and not r.files_complete) or not r.files_attempted
            for r in file_targets
        )
        if list_truncated:
            truncation_notes.append(
                "Persisted pull_requests sync is incomplete or missing; "
                "merged PR discovery for churn/revisit may omit eligible PRs."
            )
        if graph.files_incomplete:
            truncation_notes.append(
                "Persisted pull_request_files sync is incomplete; "
                "file revisit history may be incomplete."
            )

        churn_history_complete = not list_truncated
        revisit_history_complete = not list_truncated and not files_truncated

        code_churn = self._compute_code_churn_metric(
            in_window=in_window,
            history_complete=churn_history_complete,
            lookback_incomplete=list_truncated,
        )
        file_revisit = self._compute_file_revisit(
            in_window=in_window,
            lookback_only=lookback_only,
            all_with_files=file_targets,
            revisit_window_days=revisit_window,
            history_complete=revisit_history_complete,
        )

        return ChurnRevisitResult(
            code_churn=code_churn,
            file_revisit_rate=file_revisit,
            requests_used=0,
            truncated=bool(truncation_notes),
            truncation_notes=truncation_notes,
            warnings=warnings,
            discovery_ms=discovery_ms,
            pr_detail_ms=0.0,
            pr_files_ms=0.0,
            closed_pr_list_requests=0,
            pr_detail_requests=0,
            pr_file_requests=0,
            max_observed_file_concurrency=0,
            max_observed_detail_concurrency=0,
        )

    async def _compute_live(
        self,
        owner: str,
        repo: str,
        *,
        range_from: datetime,
        range_to: datetime,
    ) -> ChurnRevisitResult:
        warnings: list[str] = []
        truncation_notes: list[str] = []
        truncated = False
        discovery_ms = 0.0
        pr_detail_ms = 0.0
        pr_files_ms = 0.0

        revisit_window = self._settings.metrics_revisit_window_days
        lookback_from = ensure_utc(range_from) - timedelta(days=revisit_window)

        discovery_started = time.perf_counter()
        closed, list_truncated, list_notes = await self._list_closed_prs(owner, repo)
        if list_truncated:
            truncated = True
            truncation_notes.extend(list_notes)

        # Deduplicate by number; keep newest list order.
        by_number: dict[int, dict[str, Any]] = {}
        for payload in closed:
            summary = map_pull_request_summary(payload)
            by_number[summary.number] = payload

        records: list[_MergedPrRecord] = []
        for number, payload in sorted(by_number.items()):
            summary = map_pull_request_summary(payload)
            if summary.merged_at is None:
                continue
            merged_at = ensure_utc(summary.merged_at)
            if merged_at < lookback_from or merged_at >= ensure_utc(range_to):
                continue
            if summary.draft:
                # Draft merged PRs are rare; exclude from churn/revisit samples.
                continue
            records.append(
                _MergedPrRecord(
                    number=summary.number,
                    title=summary.title,
                    html_url=summary.html_url,
                    user_login=summary.user_login,
                    merged_at=merged_at,
                    draft=summary.draft,
                )
            )

        records.sort(key=lambda r: (r.merged_at, r.number))
        max_prs = self._settings.metrics_churn_max_prs

        in_window_all = [
            r
            for r in records
            if ensure_utc(range_from) <= r.merged_at < ensure_utc(range_to)
        ]
        lookback_all = [
            r
            for r in records
            if lookback_from <= r.merged_at < ensure_utc(range_from)
        ]

        # P3: prefer keeping every in-window PR; only cap older lookback under budget.
        in_window_capped = False
        lookback_capped = False
        if len(in_window_all) > max_prs:
            truncated = True
            in_window_capped = True
            truncation_notes.append(
                f"In-window merged PR sample capped at {max_prs}; "
                "some reporting-window PRs were omitted."
            )
            in_window = in_window_all[-max_prs:]
            lookback_only: list[_MergedPrRecord] = []
            lookback_capped = True
        else:
            in_window = list(in_window_all)
            lookback_budget = max_prs - len(in_window)
            if len(lookback_all) > lookback_budget:
                truncated = True
                lookback_capped = True
                truncation_notes.append(
                    f"Historical lookback merged PRs capped "
                    f"({lookback_budget} of {len(lookback_all)} kept under max_prs={max_prs})."
                )
                lookback_only = lookback_all[-lookback_budget:] if lookback_budget > 0 else []
            else:
                lookback_only = list(lookback_all)

        discovery_ms = (time.perf_counter() - discovery_started) * 1000.0

        # Code Churn needs PR detail (additions/deletions) for in-window PRs only.
        # File Revisit needs file lists for in-window + lookback; lookback-only PRs do
        # not require get_pull_request detail fetches.
        # Detail phase must complete before file enrichment (phases do not overlap).
        detail_started = time.perf_counter()
        max_observed_detail_concurrency = await self._enrich_details(
            owner, repo, in_window
        )
        pr_detail_ms = (time.perf_counter() - detail_started) * 1000.0
        detail_budget_hit = any(
            "request budget" in w.lower() for r in in_window for w in r.warnings
        )
        # Prefer in-window PRs for file enrichment; append lookback afterward so
        # reporting-window paths are not crowded out by historical lookback under caps.
        file_targets = (in_window + lookback_only)[
            : self._settings.metrics_revisit_max_file_prs
        ]
        files_enrichment_capped = False
        if len(lookback_only) + len(in_window) > self._settings.metrics_revisit_max_file_prs:
            truncated = True
            files_enrichment_capped = True
            truncation_notes.append(
                "PR file enrichment capped; file revisit history may be incomplete."
            )
        files_started = time.perf_counter()
        files_truncated, max_observed_file_concurrency = await self._enrich_files(
            owner, repo, file_targets
        )
        # P4: selectively fetch one extra file page for truncated PRs within a small budget.
        if files_truncated:
            still_truncated = await self._selective_extra_file_page(owner, repo, file_targets)
            files_truncated = still_truncated
        pr_files_ms = (time.perf_counter() - files_started) * 1000.0
        if files_truncated:
            truncated = True
            truncation_notes.append(
                "One or more PR file lists were truncated by page bounds."
            )

        # P3: Code Churn completeness = in-window identification + size measurement.
        # Lookback caps warn but do not by themselves invalidate churn.
        churn_history_complete = (
            not list_truncated and not in_window_capped and not detail_budget_hit
        )
        # P4: File Revisit still requires lookback + complete file pages.
        revisit_history_complete = (
            not list_truncated
            and not in_window_capped
            and not lookback_capped
            and not files_enrichment_capped
            and not files_truncated
            and not detail_budget_hit
        )

        code_churn = self._compute_code_churn_metric(
            in_window=in_window,
            history_complete=churn_history_complete,
            lookback_incomplete=lookback_capped or list_truncated,
        )

        file_revisit = self._compute_file_revisit(
            in_window=in_window,
            lookback_only=lookback_only,
            all_with_files=file_targets,
            revisit_window_days=revisit_window,
            history_complete=revisit_history_complete,
        )

        # Truncation notes stay on truncation_notes / metric warnings — not duplicated
        # as undifferentiated repository warnings.
        return ChurnRevisitResult(
            code_churn=code_churn,
            file_revisit_rate=file_revisit,
            requests_used=self._requests_used,
            truncated=truncated,
            truncation_notes=truncation_notes,
            warnings=warnings,
            discovery_ms=discovery_ms,
            pr_detail_ms=pr_detail_ms,
            pr_files_ms=pr_files_ms,
            closed_pr_list_requests=self._closed_pr_list_requests,
            pr_detail_requests=self._pr_detail_requests,
            pr_file_requests=self._pr_file_requests,
            max_observed_file_concurrency=max_observed_file_concurrency,
            max_observed_detail_concurrency=max_observed_detail_concurrency,
        )

    async def _list_closed_prs(
        self, owner: str, repo: str
    ) -> tuple[list[dict[str, Any]], bool, list[str]]:
        collected: list[dict[str, Any]] = []
        truncated = False
        notes: list[str] = []
        max_pages = self._settings.metrics_churn_max_closed_pages
        per_page = self._settings.metrics_churn_closed_per_page
        for page in range(1, max_pages + 1):
            self._requests_used += 1
            self._closed_pr_list_requests += 1
            batch, has_next = await self._require_github().list_pull_requests(
                owner,
                repo,
                state="closed",
                page=page,
                per_page=per_page,
                sort="updated",
                direction="desc",
            )
            collected.extend(batch)
            if not has_next:
                break
            if page == max_pages:
                truncated = True
                notes.append(
                    f"Closed PR pagination capped at {max_pages} page(s)."
                )
        return collected, truncated, notes

    async def _enrich_details(
        self, owner: str, repo: str, records: list[_MergedPrRecord]
    ) -> int:
        """Fetch PR details with bounded concurrency across in-window PRs.

        Returns ``max_observed_detail_concurrency``. Detail budget is applied in
        original record order before concurrent awaits begin. File enrichment must
        not start until this method returns.
        """
        budget = self._settings.metrics_churn_max_detail_fetches
        to_fetch: list[_MergedPrRecord] = []
        for record in records:
            if record.detail_fetched:
                continue
            if len(to_fetch) >= budget:
                record.warnings.append("PR detail fetch skipped due to request budget.")
                continue
            to_fetch.append(record)

        if not to_fetch:
            return 0

        # Warm the shared request-scoped HTTP client before concurrent awaits.
        self._require_github().ensure_http_ready()

        semaphore = asyncio.Semaphore(3)
        peak = _ConcurrencyPeakTracker()
        results = await asyncio.gather(
            *[
                self._enrich_one_pr_detail(owner, repo, record, semaphore, peak)
                for record in to_fetch
            ]
        )

        for result in results:
            self._requests_used += result.requests
            self._pr_detail_requests += result.requests
        return peak.peak

    async def _enrich_one_pr_detail(
        self,
        owner: str,
        repo: str,
        record: _MergedPrRecord,
        semaphore: asyncio.Semaphore,
        peak: _ConcurrencyPeakTracker,
    ) -> _DetailEnrichTaskResult:
        """Retrieve detail for a single PR. Mutations stay on ``record`` only."""
        if record.detail_fetched:
            return _DetailEnrichTaskResult(requests=0)

        async with semaphore:
            async with peak:
                try:
                    payload = await self._require_github().get_pull_request(
                        owner, repo, record.number
                    )
                    detail = map_pull_request_detail(payload)
                    record.detail_fetched = True
                    record.additions = detail.additions
                    record.deletions = detail.deletions
                    record.changed_files = detail.changed_files
                    record.draft = bool(detail.draft)
                    if detail.additions is None or detail.deletions is None:
                        record.size_available = False
                        record.warnings.append(
                            "Missing additions and/or deletions on PR detail."
                        )
                    else:
                        record.size_available = True
                except Exception as exc:  # noqa: BLE001
                    record.warnings.append(
                        f"PR detail unavailable ({exc.__class__.__name__})."
                    )
                    logger.info(
                        "PR detail fetch failed number=%s error=%s",
                        record.number,
                        exc.__class__.__name__,
                    )
                return _DetailEnrichTaskResult(requests=1)

    async def _enrich_files(
        self, owner: str, repo: str, records: list[_MergedPrRecord]
    ) -> tuple[bool, int]:
        """Fetch PR files with bounded concurrency across PRs (pages stay sequential).

        Returns ``(truncated_any, max_observed_file_concurrency)``.
        """
        if not records:
            return False, 0

        # Warm the shared request-scoped HTTP client before concurrent awaits.
        self._require_github().ensure_http_ready()

        semaphore = asyncio.Semaphore(3)
        peak = _ConcurrencyPeakTracker()
        results = await asyncio.gather(
            *[
                self._enrich_one_pr_files(owner, repo, record, semaphore, peak)
                for record in records
            ]
        )

        truncated_any = False
        for result in results:
            self._requests_used += result.requests
            self._pr_file_requests += result.requests
            if result.truncated:
                truncated_any = True
        return truncated_any, peak.peak

    async def _enrich_one_pr_files(
        self,
        owner: str,
        repo: str,
        record: _MergedPrRecord,
        semaphore: asyncio.Semaphore,
        peak: _ConcurrencyPeakTracker,
    ) -> _FileEnrichTaskResult:
        """Retrieve file pages for a single PR. Mutations stay on ``record`` only."""
        if record.files_attempted:
            return _FileEnrichTaskResult(requests=0, truncated=False)

        max_pages = self._settings.metrics_revisit_max_file_pages_per_pr
        per_page = self._settings.metrics_files_per_page
        requests = 0
        truncated = False

        async with semaphore:
            async with peak:
                record.files_attempted = True
                files: list[dict[str, Any]] = []
                complete = True
                # Pagination within one PR remains strictly sequential.
                for page in range(1, max_pages + 1):
                    requests += 1
                    try:
                        batch, has_next = await self._require_github().list_pull_request_files(
                            owner,
                            repo,
                            record.number,
                            page=page,
                            per_page=per_page,
                        )
                    except Exception as exc:  # noqa: BLE001
                        complete = False
                        truncated = True
                        record.warnings.append(
                            f"PR files unavailable ({exc.__class__.__name__})."
                        )
                        logger.info(
                            "PR files fetch failed number=%s error=%s",
                            record.number,
                            exc.__class__.__name__,
                        )
                        break
                    files.extend(batch)
                    if not has_next:
                        break
                    if page == max_pages:
                        complete = False
                        truncated = True
                        record.warnings.append(
                            f"PR files pagination capped at {max_pages} page(s)."
                        )
                record.files = files
                record.files_complete = complete

        return _FileEnrichTaskResult(requests=requests, truncated=truncated)

    async def _selective_extra_file_page(
        self,
        owner: str,
        repo: str,
        records: list[_MergedPrRecord],
        *,
        max_extra_requests: int = 3,
    ) -> bool:
        """Fetch one additional file page for truncated PRs only (bounded extras)."""
        still_truncated = False
        extras_used = 0
        per_page = self._settings.metrics_files_per_page
        base_pages = self._settings.metrics_revisit_max_file_pages_per_pr
        next_page = base_pages + 1
        for record in records:
            if record.files_complete:
                continue
            if not any("pagination capped" in w.lower() for w in record.warnings):
                still_truncated = True
                continue
            if extras_used >= max_extra_requests:
                still_truncated = True
                continue
            self._requests_used += 1
            self._pr_file_requests += 1
            extras_used += 1
            try:
                batch, has_next = await self._require_github().list_pull_request_files(
                    owner,
                    repo,
                    record.number,
                    page=next_page,
                    per_page=per_page,
                )
            except Exception as exc:  # noqa: BLE001
                still_truncated = True
                record.warnings.append(
                    f"Selective extra file page unavailable ({exc.__class__.__name__})."
                )
                continue
            record.files.extend(batch)
            # Drop the previous page-cap warning; re-evaluate completeness.
            record.warnings = [
                w for w in record.warnings if "pagination capped" not in w.lower()
            ]
            if has_next:
                still_truncated = True
                record.files_complete = False
                record.warnings.append(
                    f"PR files still truncated after selective page {next_page}."
                )
            else:
                record.files_complete = True
        return still_truncated

    def _compute_code_churn_metric(
        self,
        *,
        in_window: list[_MergedPrRecord],
        history_complete: bool,
        lookback_incomplete: bool = False,
    ) -> CodeChurnMetric:
        warnings: list[str] = []
        if lookback_incomplete:
            warnings.append(
                "Historical lookback for merged PRs was incomplete; Code Churn uses "
                "eligible in-window PRs only and may miss context outside the reporting period."
            )
        samples: list[CodeChurnPrSample] = []
        churn_values: list[float] = []
        total_additions = 0.0
        total_deletions = 0.0
        measured = 0
        missing = 0

        for record in sorted(in_window, key=lambda r: (-r.merged_at.timestamp(), -r.number)):
            size_ok = (
                record.size_available
                and record.additions is not None
                and record.deletions is not None
            )
            churn = (
                int(record.additions) + int(record.deletions) if size_ok else None
            )
            if size_ok and churn is not None:
                measured += 1
                total_additions += float(record.additions or 0)
                total_deletions += float(record.deletions or 0)
                churn_values.append(float(churn))
            else:
                missing += 1
                warnings.append(
                    f"PR #{record.number} missing size data; not treated as zero churn."
                )
            samples.append(
                CodeChurnPrSample(
                    number=record.number,
                    title=record.title,
                    html_url=record.html_url,
                    user_login=record.user_login,
                    merged_at=record.merged_at,
                    additions=record.additions,
                    deletions=record.deletions,
                    changed_files=record.changed_files,
                    churn=churn,
                    size_available=bool(size_ok),
                    warnings=[
                        w
                        for w in record.warnings
                        if "file" not in w.lower()  # file issues belong to File Revisit
                    ],
                )
            )

        eligible = len(in_window)
        sample_complete = history_complete and missing == 0

        if not history_complete:
            # Preserve measured aggregates for transparency (same pattern as the
            # missing-size branch). available/value stay false/null — the sample
            # is not a complete in-window identification.
            partial_total = (
                total_additions + total_deletions if measured > 0 else None
            )
            if missing == 0:
                reason = (
                    "Incomplete in-window merged PR identification prevented a "
                    "complete Code Churn sample."
                )
                warning = (
                    "Code Churn unavailable because eligible in-window merged PRs "
                    "could not be fully identified under discovery caps."
                )
            else:
                reason = (
                    "Incomplete in-window merged PR identification or size retrieval "
                    "prevented a complete Code Churn sample."
                )
                warning = (
                    "Code Churn unavailable because eligible in-window merged PRs "
                    "could not be fully identified or measured."
                )
            return CodeChurnMetric(
                available=False,
                value=None,
                total_churn=partial_total,
                total_additions=total_additions if measured > 0 else None,
                total_deletions=total_deletions if measured > 0 else None,
                average_churn_per_pr=(
                    float(statistics.fmean(churn_values)) if churn_values else None
                ),
                median_churn_per_pr=(
                    float(statistics.median(churn_values)) if churn_values else None
                ),
                eligible_pr_count=eligible,
                measured_pr_count=measured,
                missing_size_pr_count=missing,
                warnings=warnings + [warning],
                sample_complete=False,
                reason=reason,
                pull_requests=samples,
            )

        if eligible == 0:
            return CodeChurnMetric(
                available=True,
                value=0.0,
                total_churn=0.0,
                total_additions=0.0,
                total_deletions=0.0,
                average_churn_per_pr=None,
                median_churn_per_pr=None,
                eligible_pr_count=0,
                measured_pr_count=0,
                missing_size_pr_count=0,
                warnings=warnings,
                sample_complete=True,
                reason=None,
                pull_requests=[],
            )

        if missing > 0:
            # Partial totals from measured PRs only — not presented as complete.
            total = total_additions + total_deletions if measured else None
            return CodeChurnMetric(
                available=False,
                value=None,
                total_churn=total,
                total_additions=total_additions if measured else None,
                total_deletions=total_deletions if measured else None,
                average_churn_per_pr=(
                    float(statistics.fmean(churn_values)) if churn_values else None
                ),
                median_churn_per_pr=(
                    float(statistics.median(churn_values)) if churn_values else None
                ),
                eligible_pr_count=eligible,
                measured_pr_count=measured,
                missing_size_pr_count=missing,
                warnings=warnings
                + [
                    "Aggregate Code Churn is incomplete because some eligible PRs "
                    "lack additions/deletions; partial sums are not a complete measurement."
                ],
                sample_complete=False,
                reason=(
                    f"{missing} of {eligible} eligible merged PRs lack size data."
                ),
                pull_requests=samples,
            )

        total_churn = total_additions + total_deletions
        return CodeChurnMetric(
            available=True,
            value=total_churn,
            total_churn=total_churn,
            total_additions=total_additions,
            total_deletions=total_deletions,
            average_churn_per_pr=float(statistics.fmean(churn_values)),
            median_churn_per_pr=float(statistics.median(churn_values)),
            eligible_pr_count=eligible,
            measured_pr_count=measured,
            missing_size_pr_count=0,
            warnings=warnings,
            sample_complete=sample_complete,
            reason=None,
            pull_requests=samples,
        )

    def _compute_file_revisit(
        self,
        *,
        in_window: list[_MergedPrRecord],
        lookback_only: list[_MergedPrRecord],
        all_with_files: list[_MergedPrRecord],
        revisit_window_days: int,
        history_complete: bool,
    ) -> FileRevisitRateMetric:
        warnings: list[str] = [
            "File revisits are repeated path modifications across merged PRs — "
            "not a bug rate or definitive rework percentage."
        ]
        if not history_complete:
            warnings.append(
                "File Revisit sample is incomplete due to lookback and/or changed-file "
                "retrieval limits; missing file data is not treated as non-revisits."
            )
        window_seconds = revisit_window_days * 86400.0

        # Build alias map from renames across all file-enriched PRs (oldest first).
        # canonical_root[path] -> stable identity key (earliest known path in chain).
        parent: dict[str, str] = {}

        def find(path: str) -> str:
            root = path
            seen: set[str] = set()
            while root in parent and parent[root] != root and root not in seen:
                seen.add(root)
                root = parent[root]
            return root

        def union(a: str, b: str) -> None:
            ra, rb = find(a), find(b)
            if ra == rb:
                return
            # Prefer lexicographically smaller as root for stability.
            if ra < rb:
                parent[rb] = ra
                parent.setdefault(ra, ra)
            else:
                parent[ra] = rb
                parent.setdefault(rb, rb)

        # Collect raw path touches first; resolve rename unions afterward so
        # earlier paths merge into the same canonical identity.
        raw_touches: list[tuple[str, int, datetime]] = []
        ambiguous_renames = 0
        files_incomplete = False

        by_number = {r.number: r for r in all_with_files}
        ordered = sorted(by_number.values(), key=lambda r: (r.merged_at, r.number))

        for record in ordered:
            if not record.files_attempted:
                files_incomplete = True
                continue
            if not record.files_complete:
                files_incomplete = True
            seen_paths_in_pr: set[str] = set()
            for raw in record.files:
                filename = normalize_repo_path(raw.get("filename"))
                if not filename:
                    continue
                status = str(raw.get("status") or "").lower()
                previous = normalize_repo_path(raw.get("previous_filename"))
                if status == "renamed" and previous:
                    union(previous, filename)
                elif status == "renamed" and not previous:
                    ambiguous_renames += 1
                    warnings.append(
                        f"PR #{record.number} rename for {filename} lacks previous_filename; "
                        "identity may be incomplete."
                    )
                parent.setdefault(filename, filename)
                if filename in seen_paths_in_pr:
                    continue
                seen_paths_in_pr.add(filename)
                # Binary / no inventing: still count path; do not invent line churn here.
                raw_touches.append((filename, record.number, record.merged_at))

        touches: dict[str, list[tuple[int, datetime, str]]] = defaultdict(list)
        seen_identity_pr: set[tuple[str, int]] = set()
        for filename, number, merged_at in raw_touches:
            identity = find(filename)
            parent.setdefault(identity, identity)
            key = (identity, number)
            if key in seen_identity_pr:
                continue
            seen_identity_pr.add(key)
            touches[identity].append((number, merged_at, filename))

        # Files touched by in-window PRs (denominator candidates).
        in_window_numbers = {r.number for r in in_window}
        identities_in_window: set[str] = set()
        for identity, events in touches.items():
            if any(num in in_window_numbers for num, _, _ in events):
                identities_in_window.add(identity)

        revisited: set[str] = set()
        samples: list[FileRevisitSample] = []

        for identity in sorted(identities_in_window):
            events = sorted(touches[identity], key=lambda e: (e[1], e[0]))
            # Deduplicate same PR
            deduped: list[tuple[int, datetime, str]] = []
            seen_prs: set[int] = set()
            for num, merged_at, path in events:
                if num in seen_prs:
                    continue
                seen_prs.add(num)
                deduped.append((num, merged_at, path))

            is_rev = False
            first_at: datetime | None = None
            revisit_at: datetime | None = None
            days_between: float | None = None
            for i in range(len(deduped)):
                for j in range(i + 1, len(deduped)):
                    earlier = deduped[i]
                    later = deduped[j]
                    if later[1] <= earlier[1]:
                        continue
                    delta = (later[1] - earlier[1]).total_seconds()
                    if 0 < delta <= window_seconds:
                        # Qualifying revisit: later merge within window of earlier.
                        # Require relevance to reporting window (either PR in window).
                        if earlier[0] in in_window_numbers or later[0] in in_window_numbers:
                            is_rev = True
                            first_at = earlier[1]
                            revisit_at = later[1]
                            days_between = delta / 86400.0
                            break
                if is_rev:
                    break

            if is_rev:
                revisited.add(identity)

            aliases = sorted(
                {
                    p
                    for p, root in ((path, find(path)) for path in parent)
                    if root == identity and path != identity
                }
            )
            display = deduped[-1][2] if deduped else identity
            samples.append(
                FileRevisitSample(
                    path=display,
                    canonical_path=identity,
                    revisited=is_rev,
                    touch_count=len(deduped),
                    pr_numbers=[n for n, _, _ in deduped],
                    first_merged_at=first_at or (deduped[0][1] if deduped else None),
                    revisit_merged_at=revisit_at,
                    days_between=days_between,
                    rename_aliases=aliases,
                )
            )

        if ambiguous_renames:
            files_incomplete = True
        sample_complete = history_complete and not files_incomplete

        unique_touched = len(identities_in_window)
        unique_revisited = len(revisited)

        if not sample_complete:
            return FileRevisitRateMetric(
                available=False,
                value=None,
                unique_files_touched=unique_touched,
                unique_files_revisited=unique_revisited,
                revisit_window_days=revisit_window_days,
                eligible_pr_count=len(in_window),
                lookback_pr_count=len(lookback_only),
                warnings=warnings
                + [
                    "File Revisit Rate unavailable because PR/file history is incomplete; "
                    "missing file pages are not treated as non-revisits."
                ],
                sample_complete=False,
                reason="Incomplete merged-PR or changed-file sample.",
                files=samples[:100],
            )

        if unique_touched == 0:
            return FileRevisitRateMetric(
                available=True,
                value=0.0,
                unique_files_touched=0,
                unique_files_revisited=0,
                revisit_window_days=revisit_window_days,
                eligible_pr_count=len(in_window),
                lookback_pr_count=len(lookback_only),
                warnings=warnings,
                sample_complete=True,
                reason=None,
                files=[],
            )

        rate = (unique_revisited / unique_touched) * 100.0
        return FileRevisitRateMetric(
            available=True,
            value=rate,
            unique_files_touched=unique_touched,
            unique_files_revisited=unique_revisited,
            revisit_window_days=revisit_window_days,
            eligible_pr_count=len(in_window),
            lookback_pr_count=len(lookback_only),
            warnings=warnings,
            sample_complete=True,
            reason=None,
            files=samples[:100],
        )

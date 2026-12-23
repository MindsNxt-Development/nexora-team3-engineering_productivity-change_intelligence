"""Build the Change Intelligence POC screen from the acceptance pipeline.

The screen lists pull requests (mock Shopcore fixtures or live hybrid GitHub)
and copies Modules 1–12 output. It does not score risk, decide readiness, or
invent task links.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime

from app.change_intelligence.providers.data_mode import (
    CiDataMode,
    create_providers_for_data_mode,
    data_source_label,
    describe_data_mode,
    resolve_ci_data_mode,
)
from app.change_intelligence.providers.e2e_checkout_fixture import (
    CheckoutSourceRecords,
    build_checkout_source_records,
    pull_request_id_for,
)
from app.change_intelligence.providers.github_live_mapping import (
    normalize_full_name,
    pull_request_id_for as live_pull_request_id_for,
    repository_id_for,
)
from app.change_intelligence.providers.hybrid_runtime import (
    require_hybrid_github_client,
    require_hybrid_repository,
)
from app.change_intelligence.analysis.scope_assessment_utils import (
    _baseline_item_eligible,
    _package_baseline_establishes_behaviour,
)
from app.change_intelligence.analysis.scope_decision import (
    fulfilment_counters,
    fulfilment_rollup,
)
from app.change_intelligence.analysis.semantic_scope import derive_semantic_file_scope_groups
from app.change_intelligence.schemas.context import PullRequestBundle, PullRequestContext
from app.change_intelligence.schemas.impact import ImpactAnalysisStatus, ImpactCoverageGapKind
from app.change_intelligence.schemas.poc_dashboard import (
    PocChangedSymbol,
    PocCheckView,
    PocDashboardResponse,
    PocDashboardSelection,
    PocDataSourceProvenance,
    PocDependencyEdge,
    PocFileChange,
    PocFileScope,
    PocImpactGap,
    PocImpactView,
    PocModelExplanations,
    PocModelItem,
    PocModelModule,
    PocPullRequest,
    PocReadinessItem,
    PocReadinessView,
    PocReportFact,
    PocReportSection,
    PocRequirementMatch,
    PocRiskDimension,
    PocRiskView,
    PocScopeView,
    PocSemanticEvidenceItemView,
    PocSemanticRequirementView,
    PocSemanticScopeView,
    PocStageNote,
    PocTaskView,
    PocTestView,
    PocUnresolvedDependency,
    PocValidationView,
)
from app.change_intelligence.schemas.repository_impact import TraversalCompleteness
from app.change_intelligence.services.acceptance_pipeline import (
    AcceptancePipelineRequest,
    AcceptancePipelineResult,
    create_acceptance_pipeline,
)
from app.change_intelligence.services.single_flight import SingleFlight
from app.clients.github_client import GitHubClient
from app.core.config import Settings, get_settings
from app.llm.factory import build_llm_service

_MODULE_TITLES = {
    "task_understanding": "Task understanding (Module 4)",
    "code_change": "Code change analysis (Module 5)",
    "scope": "Scope validation (Module 6)",
    "test_recommendations": "Test recommendations (Module 9)",
}

_HIERARCHY_NOTES = [
    "Organisation, team, and employee come from Team 1 records; project and task come from Team 2 records.",
    "The team shown is the Team 1 team of the task assignee. A pull request without an explicit task mapping has no organisation, team, project, or employee.",
    "Each pull request is analysed at its own head revision against the recorded merge base.",
    "Scope, impact, risk, tests, validation, and readiness are copied from Modules 1–12. They are not calculated in the API view.",
]

_MOCK_EVIDENCE_LIMITATIONS = [
    "Team 1 (organisation / team / employee) uses deterministic mock fixtures.",
    "Team 2 (project / task) uses deterministic mock fixtures.",
    "GitHub pull requests, repository snapshots, and Checks use Shopcore mock fixtures.",
    "Historical reliability and validation-record fixtures are mock-backed.",
]

_HYBRID_EVIDENCE_LIMITATIONS = [
    "Team 1 (organisation / team / employee) remains mock-backed.",
    "Team 2 (project / task) remains mock-backed; PR→task links use an explicit task id, then the configured map as a fallback.",
    "GitHub pull requests, repository snapshots (Contents/Trees), and Checks are live.",
    "Historical reliability and some validation-record fixtures may remain mock.",
    "Live GitHub actors are never treated as Team 1 employees.",
    "Closed pull requests that were not merged are excluded from the hybrid dashboard. "
    "Open pull requests are analysed normally. Merged pull requests are listed with an "
    "explicit Merged status without running active readiness analysis.",
]

_MERGED_PR_LIMITATION = (
    "Merged pull request — listed for visibility only. Active Modules 1–12 readiness "
    "analysis was not run; readiness is not an active merge decision."
)

_EMPTY_ELIGIBLE_PRS_MESSAGE = (
    "No open or merged pull requests are available for this hybrid repository. "
    "Closed, unmerged pull requests are excluded from the dashboard."
)

logger = logging.getLogger(__name__)

_MAX_REPOSITORY_LIST_PAGES = 10
_REPOSITORY_LIST_PER_PAGE = 100

# Mode-aware cache so mock and hybrid results do not overwrite each other when
# concurrent UI requests select different data modes.
_cache: dict[tuple[object, ...], PocDashboardResponse] = {}
_dashboard_flights: SingleFlight[tuple[object, ...], PocDashboardResponse] = SingleFlight()

# Stored analysis, keyed by pull request revision and analysis settings, shared by
# the repository overview and the single-PR report. The overview never analyses;
# a named pull request is analysed only on an explicit request.
_analysis_rows: dict[tuple[object, ...], PocPullRequest] = {}
# The latest failed attempt per revision. A later success removes it.
_analysis_failures: dict[tuple[object, ...], PocPullRequest] = {}
# Per pull request (any revision): the last successful analysis key, head, and run time.
# A different current key means the stored analysis is stale.
_latest_analysis: dict[tuple[object, ...], tuple[tuple[object, ...], str | None, datetime | None]] = {}
_analysis_flights: SingleFlight[tuple[object, ...], PocPullRequest] = SingleFlight()
# Bumped whenever stored analysis changes so in-flight views do not cache stale state.
_cache_generation = 0


def _normalized_pr_state(pull_request: PullRequestContext) -> str:
    return (pull_request.state or "").strip().lower()


def is_merged_pull_request(pull_request: PullRequestContext) -> bool:
    """GitHub marks merges as state=closed with merged_at set (or state=merged)."""
    state = _normalized_pr_state(pull_request)
    if state == "merged":
        return True
    return state == "closed" and pull_request.merged_at is not None


def is_open_pull_request(pull_request: PullRequestContext) -> bool:
    return _normalized_pr_state(pull_request) == "open"


def is_closed_unmerged_pull_request(pull_request: PullRequestContext) -> bool:
    return _normalized_pr_state(pull_request) == "closed" and pull_request.merged_at is None


def is_hybrid_dashboard_eligible(pull_request: PullRequestContext) -> bool:
    """Open and merged PRs are eligible; closed-without-merge are not."""
    return is_open_pull_request(pull_request) or is_merged_pull_request(pull_request)


def hybrid_dashboard_display_state(pull_request: PullRequestContext) -> str:
    if is_merged_pull_request(pull_request):
        return "merged"
    if is_open_pull_request(pull_request):
        return "open"
    return _normalized_pr_state(pull_request) or "unknown"


def _cache_tuple(
    mode: CiDataMode,
    repository: str | None,
    pull_request_number: int | None,
    task_id: str | None = None,
) -> tuple[object, ...]:
    return (mode, repository or "", pull_request_number or 0, task_id or "")


class AnalysisRequestError(ValueError):
    """An analysis was requested without naming the pull request to analyse."""


async def get_poc_dashboard(
    *,
    refresh: bool = False,
    repository: str | None = None,
    pull_request_number: int | None = None,
    data_mode: CiDataMode | None = None,
    task_id: str | None = None,
    analyse: bool = False,
) -> PocDashboardResponse:
    """Metadata-first dashboard.

    Listing a repository (and opening a PR) only reads PR metadata and any
    stored analysis; it never runs Modules 1–12. Analysis runs only for one
    named pull request, when ``analyse`` is set or ``refresh`` is set with a
    pull request. ``refresh`` without a pull request reloads metadata only.
    """
    if analyse and pull_request_number is None:
        raise AnalysisRequestError("Choose a pull request to analyse.")
    run_analysis = pull_request_number is not None and (analyse or refresh)
    mode = data_mode or resolve_ci_data_mode(get_settings())
    key = _cache_tuple(mode, repository, pull_request_number, task_id)
    if not refresh and not run_analysis and key in _cache:
        return _cache[key]

    async def _load() -> PocDashboardResponse:
        generation = _cache_generation
        previous = _cache.get(key)
        dashboard = await build_poc_dashboard(
            data_mode=mode,
            repository=repository,
            pull_request_number=pull_request_number,
            task_id=task_id,
            analyse=run_analysis,
            reuse_analysis=True,
        )
        if (
            _dashboard_analysis_failed(dashboard)
            and previous is not None
            and not _dashboard_analysis_failed(previous)
            and not _dashboard_has_unanalysed_rows(previous)
        ):
            reason = _dashboard_failure_reason(dashboard)
            return previous.model_copy(
                update={
                    "latest_refresh_failed": True,
                    "latest_refresh_failure_reason": reason,
                    "showing_cached_result": True,
                }
            )
        # A concurrent analysis changed stored results; this view may predate it.
        if generation == _cache_generation:
            _cache[key] = dashboard
        return dashboard

    # Analysis and metadata reloads must not be satisfied by a concurrent view
    # build, so both flags are part of the in-flight key.
    return await _dashboard_flights.run((*key, run_analysis, refresh), _load)


def _dashboard_has_unanalysed_rows(dashboard: PocDashboardResponse) -> bool:
    return any(
        item.analysis_state in {"not_analysed", "stale"} for item in dashboard.pull_requests
    )


def _dashboard_analysis_failed(dashboard: PocDashboardResponse) -> bool:
    for item in dashboard.pull_requests:
        semantic = item.scope.semantic
        decision = None if semantic is None else semantic.scope_decision
        if isinstance(decision, dict) and decision.get("analysis_status") == "analysis_failed":
            return True
    return False


def _dashboard_failure_reason(dashboard: PocDashboardResponse) -> str:
    for item in dashboard.pull_requests:
        semantic = item.scope.semantic
        decision = None if semantic is None else semantic.scope_decision
        if isinstance(decision, dict) and decision.get("analysis_failure_reason"):
            return str(decision.get("analysis_failure_reason"))
    return "AI provider unavailable"


def clear_poc_dashboard_cache() -> None:
    """Test helper — drop the in-process dashboard and per-PR analysis caches."""
    global _cache_generation
    _cache.clear()
    _dashboard_flights.clear()
    _analysis_rows.clear()
    _analysis_failures.clear()
    _latest_analysis.clear()
    _analysis_flights.clear()
    _cache_generation += 1


def _invalidate_dashboard_views() -> None:
    """Stored analysis changed, so every cached list/report view is outdated."""
    global _cache_generation
    _cache.clear()
    _cache_generation += 1


def _analysis_identity(
    mode: CiDataMode,
    *,
    repository: str,
    pull_request_number: int,
    task_id: str | None,
) -> tuple[object, ...]:
    """One pull request, independent of revision and analysis settings."""
    return (mode, (repository or "").strip().lower(), pull_request_number, task_id or "")


def _analysis_key(
    mode: CiDataMode,
    *,
    repository: str,
    pull_request_number: int,
    base_revision: str | None,
    head_revision: str | None,
    task_id: str | None,
) -> tuple[object, ...]:
    """Inputs that change a pull request's Modules 1–12 result."""
    from app.change_intelligence.analysis.scope_judge_settings import _provider_model

    settings = get_settings()
    return (
        mode,
        (repository or "").strip().lower(),
        pull_request_number,
        base_revision or "",
        head_revision or "",
        task_id or "",
        (settings.llm_provider or "").strip().lower(),
        _provider_model(),
        (settings.ci_scope_judge_model or "").strip(),
        (settings.judge_fallback_model or "").strip(),
        bool(settings.ci_model_explanations),
        (settings.ci_task_provider or "").strip().lower(),
    )


def _row_analysis_failed(row: PocPullRequest) -> bool:
    scope = getattr(row, "scope", None)
    semantic = getattr(scope, "semantic", None)
    decision = None if semantic is None else semantic.scope_decision
    return isinstance(decision, dict) and decision.get("analysis_status") == "analysis_failed"


def _with_state(row: PocPullRequest) -> PocPullRequest:
    state = "failed" if _row_analysis_failed(row) else "analysed"
    return row.model_copy(
        update={"analysis_state": state, "analysed_head_revision": row.head_revision}
    )


def _stored_row(
    identity: tuple[object, ...],
    key: tuple[object, ...],
    metadata: PocPullRequest,
) -> PocPullRequest:
    """The stored analysis for this revision, or metadata with its analysis state."""
    good = _analysis_rows.get(key)
    if good is not None:
        return good
    failed = _analysis_failures.get(key)
    if failed is not None:
        return failed
    latest = _latest_analysis.get(identity)
    if latest is not None and latest[0] != key:
        return metadata.model_copy(
            update={
                "analysis_state": "stale",
                "analysed_head_revision": latest[1],
                "last_run_at": latest[2],
            }
        )
    return metadata


async def _resolve_row(
    *,
    identity: tuple[object, ...],
    key: tuple[object, ...],
    reuse_analysis: bool,
    analyse: bool,
    run: Callable[[], Awaitable[PocPullRequest]],
    metadata: Callable[[], PocPullRequest],
    refresh_failures: list[str],
) -> PocPullRequest:
    """Return one dashboard row.

    Direct builds (``reuse_analysis=False``) analyse and store nothing. Otherwise
    the row comes from stored analysis unless ``analyse`` is set, in which case
    this revision is analysed once; concurrent callers share that run. A failed
    reanalysis keeps the last good result for the same revision.
    """
    if not reuse_analysis:
        return _with_state(await run())
    if not analyse:
        return _stored_row(identity, key, metadata())

    async def _run() -> PocPullRequest:
        try:
            row = _with_state(await run())
        finally:
            _invalidate_dashboard_views()
        if row.analysis_state == "failed":
            _analysis_failures[key] = row
            previous = _analysis_rows.get(key)
            if previous is not None:
                refresh_failures.append(_row_failure_reason(row))
                return previous
            return row
        _analysis_rows[key] = row
        _analysis_failures.pop(key, None)
        _latest_analysis[identity] = (key, row.head_revision, row.last_run_at)
        return row

    return await _analysis_flights.run(key, _run)


def _row_failure_reason(row: PocPullRequest) -> str:
    semantic = getattr(getattr(row, "scope", None), "semantic", None)
    decision = None if semantic is None else semantic.scope_decision
    if isinstance(decision, dict) and decision.get("analysis_failure_reason"):
        return str(decision["analysis_failure_reason"])
    return "AI provider unavailable"


def _metadata_row(
    bundle: PullRequestBundle,
    *,
    repository_id: str,
    repository_full_name: str,
) -> PocPullRequest:
    """A pull request from provider metadata only; no module output."""
    pull_request = bundle.pull_request
    changed = bundle.changed_files
    return PocPullRequest(
        id=f"{repository_id}:{pull_request.number}",
        pull_request_number=pull_request.number,
        title=pull_request.title,
        repository_name=repository_full_name or bundle.repository.full_name,
        source_branch=pull_request.head_branch,
        target_branch=pull_request.base_branch,
        base_revision=bundle.base.commit_sha,
        head_revision=bundle.head.commit_sha,
        author=pull_request.creator.login if pull_request.creator else None,
        created_at=pull_request.created_at,
        state=(
            hybrid_dashboard_display_state(pull_request)
            if is_merged_pull_request(pull_request) or is_open_pull_request(pull_request)
            else pull_request.state
        ),
        files_changed=len(changed),
        lines_added=sum(item.additions for item in changed),
        lines_deleted=sum(item.deletions for item in changed),
        files=[
            PocFileChange(
                path=item.path,
                change_type=item.status,
                additions=item.additions,
                deletions=item.deletions,
            )
            for item in changed
        ],
        analysis_state="not_analysed",
    )


async def build_poc_dashboard(
    records: CheckoutSourceRecords | None = None,
    *,
    store: object | None = None,
    clock: Callable[[], datetime] | None = None,
    data_mode: CiDataMode | None = None,
    repository: str | None = None,
    pull_request_number: int | None = None,
    github_client: GitHubClient | None = None,
    task_id: str | None = None,
    analyse: bool = False,
    reuse_analysis: bool = False,
) -> PocDashboardResponse:
    """Build the dashboard for the selected pull requests in the active data mode.

    Direct builds run Modules 1–12 for every selected pull request. With
    ``reuse_analysis`` rows come from PR metadata plus stored analysis, and only
    ``analyse`` runs Modules 1–12 for the selected pull requests.
    """
    settings = get_settings()
    mode = data_mode or resolve_ci_data_mode(settings)
    if mode == "hybrid":
        return await _build_hybrid_dashboard(
            settings=settings,
            store=store,
            clock=clock,
            repository=repository,
            pull_request_number=pull_request_number,
            github_client=github_client,
            records=records,
            task_id=task_id,
            analyse=analyse,
            reuse_analysis=reuse_analysis,
        )
    return await _build_mock_dashboard(
        records=records,
        store=store,
        clock=clock,
        repository=repository,
        pull_request_number=pull_request_number,
        analyse=analyse,
        reuse_analysis=reuse_analysis,
    )


async def _build_mock_dashboard(
    *,
    records: CheckoutSourceRecords | None,
    store: object | None,
    clock: Callable[[], datetime] | None,
    repository: str | None,
    pull_request_number: int | None,
    analyse: bool = False,
    reuse_analysis: bool = False,
) -> PocDashboardResponse:
    provenance = describe_data_mode("mock", world="poc", github_live=False)
    source = records if records is not None else build_checkout_source_records()
    pipeline_holder: list = []

    def pipeline():
        if not pipeline_holder:
            pipeline_holder.append(
                create_acceptance_pipeline(
                    llm=build_llm_service(),
                    records=source,
                    store=store,
                    clock=clock,
                    data_mode="mock",
                )
            )
        return pipeline_holder[0]

    repository_id = source.repository.repository_id
    repo_name = source.repository.full_name
    numbers = sorted(source.pull_requests)
    if pull_request_number is not None:
        numbers = [n for n in numbers if n == pull_request_number]
    if repository and repository.strip() and repository.strip() != repo_name:
        numbers = []
    metadata_providers = None
    if reuse_analysis and numbers:
        metadata_providers, _ = create_providers_for_data_mode(
            "mock", world="poc", records=source
        )
    rows: list[PocPullRequest] = []
    refresh_failures: list[str] = []
    for number in numbers:
        head_revision = source.pull_requests[number].head_revision

        async def _analyse(number: int = number, head_revision: str = head_revision) -> PocPullRequest:
            result = await pipeline().run(
                AcceptancePipelineRequest(
                    repository_id=repository_id,
                    pull_request_number=number,
                    pull_request_id=pull_request_id_for(number),
                    base_revision=source.base_revision,
                    head_revision=head_revision,
                )
            )
            return _present(result)

        bundle = None
        if metadata_providers is not None:
            bundle = await metadata_providers.pull_request.get_pull_request_bundle(
                repository_id, number
            )
            if bundle is None:
                continue

        def _metadata(bundle: PullRequestBundle | None = bundle) -> PocPullRequest:
            assert bundle is not None
            return _metadata_row(
                bundle, repository_id=repository_id, repository_full_name=repo_name
            )

        rows.append(
            await _resolve_row(
                identity=_analysis_identity(
                    "mock", repository=repo_name, pull_request_number=number, task_id=None
                ),
                key=_analysis_key(
                    "mock",
                    repository=repo_name,
                    pull_request_number=number,
                    base_revision=source.base_revision,
                    head_revision=head_revision,
                    task_id=None,
                ),
                reuse_analysis=reuse_analysis,
                analyse=analyse,
                run=_analyse,
                metadata=_metadata,
                refresh_failures=refresh_failures,
            )
        )
    return _finalize_dashboard(
        rows=rows,
        provenance=provenance,
        selection=PocDashboardSelection(
            repository=repository or repo_name,
            pull_request_number=pull_request_number,
            available_repositories=[repo_name],
            available_pull_request_numbers=sorted(source.pull_requests),
        ),
        evidence_limitations=list(_MOCK_EVIDENCE_LIMITATIONS),
        refresh_failures=refresh_failures,
    )


async def _build_hybrid_dashboard(
    *,
    settings: Settings,
    store: object | None,
    clock: Callable[[], datetime] | None,
    repository: str | None,
    pull_request_number: int | None,
    github_client: GitHubClient | None,
    records: CheckoutSourceRecords | None,
    task_id: str | None = None,
    analyse: bool = False,
    reuse_analysis: bool = False,
) -> PocDashboardResponse:
    configured_repo = require_hybrid_repository(settings)
    raw_selected = (repository or "").strip()
    if raw_selected:
        try:
            selected_repo = normalize_full_name(raw_selected)
        except ValueError as exc:
            from app.change_intelligence.providers.hybrid_runtime import HybridConfigurationError

            raise HybridConfigurationError(
                f"Requested repository must be owner/name: {exc}"
            ) from exc
    else:
        selected_repo = configured_repo
    # An explicit repository query may name any owner/repo the GitHub token can read.
    # The configured hybrid repository remains the default when none is supplied.
    hybrid_repo = selected_repo

    owns_client = github_client is None
    client = github_client or require_hybrid_github_client(settings)
    providers, provenance = create_providers_for_data_mode(
        "hybrid",
        world="poc",
        records=records if records is not None else build_checkout_source_records(),
        settings=settings,
        github_client=client,
    )
    pipeline_holder: list = []

    def pipeline():
        # Built on first analysis only; metadata-only views never construct it.
        if not pipeline_holder:
            pipeline_holder.append(
                create_acceptance_pipeline(
                    llm=build_llm_service(),
                    records=records if records is not None else build_checkout_source_records(),
                    store=store,
                    clock=clock,
                    data_mode="hybrid",
                    github_client=client,
                )
            )
        return pipeline_holder[0]

    try:
        repository_id = repository_id_for(hybrid_repo)
        listed = await providers.pull_request.list_pull_requests(repository_id)
        listed_by_number = {item.number: item for item in listed}
        eligible = [item for item in listed if is_hybrid_dashboard_eligible(item)]
        eligible_by_number = {item.number: item for item in eligible}
        available_numbers = sorted(eligible_by_number)
        evidence_limitations = list(_HYBRID_EVIDENCE_LIMITATIONS)

        # Unfiltered hybrid lists every eligible PR for the selected repository.
        # An explicit pull_request query still analyses or displays that PR alone
        # so the report page can load one analysis without rebuilding the list.
        # Never fall back to a closed, unmerged PR.
        targets: list[int] = []
        if pull_request_number is not None:
            requested = listed_by_number.get(pull_request_number)
            if requested is None:
                evidence_limitations.append(
                    f"Pull request #{pull_request_number} was not found in the hybrid "
                    f"repository {hybrid_repo}."
                )
            elif is_closed_unmerged_pull_request(requested):
                evidence_limitations.append(
                    f"Pull request #{pull_request_number} is closed without being "
                    "merged and is excluded from the hybrid dashboard."
                )
            elif pull_request_number in eligible_by_number:
                targets = [pull_request_number]
            else:
                evidence_limitations.append(
                    f"Pull request #{pull_request_number} is not eligible for the "
                    "hybrid dashboard (only open and merged pull requests are shown)."
                )
        elif available_numbers:
            targets = list(available_numbers)
        else:
            evidence_limitations.append(_EMPTY_ELIGIBLE_PRS_MESSAGE)

        rows: list[PocPullRequest] = []
        refresh_failures: list[str] = []
        for number in targets:
            summary = eligible_by_number.get(number)
            bundle = await providers.pull_request.get_pull_request_bundle(
                repository_id, number
            )
            if bundle is None:
                continue
            pr = bundle.pull_request
            if summary is not None and is_merged_pull_request(summary):
                rows.append(
                    _present_merged_hybrid_pull_request(
                        bundle, repository_full_name=hybrid_repo
                    )
                )
                continue
            if is_merged_pull_request(pr):
                rows.append(
                    _present_merged_hybrid_pull_request(
                        bundle, repository_full_name=hybrid_repo
                    )
                )
                continue
            if is_closed_unmerged_pull_request(pr):
                # Bundle can disagree with the list payload; never analyse these.
                evidence_limitations.append(
                    f"Pull request #{number} is closed without being merged and was "
                    "excluded from analysis."
                )
                continue
            async def _analyse(
                number: int = number,
                bundle: PullRequestBundle = bundle,
                pr: PullRequestContext = pr,
            ) -> PocPullRequest:
                result = await pipeline().run(
                    AcceptancePipelineRequest(
                        repository_id=repository_id,
                        pull_request_number=number,
                        pull_request_id=live_pull_request_id_for(hybrid_repo, number),
                        base_revision=bundle.base.commit_sha,
                        head_revision=bundle.head.commit_sha,
                        task_id=task_id,
                    )
                )
                presented = _present(result)
                # Preserve an explicit open label when the live PR is open.
                if is_open_pull_request(pr) and presented.state != "open":
                    presented = presented.model_copy(update={"state": "open"})
                return presented

            def _metadata(bundle: PullRequestBundle = bundle) -> PocPullRequest:
                return _metadata_row(
                    bundle, repository_id=repository_id, repository_full_name=hybrid_repo
                )

            rows.append(
                await _resolve_row(
                    identity=_analysis_identity(
                        "hybrid",
                        repository=hybrid_repo,
                        pull_request_number=number,
                        task_id=task_id,
                    ),
                    key=_analysis_key(
                        "hybrid",
                        repository=hybrid_repo,
                        pull_request_number=number,
                        base_revision=bundle.base.commit_sha,
                        head_revision=bundle.head.commit_sha,
                        task_id=task_id,
                    ),
                    reuse_analysis=reuse_analysis,
                    analyse=analyse,
                    run=_analyse,
                    metadata=_metadata,
                    refresh_failures=refresh_failures,
                )
            )
        return _finalize_dashboard(
            rows=rows,
            provenance=provenance,
            selection=PocDashboardSelection(
                repository=hybrid_repo,
                pull_request_number=pull_request_number,
                available_repositories=await _available_hybrid_repositories(
                    client,
                    selected=hybrid_repo,
                    configured=configured_repo,
                ),
                available_pull_request_numbers=available_numbers,
            ),
            evidence_limitations=evidence_limitations,
            refresh_failures=refresh_failures,
        )
    finally:
        if owns_client:
            await client.aclose()


async def _paginate_repository_full_names(fetch) -> list[str]:
    names: list[str] = []
    page = 1
    while page <= _MAX_REPOSITORY_LIST_PAGES:
        batch, has_next = await fetch(page)
        for item in batch:
            raw = item.get("full_name") if isinstance(item, dict) else None
            if not isinstance(raw, str) or not raw.strip():
                continue
            try:
                names.append(normalize_full_name(raw))
            except ValueError:
                continue
        if not batch or not has_next:
            break
        page += 1
    return names


async def _available_hybrid_repositories(
    client: GitHubClient,
    *,
    selected: str,
    configured: str,
) -> list[str]:
    """Repositories the operator can select for the hybrid Change Intelligence list.

    Always includes the configured hybrid repository and the current selection.
    Catalogue discovery uses the existing GitHub pagination helpers and fails
    closed to those known names when the token cannot list repositories.
    """
    names = {selected, configured}

    async def user_page(page: int) -> tuple[list[dict[str, object]], bool]:
        return await client.list_authenticated_user_repositories(
            page=page,
            per_page=_REPOSITORY_LIST_PER_PAGE,
        )

    try:
        names.update(await _paginate_repository_full_names(user_page))
    except Exception:
        logger.info("Hybrid user repository catalogue was unavailable.")

    organisation = (client.organisation or "").strip()
    if organisation:
        async def org_page(page: int) -> tuple[list[dict[str, object]], bool]:
            return await client.list_organisation_repositories(
                organisation,
                page=page,
                per_page=_REPOSITORY_LIST_PER_PAGE,
            )

        try:
            names.update(await _paginate_repository_full_names(org_page))
        except Exception:
            logger.info("Hybrid organisation repository catalogue was unavailable.")

    return sorted((name for name in names if name), key=str.casefold)


def _finalize_dashboard(
    *,
    rows: list[PocPullRequest],
    provenance,
    selection: PocDashboardSelection,
    evidence_limitations: list[str],
    refresh_failures: list[str] | None = None,
) -> PocDashboardResponse:
    generated = [row.report_generated_at for row in rows if row.report_generated_at is not None]
    runs = [row.last_run_at for row in rows if row.last_run_at is not None]
    return PocDashboardResponse(
        latest_refresh_failed=bool(refresh_failures),
        latest_refresh_failure_reason=refresh_failures[0] if refresh_failures else None,
        showing_cached_result=bool(refresh_failures),
        last_run_at=max(runs) if runs else datetime.now(UTC),
        generated_at=max(generated) if generated else None,
        data_source=data_source_label(provenance),
        data_mode=provenance.data_mode,
        source_provenance=PocDataSourceProvenance(**provenance.as_dict()),
        selection=selection,
        evidence_limitations=evidence_limitations,
        hierarchy_notes=list(_HIERARCHY_NOTES),
        pull_requests=rows,
    )


def _assignee_team(context):
    """The assignee's Team 1 team, only when the membership and team record both exist."""
    if context is None or context.task_assignee is None:
        return None
    teams = {team.team_id: team for team in context.teams}
    for team_id in context.task_assignee.team_ids:
        if team_id in teams:
            return teams[team_id]
    return None


def _present_merged_hybrid_pull_request(
    bundle: PullRequestBundle,
    *,
    repository_full_name: str,
) -> PocPullRequest:
    """List a merged PR with an explicit Merged status; skip active readiness."""
    pull_request = bundle.pull_request
    return PocPullRequest(
        id=f"{bundle.repository.repository_id}:{pull_request.number}",
        pull_request_number=pull_request.number,
        title=pull_request.title,
        repository_name=repository_full_name or bundle.repository.full_name,
        source_branch=pull_request.head_branch,
        target_branch=pull_request.base_branch,
        base_revision=bundle.base.commit_sha,
        head_revision=bundle.head.commit_sha,
        author=pull_request.creator.login if pull_request.creator else None,
        created_at=pull_request.created_at,
        state=hybrid_dashboard_display_state(pull_request),
        readiness_status=None,
        risk_level=None,
        risk_score=None,
        last_run_at=None,
        report_generated_at=None,
        limitations=[_MERGED_PR_LIMITATION],
    )


def _present(result: AcceptancePipelineResult) -> PocPullRequest:
    context = result.context
    pull_request = context.pull_request if context is not None else None
    analysis = _primary_analysis(result)
    files = _files(result, analysis)
    task = _task(result, analysis)
    scope = _scope(result, analysis)
    impact = _impact(result)
    risk = _risk(result)
    validation = _validation(result)
    readiness = _readiness(result)
    organization = context.organization if context is not None else None
    project = context.project if context is not None else None
    assignee = context.task_assignee if context is not None else None
    team = _assignee_team(context)
    limitations = list(result.snapshot.limitations) if result.snapshot is not None else []
    if result.report_error:
        limitations.append(result.report_error)
    display_state = None
    if pull_request is not None:
        display_state = (
            hybrid_dashboard_display_state(pull_request)
            if is_merged_pull_request(pull_request) or is_open_pull_request(pull_request)
            else pull_request.state
        )
    return PocPullRequest(
        id=f"{result.repository_id}:{result.pull_request_number}",
        pull_request_number=result.pull_request_number,
        title=pull_request.title if pull_request is not None else f"Pull request {result.pull_request_number}",
        repository_name=(
            context.repository.full_name if context is not None else result.repository_id
        ),
        source_branch=pull_request.head_branch if pull_request is not None else None,
        target_branch=pull_request.base_branch if pull_request is not None else None,
        base_revision=result.base_revision,
        head_revision=result.head_revision,
        author=pull_request.creator.login if pull_request is not None and pull_request.creator else None,
        created_at=pull_request.created_at if pull_request is not None else None,
        state=display_state,
        organization_id=organization.organization_id if organization is not None else None,
        organization_name=organization.name if organization is not None else None,
        team_id=team.team_id if team is not None else None,
        team_name=team.name if team is not None else None,
        project_id=project.project_id if project is not None else None,
        project_name=project.name if project is not None else None,
        employee_id=assignee.employee_id if assignee is not None else None,
        employee_name=assignee.display_name if assignee is not None else None,
        task_id=task.task_id,
        task_title=task.title,
        files_changed=len(files),
        lines_added=sum(item.additions for item in files),
        lines_deleted=sum(item.deletions for item in files),
        readiness_status=readiness.status,
        risk_level=risk.level,
        risk_score=risk.score,
        last_run_at=result.run_completed_at,
        report_generated_at=result.snapshot.generated_at if result.snapshot is not None else None,
        files=files,
        task=task,
        scope=scope,
        change_summary=_change_summary(analysis),
        impact=impact,
        risk=risk,
        tests=_tests(result),
        validation=validation,
        readiness=readiness,
        report_sections=_sections(result),
        stages=_stages(result),
        limitations=limitations,
        model_explanations=_model_explanations(result),
    )


def _model_explanations(result: AcceptancePipelineResult) -> PocModelExplanations:
    explanations = result.model_explanations
    if explanations is None:
        return PocModelExplanations(error=result.model_explanation_error)
    return PocModelExplanations(
        available=any(item.status == "applied" for item in explanations.modules),
        provider=explanations.provider,
        model=explanations.model,
        model_calls=explanations.model_calls,
        notice=explanations.notice,
        modules=[
            PocModelModule(
                module=item.module,
                title=_MODULE_TITLES[item.module],
                status=item.status,
                model_calls=item.model_calls,
                items=[
                    PocModelItem(kind=entry.kind, statement=entry.statement, reference=entry.reference)
                    for entry in item.items
                ],
                limitations=list(item.limitations),
            )
            for item in explanations.modules
        ],
        error=result.model_explanation_error,
    )


def _primary_analysis(result: AcceptancePipelineResult):
    code_change = result.code_change
    if code_change is None or not code_change.analyses:
        return None
    task_id = result.task_id
    if task_id is not None:
        for item in code_change.analyses:
            if item.task_id == task_id:
                return item
    return code_change.analyses[0]


def _files(result: AcceptancePipelineResult, analysis) -> list[PocFileChange]:
    if analysis is not None and analysis.file_analyses:
        return [
            PocFileChange(
                path=item.path,
                change_type=item.change_type.value,
                additions=item.additions,
                deletions=item.deletions,
                summary=item.explanation,
            )
            for item in analysis.file_analyses
        ]
    if result.context is None:
        return []
    return [
        PocFileChange(
            path=item.path,
            change_type=item.status,
            additions=item.additions,
            deletions=item.deletions,
            summary=None,
        )
        for item in result.context.changed_files
    ]


def _task(result: AcceptancePipelineResult, analysis) -> PocTaskView:
    context = result.context
    association = context.task_association if context is not None else None
    understanding = analysis.task_understanding if analysis is not None else None
    source_task = context.task if context is not None else None
    explicit = bool(association is not None and association.method.value != "none" and association.task_id)
    return PocTaskView(
        task_id=(
            understanding.task_id
            if understanding is not None
            else source_task.task_id if source_task is not None else None
        ),
        title=understanding.title if understanding is not None else (source_task.title if source_task else None),
        description=(
            understanding.description
            if understanding is not None
            else source_task.description if source_task is not None else None
        ),
        category=source_task.status if source_task is not None else None,
        mapping_status=association.status.value if association is not None else None,
        mapping_method=association.method.value if association is not None else None,
        mapping_explanation=association.explanation if association is not None else None,
        explicit_mapping=explicit,
    )


def _scope(result: AcceptancePipelineResult, analysis) -> PocScopeView:
    context = result.context
    related = []
    declared = []
    if context is not None:
        related = [f"{item.task_id}: {item.title}" for item in context.related_tasks]
        if context.task is not None:
            declared = list(context.task.dependency_task_ids)
    semantic = _semantic_scope(result)
    if analysis is None:
        decision = None if semantic is None else semantic.scope_decision
        verdict = (
            decision.get("scope_verdict")
            if isinstance(decision, dict)
            else (None if decision is None else decision.scope_verdict)
        )
        return PocScopeView(
            other_tasks=related,
            declared_task_dependencies=declared,
            semantic=semantic,
            scope_verdict=verdict,
        )
    overall = analysis.overall
    functional = {
        item.requirement_id: item.statement
        for item in [*overall.requirements_covered, *overall.requirements_not_demonstrably_covered]
    }
    decision = None if semantic is None else semantic.scope_decision
    if isinstance(decision, dict):
        verdict = decision.get("scope_verdict")
    else:
        verdict = None if decision is None else decision.scope_verdict
    return PocScopeView(
        within_scope=verdict,
        scope_verdict=verdict,
        summary=overall.summary if verdict is None else (semantic.summary if semantic else overall.summary),
        task_requirements=list(functional.values()),
        files=[_file_scope(item, functional, result) for item in analysis.file_analyses],
        out_of_scope_paths=list(overall.out_of_scope_paths),
        in_scope_paths=list(overall.in_scope_paths),
        partially_related_paths=list(overall.partially_related_paths),
        uncertain_paths=list(overall.uncertain_paths),
        requirements_covered=[item.statement for item in overall.requirements_covered],
        requirements_not_covered=[
            item.statement for item in overall.requirements_not_demonstrably_covered
        ],
        missing_evidence=list(overall.missing_evidence),
        other_tasks=related,
        declared_task_dependencies=declared,
        semantic=semantic,
    )


def _semantic_scope(result: AcceptancePipelineResult) -> PocSemanticScopeView | None:
    """Map Module 6 semantic assessments into presentation-friendly report rows."""
    impact = result.impact
    if impact is None or impact.scope is None or impact.scope.semantic_scope is None:
        return None
    semantic = impact.scope.semantic_scope
    packages_by_id = {}
    spine = impact.scope.evidence_spine
    if spine is not None:
        packages_by_id = {
            package.requirement_id: package
            for package in spine.requirement_evidence_packages or []
        }
    symbol_names = {
        item.stable_key: item.qualname or item.name
        for item in impact.change_summary.symbol_changes
    }
    hunk_pipeline = bool(
        semantic.scope_decision is not None
        and semantic.scope_decision.hunk_attributions
    )
    rows: list[PocSemanticRequirementView] = []
    for item in semantic.requirements:
        direct: list[str] = []
        indirect: list[str] = []
        for citation in item.evidence:
            text = _semantic_citation_text(citation, symbol_names)
            if not text:
                continue
            origin = _value(citation.origin)
            if origin == "indirect":
                indirect.append(text)
            else:
                direct.append(text)
        assertion_evidence = (
            []
            if hunk_pipeline
            else _assertion_evidence_for_requirement(
                item.requirement_id, packages_by_id
            )
        )
        for assertion in assertion_evidence:
            label = f"Assertion: {assertion}"
            if label not in direct:
                direct.append(label)
        expected_behaviour, decision_explanation = _presentation_explanation(
            item.explanation,
            supported=list(item.supported_intents or item.direct_implementation),
        )
        if getattr(item, "expected_behaviour", None):
            expected_behaviour = item.expected_behaviour
        missing_behaviour = list(dict.fromkeys(item.missing_functionality or []))
        evidence_items = _evidence_items_for_requirement(
            item,
            packages_by_id.get(item.requirement_id),
            symbol_names,
            assertion_evidence,
            hunk_pipeline=hunk_pipeline,
        )
        pr_contribution = list(
            getattr(item, "pr_contribution", None) or item.direct_implementation or []
        )
        preexisting_behaviour = list(
            getattr(item, "preexisting_behaviour", None)
            or item.supporting_functionality
            or []
        )
        already_present = list(
            getattr(item, "already_present_before_pr", None) or preexisting_behaviour
        )
        actual_behaviour = getattr(item, "actual_behaviour", None)
        if not actual_behaviour and (pr_contribution or preexisting_behaviour):
            actual_behaviour = "; ".join([*pr_contribution, *preexisting_behaviour])[
                :500
            ]
        original = getattr(item, "original_classification", None)
        package = packages_by_id.get(item.requirement_id)
        # D1.2: completeness + diagnostics from package only (no limitation parse).
        retrieval_complete = None if package is None else package.retrieval_complete
        baseline_complete = None if package is None else package.baseline_complete
        pr_change_inspection_complete = (
            None if package is None else package.pr_change_inspection_complete
        )
        baseline_candidate_inspection_complete = (
            None if package is None else package.baseline_candidate_inspection_complete
        )
        behavioural_covering_found = (
            None if package is None else package.behavioural_covering_found
        )
        inspection_diagnostics = (
            None if package is None else package.inspection_diagnostics
        )
        rows.append(
            PocSemanticRequirementView(
                statement=item.statement,
                classification=item.classification.value,
                certainty=item.certainty.value,
                explanation=item.explanation,
                source_kind=item.source_kind,
                requirement_origin=getattr(item, "requirement_origin", None),
                original_classification=(
                    None if original is None else getattr(original, "value", original)
                ),
                assessment_method=getattr(item, "assessment_method", None),
                resolution_reason=getattr(item, "resolution_reason", None),
                supported_behaviours=list(item.supported_intents),
                unsupported_behaviours=list(item.unsupported_intents),
                files=list(item.related_paths),
                symbols=[
                    symbol_names.get(key, key.split(":")[-1] if ":" in key else key)
                    for key in item.related_symbols
                ],
                direct_evidence=list(dict.fromkeys(direct)),
                indirect_evidence=list(dict.fromkeys(indirect)),
                missing_evidence=list(item.missing_evidence),
                assertion_evidence=assertion_evidence,
                expected_behaviour=expected_behaviour,
                actual_behaviour=actual_behaviour,
                pr_contribution=pr_contribution,
                preexisting_behaviour=preexisting_behaviour,
                already_present_before_pr=already_present,
                decision_explanation=decision_explanation,
                missing_behaviour=missing_behaviour,
                notes=list(getattr(item, "fulfilment_notes", None) or []),
                label_normalisation=_label_normalisation(item),
                limitations=list(item.limitations or []),
                evidence_items=evidence_items,
                retrieval_complete=retrieval_complete,
                baseline_complete=baseline_complete,
                pr_change_inspection_complete=pr_change_inspection_complete,
                baseline_candidate_inspection_complete=(
                    baseline_candidate_inspection_complete
                ),
                behavioural_covering_found=behavioural_covering_found,
                inspection_diagnostics=inspection_diagnostics,
                assessment_trace=(
                    None
                    if item.assessment_trace is None
                    else item.assessment_trace.model_dump(mode="json")
                ),
            )
        )
    file_groups = derive_semantic_file_scope_groups(list(semantic.requirements))
    return PocSemanticScopeView(
        available=bool(rows) or semantic.evaluated_requirement_count >= 0,
        overall=semantic.overall_classification.value,
        summary=semantic.summary.explanation,
        requirements=rows,
        in_scope_files=list(file_groups.get("in_scope", [])),
        partially_in_scope_files=list(file_groups.get("partially_in_scope", [])),
        out_of_scope_files=list(file_groups.get("out_of_scope", [])),
        limitations=list(semantic.limitations or []),
        scope_decision=(
            None
            if semantic.scope_decision is None
            else semantic.scope_decision.model_dump(mode="json")
        ),
        # Counted from the same requirement rows the report shows, once each.
        fulfilment_counters=(
            None
            if semantic.scope_decision is None
            else fulfilment_counters(fulfilment_rollup(list(semantic.requirements)))
        ),
    )


def _assertion_evidence_for_requirement(
    requirement_id: str, packages_by_id: dict
) -> list[str]:
    """Surface AC-associated assertion lines from the Phase-2 package."""
    package = packages_by_id.get(requirement_id)
    if package is None:
        return []
    lines: list[str] = []
    for item in package.items:
        kind = _value(getattr(item, "kind", None))
        if kind != "test":
            continue
        if getattr(item, "supporting_only", False):
            continue
        reason = _value(getattr(item, "selection_reason", None))
        # Discovery-only path matches never contribute assertion proof.
        if reason == "test_path_match":
            continue
        assertions = getattr(item, "assertions", None) or []
        if not assertions:
            continue
        for assertion in assertions:
            text = " ".join(str(assertion).split())
            if text and text not in lines:
                lines.append(text)
    return lines


def _presentation_explanation(
    explanation: str,
    *,
    supported: list[str],
) -> tuple[str | None, str]:
    """Split Stage-2 interpretation preamble from the concise decision rationale."""
    text = " ".join((explanation or "").split())
    expected: str | None = None
    match = re.search(
        r"Interpreted expected behaviour:\s*(.+?)(?:\.\s+(?:Inputs/outputs|Preconditions|"
        r"State changes|Success/failure|Error handling|Observable evidence sought|"
        r"Evidence:)|$)",
        text,
        re.I,
    )
    if match:
        expected = match.group(1).strip(" .")
    if not expected and supported:
        expected = supported[0]

    concise = text
    # Drop structured interpretation fields and trailing evidence ID lists.
    concise = re.sub(
        r"Interpreted expected behaviour:\s*.+?(?=\.\s+(?:Inputs/outputs|Preconditions|"
        r"State changes|Success/failure|Error handling|Observable evidence sought|"
        r"Evidence:)|$)",
        "",
        concise,
        flags=re.I,
    )
    concise = re.sub(
        r"\b(?:Inputs/outputs|Preconditions|State changes|Success/failure|"
        r"Error handling|Observable evidence sought):\s*.+?(?=\.\s+[A-Z]|\.\s+Evidence:|$)",
        "",
        concise,
        flags=re.I,
    )
    concise = re.sub(r"\bEvidence:\s*[\w\-.,\s]+$", "", concise, flags=re.I)
    concise = " ".join(concise.split()).strip(" .")
    if not concise:
        concise = text
    return expected, concise


_HUNK_CARD_KINDS = {"implementation_hunk", "test_hunk", "baseline_excerpt"}


def _label_normalisation(item: object) -> str | None:
    trace = getattr(item, "assessment_trace", None)
    for override in getattr(trace, "overrides", None) or []:
        if override.component == "fulfilment_consistency":
            if override.from_label == "partially_delivered":
                return (
                    "Normalised from Partially Completed: judge reported that no part "
                    "of the behaviour holds"
                )
            return "Normalised from Implemented: judge reported missing behaviour"
        if override.component == "fulfilment_pr_code_consistency":
            return (
                "Normalised to Not Completed: the pull request changes no code for "
                "the task's criteria"
            )
        if override.component == "fulfilment_baseline_consistency":
            return (
                "Normalised from Already Implemented: judge cited no baseline code "
                "showing the behaviour"
            )
    return None


def _evidence_items_for_requirement(
    assessment,
    package,
    symbol_names: dict[str, str],
    assertion_evidence: list[str],
    *,
    hunk_pipeline: bool = False,
) -> list[PocSemanticEvidenceItemView]:
    """Build expandable evidence rows from citations and the Phase-2 package."""
    items: list[PocSemanticEvidenceItemView] = []
    seen: set[tuple[str | None, str | None, str | None]] = set()
    if hunk_pipeline:
        package = None
        assertion_evidence = []

    package_by_id = {}
    covering_ids: set[str] = set()
    if package is not None:
        package_by_id = {item.evidence_id: item for item in package.items}
        covering_ids = {
            item.evidence_id
            for item in _package_baseline_establishes_behaviour(
                package, assessment.statement
            )
        }

    for citation in assessment.evidence or []:
        kind = _value(citation.kind)
        if kind == "lexical_overlap":
            continue
        package_item = package_by_id.get(getattr(citation, "evidence_id", None))
        if _omit_noncovering_baseline_helper(
            package_item, covering_ids, assessment.classification
        ):
            continue
        origin = _value(citation.origin)
        role = "supporting" if origin == "indirect" or kind == "dependency_relation" else "direct"
        note = None
        if kind == "dependency_relation":
            note = "Supporting dependency — not fulfilment proof."
            role = "supporting"
        # C3: expose canonical package novelty only — never invent from citation kind.
        novelty = None if package_item is None else _value(package_item.novelty)
        if hunk_pipeline and kind in {"implementation_hunk", "test_hunk"}:
            novelty = "introduced_by_pr"
        elif hunk_pipeline and kind == "baseline_excerpt":
            novelty = "pre_existing"
        provenance = None
        if package_item is not None:
            provenance = _value(getattr(package_item, "selection_reason", None))
        elif origin:
            provenance = origin
        symbol = None
        if citation.symbol_stable_key:
            symbol = symbol_names.get(
                citation.symbol_stable_key,
                citation.symbol_stable_key.split(":")[-1],
            )
        if hunk_pipeline and kind not in _HUNK_CARD_KINDS:
            continue
        excerpt = (citation.excerpt or "").strip() or None
        if excerpt and not (hunk_pipeline and kind in _HUNK_CARD_KINDS) and len(excerpt) > 420:
            excerpt = excerpt[:417] + "…"
        key = (kind, citation.path, excerpt)
        if key in seen:
            continue
        seen.add(key)
        items.append(
            PocSemanticEvidenceItemView(
                kind=kind or "evidence",
                role=role,
                path=citation.path,
                symbol=symbol,
                excerpt=excerpt,
                novelty=novelty,
                provenance=provenance,
                evidence_id=getattr(citation, "evidence_id", None),
                note=note,
            )
        )

    if package is not None:
        for package_item in package.items:
            kind = _value(package_item.kind)
            evidence_id = package_item.evidence_id
            if any(row.evidence_id == evidence_id for row in items):
                continue
            if _omit_noncovering_baseline_helper(
                package_item, covering_ids, assessment.classification
            ):
                continue
            supporting = bool(package_item.supporting_only) or kind in {
                "dependency",
                "neighbour_context",
                "changed_symbol",
            }
            if kind == "test" and not package_item.assertions:
                supporting = True
            role = "supporting" if supporting else "direct"
            note = None
            if kind == "dependency":
                note = "Supporting dependency — not fulfilment proof."
            elif kind == "test" and not package_item.assertions:
                note = "Test discovery only — filenames and test names are not fulfilment proof."
            elif kind == "test" and package_item.assertions:
                note = "Assertion-backed test evidence associated with this criterion."
            excerpt = (package_item.excerpt or "").strip() or None
            if excerpt and len(excerpt) > 420:
                excerpt = excerpt[:417] + "…"
            items.append(
                PocSemanticEvidenceItemView(
                    kind=kind or "evidence",
                    role=role,
                    path=package_item.path,
                    symbol=package_item.symbol_name,
                    excerpt=excerpt,
                    # Canonical RetrievedEvidenceItem.novelty (C3 pass-through).
                    novelty=_value(package_item.novelty),
                    provenance=_value(package_item.selection_reason),
                    evidence_id=evidence_id,
                    note=note,
                )
            )

    for assertion in assertion_evidence:
        key = ("assertion", None, assertion)
        if key in seen:
            continue
        seen.add(key)
        items.append(
            PocSemanticEvidenceItemView(
                kind="assertion",
                role="direct",
                excerpt=assertion,
                note="Assertion associated with this acceptance criterion.",
            )
        )
    return items


def _omit_noncovering_baseline_helper(
    package_item,
    covering_ids: set[str],
    classification,
) -> bool:
    """Drop baseline helpers that do not establish the requested behaviour."""
    if package_item is None:
        return False
    if package_item.evidence_id in covering_ids:
        return False
    kind = _value(package_item.kind)
    classification_value = _value(classification)
    baseline_helper = kind in {"baseline_source", "neighbour_context"} or (
        _baseline_item_eligible(package_item) and kind == "head_source"
    )
    if not baseline_helper:
        return False
    # related_supporting keeps genuine covering baseline evidence only.
    if classification_value == "related_supporting":
        return True
    if classification_value in {"insufficient_evidence", "ambiguous", "needs_review", "unrelated"}:
        return True
    return False


def _semantic_citation_text(citation, symbol_names: dict[str, str]) -> str | None:
    kind = _value(citation.kind)
    excerpt = (citation.excerpt or "").strip()
    path = citation.path
    if kind == "behavioural_evidence":
        where = path or "changed code"
        return f"Behaviour in {where}: {excerpt}" if excerpt else f"Behaviour observed in {where}."
    if kind == "contradiction":
        where = path or "changed code"
        return f"Conflicting behaviour in {where}: {excerpt}" if excerpt else f"Conflict in {where}."
    if kind == "dependency_relation":
        where = path or "dependency graph"
        label = "Indirect dependency" if _value(citation.origin) == "indirect" else "Direct dependency"
        return f"{label} involving {where}: {excerpt}" if excerpt else f"{label} involving {where}."
    if kind == "symbol_change":
        name = symbol_names.get(citation.symbol_stable_key or "", citation.symbol_stable_key or "symbol")
        return excerpt or f"Changed symbol {name}."
    if kind == "lexical_overlap":
        return None  # Presentation omits raw token-overlap as fulfilment evidence.
    if excerpt:
        return excerpt
    return None


def _value(item) -> str:
    return str(getattr(item, "value", item))


def _changed_symbols(result: AcceptancePipelineResult, path: str) -> list[PocChangedSymbol]:
    impact = result.impact
    if impact is None:
        return []
    return [
        PocChangedSymbol(
            name=item.qualname or item.name,
            kind=item.kind,
            change=item.change_kind.value,
        )
        for item in impact.change_summary.symbol_changes
        if item.file_path == path
    ]


def _file_scope(item, functional: dict[str, str], result: AcceptancePipelineResult) -> PocFileScope:
    """Copy Module 5's file classification and the evidence behind it. No new judgement."""
    terms = {
        evidence.reference: [term.strip() for term in (evidence.detail or "").split(",") if term.strip()]
        for evidence in item.evidence
        if _value(evidence.kind) == "requirement_match"
    }
    related = [rid for rid in item.related_requirement_ids if rid in functional]
    return PocFileScope(
        path=item.path,
        classification=item.classification.value,
        certainty=item.certainty.value,
        explanation=item.explanation,
        matched_requirements=[
            PocRequirementMatch(statement=functional[rid], shared_terms=terms.get(rid, []))
            for rid in related
        ],
        unmatched_requirements=[
            statement for rid, statement in functional.items() if rid not in related
        ],
        changed_symbols=_changed_symbols(result, item.path),
        commit_messages=list(
            dict.fromkeys(
                evidence.detail
                for evidence in item.evidence
                if _value(evidence.kind) == "commit_message" and evidence.detail
            )
        ),
        uncertainty_reasons=list(item.uncertainty_reasons),
    )


def _change_summary(analysis) -> str | None:
    if analysis is None:
        return None
    return analysis.change_summary.summary


_GAP_LABELS = {
    ImpactCoverageGapKind.MISSING_FILES: "Missing files",
    ImpactCoverageGapKind.TRUNCATED_FILES: "Truncated files",
    ImpactCoverageGapKind.UNSUPPORTED_FILES: "Unsupported files",
    ImpactCoverageGapKind.BINARY_FILES: "Binary files",
    ImpactCoverageGapKind.FILES_NOT_PARSED: "Files not parsed",
    ImpactCoverageGapKind.UNAVAILABLE_COMPARISONS: "Files that could not be compared",
    ImpactCoverageGapKind.UNRESOLVED_INTERNAL_IMPORTS: "Unresolved internal import",
    ImpactCoverageGapKind.TRAVERSAL_INCOMPLETE: "Dependency traversal stopped early",
    ImpactCoverageGapKind.EXTRACTION_PARTIAL: "Dependency extraction was partial",
}


def _gap_explanation(gap) -> str:
    items = ", ".join(gap.items)
    if gap.kind == ImpactCoverageGapKind.UNRESOLVED_INTERNAL_IMPORTS:
        importers = ", ".join(gap.source_paths) or "A changed file"
        noun = "it" if len(gap.items) == 1 else "them"
        return (
            f"{importers} imports {items}, which could not be found in the analysed repository "
            f"revision. Code that depends on {noun} cannot be traced, so the impact shown may be "
            "incomplete."
        )
    if gap.kind == ImpactCoverageGapKind.TRAVERSAL_INCOMPLETE:
        return "Dependency traversal stopped at a configured limit, so indirect impact may be missing."
    if gap.kind == ImpactCoverageGapKind.EXTRACTION_PARTIAL:
        return "Some dependencies could not be extracted, so the impact shown may be incomplete."
    return f"{items} could not be analysed, so their dependencies are not included."


def _impact_status(impact) -> tuple[str, str]:
    """Explicit coverage status from Module 7 status, coverage, and traversal."""
    if impact.status in {ImpactAnalysisStatus.FAILED, ImpactAnalysisStatus.NOT_IMPLEMENTED}:
        return (
            "insufficient_evidence",
            "Impact analysis did not run to completion, so there is not enough evidence to "
            "describe the impact of this change.",
        )
    if impact.traversal.completeness == TraversalCompleteness.NOT_RUN:
        return (
            "insufficient_evidence",
            "Dependency traversal was not run, so the impact of this change was not assessed.",
        )
    if (
        impact.status == ImpactAnalysisStatus.PARTIAL
        or impact.coverage.incomplete_coverage
        or impact.traversal.truncated
        or impact.traversal.completeness != TraversalCompleteness.COMPLETE
    ):
        return (
            "partial",
            "Some dependencies could not be analysed, so the impact shown may be incomplete.",
        )
    return (
        "complete",
        "Every changed file was analysed and dependency traversal finished without coverage gaps.",
    )


def _impact(result: AcceptancePipelineResult) -> PocImpactView:
    impact = result.impact
    if impact is None:
        return PocImpactView(explanation="Impact analysis was not produced for this pull request.")
    status, status_explanation = _impact_status(impact)
    return PocImpactView(
        available=True,
        status=status,
        status_explanation=status_explanation,
        coverage_gaps=[
            PocImpactGap(
                kind=gap.kind.value,
                label=_GAP_LABELS.get(gap.kind, gap.kind.value.replace("_", " ")),
                items=list(gap.items),
                source_paths=list(gap.source_paths),
                explanation=_gap_explanation(gap),
            )
            for gap in impact.coverage.gaps
        ],
        explanation=impact.explanation,
        edges=[
            PocDependencyEdge(
                changed_path=item.changed_path,
                relationship=item.relationship_kind.value,
                impacted_path=item.impacted_path,
                explanation=item.explanation,
            )
            for item in impact.findings
        ],
        unresolved=[
            PocUnresolvedDependency(
                label=item.label,
                source_file_path=item.source_file_path,
                resolution_status=item.resolution_status,
                explanation=item.explanation,
            )
            for item in impact.unresolved_dependencies
        ],
        limitations=list(impact.limitations),
    )


def _risk(result: AcceptancePipelineResult) -> PocRiskView:
    risk = result.risk
    if risk is None:
        return PocRiskView(explanation="Risk assessment was not produced for this pull request.")
    return PocRiskView(
        available=True,
        level=risk.overall_level.value,
        score=risk.overall_score,
        explanation=risk.explanation,
        coverage_ratio=risk.coverage.coverage_ratio,
        coverage_explanation=risk.coverage.explanation,
        meets_minimum_coverage=risk.coverage.meets_minimum,
        unscored_dimensions=[item.value for item in risk.coverage.unscored_dimensions],
        top_reasons=list(risk.top_reasons),
        dimensions=[
            PocRiskDimension(
                dimension=item.dimension.value,
                score=item.score,
                scored=item.scored,
                status=item.status.value,
                explanation=item.explanation,
                reasons=[factor.summary for factor in item.factors],
                unscored_reason=item.unscored_reason,
            )
            for item in risk.dimensions
        ],
        limitations=list(risk.limitations),
    )


def _tests(result: AcceptancePipelineResult) -> list[PocTestView]:
    tests = result.tests
    recommendations = []
    if tests is not None and tests.recommendations is not None:
        recommendations = list(tests.recommendations.recommendations)
    traces = {}
    if result.validation is not None:
        traces = {item.recommendation_id: item for item in result.validation.recommendation_traces}
    views: list[PocTestView] = []
    for item in recommendations:
        trace = traces.get(item.recommendation_id)
        observed = None
        if trace is None or trace.status.value == "no_execution_evidence":
            executed = None
            label = "No execution evidence"
        elif trace.executed:
            executed = True
            results = sorted(
                {
                    target.observed_result.value
                    for target in trace.targets
                    if target.execution_status.value == "executed"
                }
            )
            observed = results[0] if len(results) == 1 else None
            label = f"Executed ({', '.join(results)})" if results else "Executed"
        elif trace.status.value == "linked_not_executed":
            executed = False
            label = "Not executed"
        else:
            executed = None
            label = "Execution not established"
        name = item.test_name or item.test_qualname or item.test_file_path
        views.append(
            PocTestView(
                recommendation_id=item.recommendation_id,
                name=name,
                priority=item.priority_label.value,
                reason=item.explanation,
                related_files=list(item.changed_paths),
                executed=executed,
                execution_label=label,
                observed_result=observed,
                traceability_status=trace.status.value if trace is not None else None,
            )
        )
    return views


def _validation(result: AcceptancePipelineResult) -> PocValidationView:
    validation = result.validation
    if validation is None:
        return PocValidationView(
            explanation="Validation evidence was not produced for this pull request."
        )
    missing = [item.message for item in validation.issues]
    missing.extend(validation.limitations)
    return PocValidationView(
        available=True,
        explanation=validation.explanation,
        checks=[
            PocCheckView(
                name=item.name,
                requirement=item.requirement.value,
                execution_status=item.execution_status.value,
                observed_result=item.observed_result.value,
                identity_status=item.identity_status.value,
                workflow_name=item.workflow_name,
                source_url=item.source_url,
                run_id=item.run_id or item.execution_id,
                started_at=item.started_at,
                completed_at=item.completed_at,
            )
            for item in validation.checks
        ],
        missing_evidence=missing,
        limitations=list(validation.limitations),
    )


def _readiness(result: AcceptancePipelineResult) -> PocReadinessView:
    readiness = result.readiness
    if readiness is None:
        return PocReadinessView(
            explanation="ReadinessDecisionService did not produce a decision for this pull request."
        )
    return PocReadinessView(
        available=True,
        status=readiness.status.value,
        summary=readiness.summary,
        explanation=readiness.explanation,
        blockers=[
            PocReadinessItem(title=item.description, detail=item.blocking_reason)
            for item in readiness.blockers
        ],
        conditions=[
            PocReadinessItem(title=item.description, detail=item.reason)
            for item in readiness.conditions
        ],
        missing_evidence=[
            PocReadinessItem(title=item.description, detail=item.reason)
            for item in readiness.missing_evidence
        ],
        rationale=list(readiness.rationale),
    )


def _sections(result: AcceptancePipelineResult) -> list[PocReportSection]:
    if result.snapshot is None:
        return []
    return [
        PocReportSection(
            section_id=item.section_id,
            title=item.title,
            present=item.present,
            evidence_accepted=item.evidence_accepted,
            summary=item.summary,
            facts=[
                PocReportFact(name=fact.name, value=fact.value, items=list(fact.items))
                for fact in item.facts
            ],
        )
        for item in result.snapshot.report_sections
    ]


def _stages(result: AcceptancePipelineResult) -> list[PocStageNote]:
    if result.snapshot is None:
        return []
    return [
        PocStageNote(
            name=item.name,
            execution_status=item.execution_status.value,
            identity_status=item.identity_status,
            reason=item.reason,
        )
        for item in result.snapshot.stage_executions
    ]

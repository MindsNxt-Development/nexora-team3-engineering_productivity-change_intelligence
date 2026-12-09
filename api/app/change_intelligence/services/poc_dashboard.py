"""Build the Change Intelligence POC screen from the acceptance pipeline.

The screen lists pull requests (mock Shopcore fixtures or live hybrid GitHub)
and copies Modules 1–12 output. It does not score risk, decide readiness, or
invent task links.
"""

from __future__ import annotations

from collections.abc import Callable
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
from app.change_intelligence.providers.hybrid_mapping import HybridMappedProjectTaskProvider
from app.change_intelligence.providers.hybrid_runtime import (
    require_hybrid_github_client,
    require_hybrid_repository,
)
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
    "Team 2 (project / task) remains mock-backed; PR→task links come only from the explicit hybrid mapping configuration.",
    "GitHub pull requests, repository snapshots (Contents/Trees), and Checks are live.",
    "Historical reliability and some validation-record fixtures may remain mock.",
    "Live GitHub actors are never treated as Team 1 employees.",
]

# Mode-aware cache so mock and hybrid results do not overwrite each other when
# concurrent UI requests select different data modes.
_cache: dict[tuple[object, ...], PocDashboardResponse] = {}


def _cache_tuple(
    mode: CiDataMode,
    repository: str | None,
    pull_request_number: int | None,
) -> tuple[object, ...]:
    return (mode, repository or "", pull_request_number or 0)


async def get_poc_dashboard(
    *,
    refresh: bool = False,
    repository: str | None = None,
    pull_request_number: int | None = None,
    data_mode: CiDataMode | None = None,
) -> PocDashboardResponse:
    mode = data_mode or resolve_ci_data_mode(get_settings())
    key = _cache_tuple(mode, repository, pull_request_number)
    if not refresh and key in _cache:
        return _cache[key]
    dashboard = await build_poc_dashboard(
        data_mode=mode,
        repository=repository,
        pull_request_number=pull_request_number,
    )
    _cache[key] = dashboard
    return dashboard


def clear_poc_dashboard_cache() -> None:
    """Test helper — drop the in-process dashboard cache."""
    _cache.clear()


async def build_poc_dashboard(
    records: CheckoutSourceRecords | None = None,
    *,
    store: object | None = None,
    clock: Callable[[], datetime] | None = None,
    data_mode: CiDataMode | None = None,
    repository: str | None = None,
    pull_request_number: int | None = None,
    github_client: GitHubClient | None = None,
) -> PocDashboardResponse:
    """Run Modules 1–12 for the selected pull requests in the active data mode."""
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
        )
    return await _build_mock_dashboard(
        records=records,
        store=store,
        clock=clock,
        repository=repository,
        pull_request_number=pull_request_number,
    )


async def _build_mock_dashboard(
    *,
    records: CheckoutSourceRecords | None,
    store: object | None,
    clock: Callable[[], datetime] | None,
    repository: str | None,
    pull_request_number: int | None,
) -> PocDashboardResponse:
    provenance = describe_data_mode("mock", world="poc", github_live=False)
    source = records if records is not None else build_checkout_source_records()
    pipeline = create_acceptance_pipeline(
        llm=build_llm_service(),
        records=source,
        store=store,
        clock=clock,
        data_mode="mock",
    )
    repository_id = source.repository.repository_id
    repo_name = source.repository.full_name
    numbers = sorted(source.pull_requests)
    if pull_request_number is not None:
        numbers = [n for n in numbers if n == pull_request_number]
    if repository and repository.strip() and repository.strip() != repo_name:
        numbers = []
    rows: list[PocPullRequest] = []
    for number in numbers:
        result = await pipeline.run(
            AcceptancePipelineRequest(
                repository_id=repository_id,
                pull_request_number=number,
                pull_request_id=pull_request_id_for(number),
                base_revision=source.base_revision,
                head_revision=source.pull_requests[number].head_revision,
            )
        )
        rows.append(_present(result))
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
) -> PocDashboardResponse:
    hybrid_repo = require_hybrid_repository(settings)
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
        selected_repo = hybrid_repo
    if selected_repo != hybrid_repo:
        # Hybrid allowlist is a single dedicated repository; reject other names clearly.
        from app.change_intelligence.providers.hybrid_runtime import HybridConfigurationError

        raise HybridConfigurationError(
            f"Hybrid mode is limited to CI_HYBRID_REPOSITORY={hybrid_repo!r}; "
            f"requested repository={selected_repo!r}."
        )

    owns_client = github_client is None
    client = github_client or require_hybrid_github_client(settings)
    providers, provenance = create_providers_for_data_mode(
        "hybrid",
        world="poc",
        records=records if records is not None else build_checkout_source_records(),
        settings=settings,
        github_client=client,
    )
    try:
        pipeline = create_acceptance_pipeline(
            llm=build_llm_service(),
            records=records if records is not None else build_checkout_source_records(),
            store=store,
            clock=clock,
            data_mode="hybrid",
            github_client=client,
        )
        repository_id = repository_id_for(hybrid_repo)
        listed = await providers.pull_request.list_pull_requests(repository_id)
        available_numbers = sorted({item.number for item in listed})
        evidence_limitations = list(_HYBRID_EVIDENCE_LIMITATIONS)
        # Unfiltered hybrid must not run Modules 1–12 for every open PR (rate
        # limits / long wall time). Require an explicit PR, or analyse one
        # prefer-mapped candidate so selection UI still has a row.
        if pull_request_number is not None:
            targets = [n for n in available_numbers if n == pull_request_number]
        elif available_numbers:
            mapped_numbers: list[int] = []
            project_task = providers.project_task
            if isinstance(project_task, HybridMappedProjectTaskProvider):
                mapped_numbers = sorted(
                    {
                        entry.pull_request_number
                        for entry in project_task.mapping.entries
                        if entry.pull_request_number in available_numbers
                    }
                )
            chosen = mapped_numbers[0] if mapped_numbers else available_numbers[0]
            targets = [chosen]
            evidence_limitations.append(
                "Unfiltered hybrid dashboard analyses one pull request only "
                f"(#{chosen}); select a pull request filter to analyse a different PR. "
                "Modules 1–12 are not run for every open PR."
            )
        else:
            targets = []

        rows: list[PocPullRequest] = []
        for number in targets:
            bundle = await providers.pull_request.get_pull_request_bundle(
                repository_id, number
            )
            if bundle is None:
                continue
            result = await pipeline.run(
                AcceptancePipelineRequest(
                    repository_id=repository_id,
                    pull_request_number=number,
                    pull_request_id=live_pull_request_id_for(hybrid_repo, number),
                    base_revision=bundle.base.commit_sha,
                    head_revision=bundle.head.commit_sha,
                )
            )
            rows.append(_present(result))
        return _finalize_dashboard(
            rows=rows,
            provenance=provenance,
            selection=PocDashboardSelection(
                repository=hybrid_repo,
                pull_request_number=pull_request_number,
                available_repositories=[hybrid_repo],
                available_pull_request_numbers=available_numbers,
            ),
            evidence_limitations=evidence_limitations,
        )
    finally:
        if owns_client:
            await client.aclose()


def _finalize_dashboard(
    *,
    rows: list[PocPullRequest],
    provenance,
    selection: PocDashboardSelection,
    evidence_limitations: list[str],
) -> PocDashboardResponse:
    generated = [row.report_generated_at for row in rows if row.report_generated_at is not None]
    runs = [row.last_run_at for row in rows if row.last_run_at is not None]
    return PocDashboardResponse(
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
        state=pull_request.state if pull_request is not None else None,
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
        return PocScopeView(
            other_tasks=related,
            declared_task_dependencies=declared,
            semantic=semantic,
        )
    overall = analysis.overall
    functional = {
        item.requirement_id: item.statement
        for item in [*overall.requirements_covered, *overall.requirements_not_demonstrably_covered]
    }
    return PocScopeView(
        within_scope=overall.overall_scope_classification.value,
        summary=overall.summary,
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
    symbol_names = {
        item.stable_key: item.qualname or item.name
        for item in impact.change_summary.symbol_changes
    }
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
        rows.append(
            PocSemanticRequirementView(
                statement=item.statement,
                classification=item.classification.value,
                certainty=item.certainty.value,
                explanation=item.explanation,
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
            )
        )
    return PocSemanticScopeView(
        available=bool(rows) or semantic.evaluated_requirement_count >= 0,
        overall=semantic.overall_classification.value,
        summary=semantic.summary.explanation,
        requirements=rows,
    )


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
        dimensions=[
            PocRiskDimension(
                dimension=item.dimension.value,
                score=item.score,
                scored=item.scored,
                status=item.status.value,
                explanation=item.explanation,
                reasons=[factor.summary for factor in item.factors],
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

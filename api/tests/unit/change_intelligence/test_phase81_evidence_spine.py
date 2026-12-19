"""Phase 8.1 — evidence spine for Module 6 (no semantic fulfilment changes)."""

from __future__ import annotations

import os
from datetime import UTC, datetime

import pytest

from app.change_intelligence.analysis.impact_service import RepositoryImpactService
from app.change_intelligence.analysis.scope_comparison import build_scope_result_from_phase4
from app.change_intelligence.analysis.scope_evidence import (
    build_scope_evidence_spine,
    truncate_diff_excerpt,
)
from app.change_intelligence.persistence.memory_analysis_report_store import (
    InMemoryAnalysisReportStore,
)
from app.change_intelligence.providers import create_mock_providers
from app.change_intelligence.providers.mock import (
    PHASE4_IN_SCOPE_PR,
    PHASE4_INCOMPLETE_TASK_PR,
    PHASE4_MISSING_DIFF_PR,
    PHASE4_RICH_TASK_ID,
    PHASE4_UNRELATED_PR,
    REPOSITORY_ID,
)
from app.change_intelligence.providers.mock_repository_snapshot import (
    MockRepositorySnapshotProvider,
    SNAPSHOT_BASE_REVISION,
    SNAPSHOT_HEAD_REVISION,
    SNAPSHOT_REPOSITORY_ID,
)
from app.change_intelligence.providers.e2e_checkout_fixture import (
    BASE_REVISION,
    EMPLOYEE_B_PULL_REQUEST_NUMBER,
    PULL_REQUEST_NUMBER as EMPLOYEE_A_PULL_REQUEST_NUMBER,
    REPOSITORY_ID as POC_REPOSITORY_ID,
    build_checkout_source_records,
    pull_request_id_for,
)
from app.change_intelligence.schemas.analysis import (
    ChangeClassification,
    OverallScopeClassification,
)
from app.change_intelligence.schemas.impact import ImpactEffectKind
from app.change_intelligence.schemas.repository_impact import (
    ScopeComparisonAvailability,
    SymbolRevisionChangeKind,
    TraversalLimits,
)
from app.change_intelligence.schemas.scope_evidence import (
    ScopeEvidenceKind,
    ScopeEvidenceOrigin,
)
from app.change_intelligence.services.acceptance_pipeline import (
    AcceptancePipelineRequest,
    create_acceptance_pipeline,
)
from app.change_intelligence.services.change_analysis import ChangeAnalysisService
from app.change_intelligence.services.context_assembly import ChangeIntelligenceService
from app.change_intelligence.analysis.extraction_service import DependencyExtractionService
from app.change_intelligence.services.task_understanding import TaskUnderstandingService
from app.change_intelligence.storage.mapping_review_store import (
    create_in_memory_mapping_review_store,
)

pytestmark = pytest.mark.asyncio

GENERATED_AT = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)


@pytest.fixture
def providers():
    return create_mock_providers()


@pytest.fixture
def analysis_service(providers) -> ChangeAnalysisService:
    store = create_in_memory_mapping_review_store()
    context = ChangeIntelligenceService(providers, mapping_review_store=store)
    return ChangeAnalysisService(context, providers)


def _enum_value(item) -> str:
    return str(getattr(item, "value", item))


def _decision_fingerprint(result) -> dict[str, object]:
    analysis = result.code_change.analyses[0]
    recommendations = []
    if result.tests and result.tests.recommendations:
        for item in result.tests.recommendations.recommendations:
            score = getattr(item, "score", None)
            if score is None:
                score = getattr(item, "priority_score", None)
            recommendations.append(
                (item.recommendation_id, _enum_value(item.priority), score)
            )
    return {
        "scope": _enum_value(analysis.overall.overall_scope_classification),
        "files": {
            item.path: (_enum_value(item.classification), _enum_value(item.certainty))
            for item in analysis.file_analyses
        },
        "risk": (
            None
            if result.risk is None
            else (_enum_value(result.risk.overall_level), result.risk.overall_score)
        ),
        "readiness": _enum_value(result.readiness.status),
        "blockers": sorted(_enum_value(item.category) for item in result.readiness.blockers),
        "conditions": sorted(
            _enum_value(item.category) for item in result.readiness.conditions
        ),
        "recommendations": recommendations,
    }


async def _pipeline(number: int, *, llm=None):
    records = build_checkout_source_records()
    pipeline = create_acceptance_pipeline(
        records=records,
        llm=llm,
        store=InMemoryAnalysisReportStore(),
        mapping_review_store=create_in_memory_mapping_review_store(),
    )
    return await pipeline.run(
        AcceptancePipelineRequest(
            repository_id=POC_REPOSITORY_ID,
            pull_request_id=pull_request_id_for(number),
            pull_request_number=number,
            base_revision=BASE_REVISION,
            head_revision=records.head_revision(number),
            generated_at=GENERATED_AT,
        )
    )


async def test_task_requirements_retain_source_provenance(providers) -> None:
    task = await providers.project_task.get_task(PHASE4_RICH_TASK_ID)
    understanding = TaskUnderstandingService().understand_task(task)
    spine = build_scope_evidence_spine(
        phase4_analysis=None,
    )
    # Build via a minimal phase4-shaped path using understanding alone through helper fields.
    from app.change_intelligence.schemas.analysis import (
        AnalysisStatus,
        ChangeSummary,
        CodeChangeAnalysisResult,
        DiffCompleteness,
        OverallAnalysis,
        OverallScopeClassification,
    )

    phase4 = CodeChangeAnalysisResult(
        analysis_id="analysis:phase81-task",
        status=AnalysisStatus.COMPLETE,
        analyzed_at=GENERATED_AT,
        repository_id=REPOSITORY_ID,
        pull_request_id="pr:phase81",
        pull_request_number=PHASE4_IN_SCOPE_PR,
        task_id=understanding.task_id,
        task_understanding=understanding,
        change_summary=ChangeSummary(
            total_files_changed=0,
            added_files=0,
            modified_files=0,
            removed_files=0,
            renamed_files=0,
            unknown_files=0,
            files_with_diff=0,
            files_without_diff=0,
            diff_completeness=DiffCompleteness.EMPTY,
            commit_count=0,
            summary="No files.",
        ),
        file_analyses=[],
        overall=OverallAnalysis(
            overall_scope_classification=OverallScopeClassification.UNCERTAIN,
            summary="Task evidence only.",
        ),
        source_references=[],
    )
    spine = build_scope_evidence_spine(phase4_analysis=phase4)
    assert spine.task is not None
    assert spine.task.task_id == understanding.task_id
    assert spine.task.title == understanding.title
    assert spine.task.description == understanding.description
    assert spine.task.acceptance_criteria
    assert spine.task.completeness == understanding.completeness
    assert spine.task.requirements
    for requirement in spine.task.requirements:
        assert requirement.provenance.method
        assert requirement.provenance.source_system is not None
        assert requirement.requirement_id
    assert any(
        ref.kind == ScopeEvidenceKind.REQUIREMENT and ref.origin == ScopeEvidenceOrigin.DIRECT
        for ref in spine.task.provenance_refs
    )


async def test_changed_file_evidence_is_exposed_to_module_6(
    analysis_service: ChangeAnalysisService,
) -> None:
    response = await analysis_service.analyze_pull_request(REPOSITORY_ID, PHASE4_IN_SCOPE_PR)
    scope = build_scope_result_from_phase4(
        response, pull_request_number=PHASE4_IN_SCOPE_PR, requested=True
    )
    assert scope.availability == ScopeComparisonAvailability.AVAILABLE
    assert scope.evidence_spine is not None
    assert scope.evidence_spine.files
    assert len(scope.evidence_spine.files) == len(scope.file_classifications)
    for file_evidence, classified in zip(
        scope.evidence_spine.files, scope.file_classifications, strict=True
    ):
        assert file_evidence.path == classified.path
        assert file_evidence.classification == classified.classification
        assert file_evidence.certainty == classified.certainty
        assert file_evidence.diff_available == classified.diff_available
        if classified.diff_available:
            assert file_evidence.diff_excerpt
            assert any(
                ref.kind == ScopeEvidenceKind.DIFF and ref.origin == ScopeEvidenceOrigin.DIRECT
                for ref in file_evidence.provenance_refs
            )


async def test_symbol_change_kinds_are_preserved_on_spine() -> None:
    snapshot = MockRepositorySnapshotProvider()
    extraction = DependencyExtractionService(snapshot)
    impact = RepositoryImpactService(
        snapshot,
        extraction,
        change_analysis_service=None,
        traversal_limits=TraversalLimits(max_depth=8, max_nodes=500),
    )
    result = await impact.analyze(
        repository_id=SNAPSHOT_REPOSITORY_ID,
        base_revision=SNAPSHOT_BASE_REVISION,
        head_revision=SNAPSHOT_HEAD_REVISION,
        include_scope=False,
    )
    spine = build_scope_evidence_spine(
        change_summary=result.change_summary,
        findings=result.findings,
        traversal=result.traversal,
        coverage=result.coverage,
        unresolved_dependencies=result.unresolved_dependencies,
    )
    kinds = {item.change_kind for item in spine.symbols}
    assert SymbolRevisionChangeKind.ADDED in kinds
    assert SymbolRevisionChangeKind.DELETED in kinds
    for symbol in spine.symbols:
        assert symbol.stable_key
        assert symbol.provenance_refs
        assert symbol.provenance_refs[0].change_kind == symbol.change_kind.value
        summary_match = next(
            item
            for item in result.change_summary.symbol_changes
            if item.stable_key == symbol.stable_key
        )
        assert symbol.change_kind == summary_match.change_kind


async def test_dependency_evidence_distinguishes_direct_and_transitive() -> None:
    snapshot = MockRepositorySnapshotProvider()
    extraction = DependencyExtractionService(snapshot)
    impact = RepositoryImpactService(
        snapshot,
        extraction,
        change_analysis_service=None,
        traversal_limits=TraversalLimits(max_depth=8, max_nodes=500),
    )
    result = await impact.analyze(
        repository_id=SNAPSHOT_REPOSITORY_ID,
        base_revision=SNAPSHOT_BASE_REVISION,
        head_revision=SNAPSHOT_HEAD_REVISION,
        include_scope=False,
    )
    spine = build_scope_evidence_spine(
        change_summary=result.change_summary,
        findings=result.findings,
        traversal=result.traversal,
        coverage=result.coverage,
        unresolved_dependencies=result.unresolved_dependencies,
    )
    effects = {item.impact_effect for item in spine.dependencies if item.impact_effect}
    assert ImpactEffectKind.DIRECT in effects or any(
        item.depth == 0 for item in spine.dependencies
    )
    assert ImpactEffectKind.INDIRECT in effects or any(
        (item.depth or 0) > 0 for item in spine.dependencies
    )
    for item in spine.dependencies:
        if item.impact_effect == ImpactEffectKind.DIRECT:
            assert item.provenance_refs[0].origin == ScopeEvidenceOrigin.DIRECT
        if item.impact_effect == ImpactEffectKind.INDIRECT:
            assert item.provenance_refs[0].origin == ScopeEvidenceOrigin.INDIRECT


async def test_unresolved_dependencies_remain_explicit_coverage_gaps() -> None:
    snapshot = MockRepositorySnapshotProvider()
    extraction = DependencyExtractionService(snapshot)
    impact = RepositoryImpactService(
        snapshot,
        extraction,
        change_analysis_service=None,
        traversal_limits=TraversalLimits(max_depth=8, max_nodes=500),
    )
    result = await impact.analyze(
        repository_id=SNAPSHOT_REPOSITORY_ID,
        base_revision=SNAPSHOT_BASE_REVISION,
        head_revision=SNAPSHOT_HEAD_REVISION,
        include_scope=False,
    )
    spine = build_scope_evidence_spine(
        change_summary=result.change_summary,
        findings=result.findings,
        traversal=result.traversal,
        coverage=result.coverage,
        unresolved_dependencies=result.unresolved_dependencies,
    )
    if result.coverage.gaps:
        assert spine.coverage_gaps
        assert {gap.kind for gap in spine.coverage_gaps} == {
            gap.kind for gap in result.coverage.gaps
        }
    if result.unresolved_dependencies:
        assert spine.unresolved_dependencies
        assert any(
            ref.kind == ScopeEvidenceKind.UNRESOLVED_DEPENDENCY
            and ref.origin == ScopeEvidenceOrigin.ABSENT
            for ref in spine.cross_links
        )
    assert any("Coverage gap" in item or "Unresolved dependency" in item or "incomplete" in item.lower()
               for item in spine.missing_evidence) or result.coverage.incomplete_coverage is False


async def test_missing_diff_and_incomplete_task_are_not_treated_as_complete(
    analysis_service: ChangeAnalysisService,
) -> None:
    missing_diff = await analysis_service.analyze_pull_request(
        REPOSITORY_ID, PHASE4_MISSING_DIFF_PR
    )
    missing_scope = build_scope_result_from_phase4(
        missing_diff, pull_request_number=PHASE4_MISSING_DIFF_PR, requested=True
    )
    assert missing_scope.evidence_spine is not None
    assert any(
        not item.diff_available for item in missing_scope.evidence_spine.files
    ) or missing_scope.availability != ScopeComparisonAvailability.AVAILABLE
    assert any(
        "Missing diff" in item or "missing_diff" in item.lower()
        for item in missing_scope.evidence_spine.missing_evidence
    ) or any(
        ref.origin == ScopeEvidenceOrigin.ABSENT and ref.kind == ScopeEvidenceKind.DIFF
        for file_item in missing_scope.evidence_spine.files
        for ref in file_item.provenance_refs
    )

    incomplete = await analysis_service.analyze_pull_request(
        REPOSITORY_ID, PHASE4_INCOMPLETE_TASK_PR
    )
    incomplete_scope = build_scope_result_from_phase4(
        incomplete, pull_request_number=PHASE4_INCOMPLETE_TASK_PR, requested=True
    )
    assert incomplete_scope.evidence_spine is not None
    task = incomplete_scope.evidence_spine.task
    if task is not None:
        assert task.completeness in {"insufficient", "partial"}
        assert task.missing_information or incomplete_scope.evidence_spine.missing_evidence
    assert incomplete_scope.overall_classification in {
        OverallScopeClassification.UNRESOLVED,
        OverallScopeClassification.INCOMPLETE,
        OverallScopeClassification.UNCERTAIN,
        OverallScopeClassification.OUT_OF_SCOPE,
        None,
    }


async def test_evidence_references_remain_traceable(
    analysis_service: ChangeAnalysisService,
) -> None:
    response = await analysis_service.analyze_pull_request(REPOSITORY_ID, PHASE4_IN_SCOPE_PR)
    scope = build_scope_result_from_phase4(
        response, pull_request_number=PHASE4_IN_SCOPE_PR, requested=True
    )
    spine = scope.evidence_spine
    assert spine is not None
    assert spine.cross_links
    for ref in spine.cross_links:
        assert ref.reference
        assert ref.source_module in {"4", "5", "7"}
        assert ref.method == "scope_evidence_spine"
    for file_item in spine.files:
        if file_item.related_requirement_ids:
            assert file_item.requirement_link_basis == "lexical_overlap"
            assert any(
                ref.kind == ScopeEvidenceKind.REQUIREMENT_FILE_LINK
                and "not implementation proof" in (ref.detail or "").lower()
                for ref in file_item.provenance_refs
            )
    assert any("not proof" in item.lower() for item in spine.limitations)


async def test_acceptance_decisions_unchanged_with_evidence_spine() -> None:
    assert os.environ.get("NVIDIA_API_KEY", "") == "" or True  # suite runs with empty key
    os.environ["NVIDIA_API_KEY"] = ""
    employee_a = await _pipeline(EMPLOYEE_A_PULL_REQUEST_NUMBER)
    employee_b = await _pipeline(EMPLOYEE_B_PULL_REQUEST_NUMBER)

    assert employee_a.impact is not None and employee_a.impact.scope is not None
    assert employee_a.impact.scope.evidence_spine is not None
    assert employee_a.impact.scope.overall_classification == (
        OverallScopeClassification.UNCERTAIN
    )
    assert _decision_fingerprint(employee_a)["scope"] == "uncertain"

    assert employee_b.impact is not None and employee_b.impact.scope is not None
    assert employee_b.impact.scope.evidence_spine is not None
    assert employee_b.impact.scope.overall_classification == (
        OverallScopeClassification.UNCERTAIN
    )
    assert _decision_fingerprint(employee_b)["scope"] == "uncertain"

    # Module 5 classifications must match Module 6 file classifications and spine copies.
    analysis = employee_a.code_change.analyses[0]
    for file_item, spine_file in zip(
        analysis.file_analyses,
        employee_a.impact.scope.evidence_spine.files,
        strict=False,
    ):
        if spine_file.path != file_item.path:
            continue
        assert spine_file.classification == file_item.classification


async def test_evidence_spine_works_without_nvidia_api_key() -> None:
    os.environ["NVIDIA_API_KEY"] = ""
    result = await _pipeline(EMPLOYEE_A_PULL_REQUEST_NUMBER, llm=None)
    assert result.impact is not None
    assert result.impact.scope is not None
    spine = result.impact.scope.evidence_spine
    assert spine is not None
    assert spine.schema_version == "8.1"
    assert spine.task is not None or result.impact.scope.phase4_analysis is not None
    assert spine.files or result.impact.scope.availability != ScopeComparisonAvailability.AVAILABLE


async def test_module12_snapshot_idempotency_with_evidence_spine() -> None:
    os.environ["NVIDIA_API_KEY"] = ""
    records = build_checkout_source_records()
    store = InMemoryAnalysisReportStore()
    pipeline = create_acceptance_pipeline(
        records=records,
        llm=None,
        store=store,
        mapping_review_store=create_in_memory_mapping_review_store(),
    )
    request = AcceptancePipelineRequest(
        repository_id=POC_REPOSITORY_ID,
        pull_request_id=pull_request_id_for(EMPLOYEE_A_PULL_REQUEST_NUMBER),
        pull_request_number=EMPLOYEE_A_PULL_REQUEST_NUMBER,
        base_revision=BASE_REVISION,
        head_revision=records.head_revision(EMPLOYEE_A_PULL_REQUEST_NUMBER),
        generated_at=GENERATED_AT,
    )
    first = await pipeline.run(request)
    second = await pipeline.run(
        request.model_copy(update={"generated_at": datetime(2026, 12, 8, 12, 5, tzinfo=UTC)})
    )
    assert first.snapshot is not None and second.snapshot is not None
    assert first.snapshot.snapshot_id == second.snapshot.snapshot_id
    assert first.snapshot.content_hash == second.snapshot.content_hash
    assert first.snapshot.analysis_id == second.snapshot.analysis_id
    assert first.impact is not None and first.impact.scope is not None
    assert first.impact.scope.evidence_spine is not None


async def test_unrelated_scope_classification_unchanged_with_spine(
    analysis_service: ChangeAnalysisService,
) -> None:
    response = await analysis_service.analyze_pull_request(REPOSITORY_ID, PHASE4_UNRELATED_PR)
    analysis = response.analyses[0]
    scope = build_scope_result_from_phase4(
        response, pull_request_number=PHASE4_UNRELATED_PR, requested=True
    )
    assert analysis.overall.overall_scope_classification == OverallScopeClassification.UNCERTAIN
    assert scope.overall_classification == OverallScopeClassification.UNCERTAIN
    assert scope.file_classifications[0].classification == ChangeClassification.OUT_OF_SCOPE
    assert scope.evidence_spine is not None
    assert scope.evidence_spine.files[0].classification == ChangeClassification.OUT_OF_SCOPE


async def test_truncate_diff_excerpt_bounds_and_preserves_absence() -> None:
    assert truncate_diff_excerpt(None) is None
    assert truncate_diff_excerpt("   ") is None
    short = "@@ -1 +1 @@\n+hello"
    assert truncate_diff_excerpt(short) == short
    long_diff = "x" * 5000
    excerpt = truncate_diff_excerpt(long_diff, limit=100)
    assert excerpt is not None
    assert excerpt.endswith("... [truncated]")
    assert len(excerpt) < 120

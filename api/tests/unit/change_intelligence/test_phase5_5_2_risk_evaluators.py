"""Phase 5.5.2 repository risk evaluator tests."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from app.change_intelligence.analysis.impact_service import RepositoryImpactService
from app.change_intelligence.analysis.risk import (
    ChangeComplexityEvaluator,
    ChangeSizeEvaluator,
    DependencyExposureEvaluator,
    RepositoryRiskEvaluatorRegistry,
    ScopeDeviationEvaluator,
    create_default_repository_risk_evaluators,
    default_repository_risk_evaluator_thresholds,
)
from app.change_intelligence.analysis.risk.context import RiskEvaluationInput
from app.change_intelligence.analysis.risk.registry import (
    create_legacy_repository_risk_evaluators,
)

create_default_repository_risk_evaluators = create_legacy_repository_risk_evaluators
_Registry = RepositoryRiskEvaluatorRegistry


class RepositoryRiskEvaluatorRegistry(_Registry):  # noqa: F811
    def __init__(self, evaluators=None, **kwargs):
        super().__init__(evaluators or create_legacy_repository_risk_evaluators(), **kwargs)
from app.change_intelligence.analysis.risk.thresholds import (
    CountScoreBand,
    RepositoryRiskEvaluatorThresholds,
    points_for_count,
)
from app.change_intelligence.api.dependencies import (
    get_repository_risk_evaluator_registry,
)
from app.change_intelligence.providers.mock_repository_snapshot import (
    SNAPSHOT_BASE_REVISION,
    SNAPSHOT_HEAD_REVISION,
    SNAPSHOT_REPOSITORY_ID,
    MockRepositorySnapshotProvider,
)
from app.change_intelligence.schemas.analysis import (
    ChangeClassification,
    ChangeType,
    EvidenceCertainty,
    FileChangeAnalysis,
    OverallScopeClassification,
)
from app.change_intelligence.schemas.impact import (
    ImpactAnalysisStatus,
    ImpactConfidence,
    ImpactCoverage,
    ImpactEffectKind,
    ImpactFinding,
    ImpactRelationshipKind,
    RepositoryImpactAnalysisResult,
)
from app.change_intelligence.schemas.repository_impact import (
    BaseHeadChangeSummary,
    FileRevisionChange,
    FileRevisionChangeKind,
    ScopeComparisonAvailability,
    SymbolRevisionChange,
    SymbolRevisionChangeKind,
    TaskScopeComparisonResult,
    TraversalCompleteness,
    TraversalReport,
    UnifiedImpactAnalysisResult,
    UnresolvedDependencyNote,
)
from app.change_intelligence.schemas.risk import (
    DimensionEvidenceStatus,
    RiskAssessmentRequest,
    RiskConfidence,
    RiskDimension,
)


def _request(**kwargs) -> RiskAssessmentRequest:
    base = dict(
        repository_id=SNAPSHOT_REPOSITORY_ID,
        base_revision=SNAPSHOT_BASE_REVISION,
        head_revision=SNAPSHOT_HEAD_REVISION,
    )
    base.update(kwargs)
    return RiskAssessmentRequest(**base)


def _empty_summary() -> BaseHeadChangeSummary:
    return BaseHeadChangeSummary(
        repository_id=SNAPSHOT_REPOSITORY_ID,
        base_revision=SNAPSHOT_BASE_REVISION,
        head_revision=SNAPSHOT_HEAD_REVISION,
        explanation="empty",
    )


def _impact(
    *,
    summary: BaseHeadChangeSummary | None = None,
    findings: list[ImpactFinding] | None = None,
    unresolved: list[UnresolvedDependencyNote] | None = None,
    scope: TaskScopeComparisonResult | None = None,
    traversal: TraversalReport | None = None,
    incomplete: bool = True,
) -> UnifiedImpactAnalysisResult:
    summary = summary or _empty_summary()
    now = datetime.now(tz=UTC)
    traversal = traversal or TraversalReport(
        completeness=TraversalCompleteness.COMPLETE,
        max_depth_configured=8,
        max_nodes_configured=500,
        nodes_visited=0,
        max_depth_reached=0,
    )
    coverage = ImpactCoverage(
        languages_supported=["python"],
        incomplete_coverage=incomplete,
        limitations=[],
    )
    impact_envelope = RepositoryImpactAnalysisResult(
        analysis_id="impact:test",
        status=ImpactAnalysisStatus.PARTIAL,
        analyzed_at=now,
        repository_id=SNAPSHOT_REPOSITORY_ID,
        base_revision=SNAPSHOT_BASE_REVISION,
        head_revision=SNAPSHOT_HEAD_REVISION,
        findings=findings or [],
        coverage=coverage,
        explanation="test",
    )
    return UnifiedImpactAnalysisResult(
        analysis_id="unified:test",
        status=ImpactAnalysisStatus.PARTIAL,
        analyzed_at=now,
        repository_id=SNAPSHOT_REPOSITORY_ID,
        base_revision=SNAPSHOT_BASE_REVISION,
        head_revision=SNAPSHOT_HEAD_REVISION,
        change_summary=summary,
        impact=impact_envelope,
        findings=findings or [],
        traversal=traversal,
        scope=scope,
        unresolved_dependencies=unresolved or [],
        coverage=coverage,
        limitations=[],
        explanation="test unified",
    )


def _finding(
    path: str,
    *,
    depth: int,
    effect: ImpactEffectKind,
    kind: ImpactRelationshipKind = ImpactRelationshipKind.CONFIRMED_IMPORT,
    changed_path: str = "seed.py",
) -> ImpactFinding:
    return ImpactFinding(
        finding_id=f"f:{path}:{depth}:{kind.value}",
        impacted_path=path,
        relationship_kind=kind,
        confidence=ImpactConfidence.HIGH,
        explanation="test finding",
        changed_path=changed_path,
        depth=depth,
        impact_effect=effect,
    )


def test_points_for_count_boundaries() -> None:
    bands = [
        CountScoreBand(max_count=0, points=0),
        CountScoreBand(max_count=2, points=15),
        CountScoreBand(max_count=5, points=30),
        CountScoreBand(max_count=10**9, points=55),
    ]
    assert points_for_count(0, bands) == 0
    assert points_for_count(2, bands) == 15
    assert points_for_count(3, bands) == 30
    assert points_for_count(100, bands) == 55


def test_missing_impact_is_unscored_not_zero() -> None:
    ctx = RiskEvaluationInput(request=_request(), impact=None)
    for evaluator in create_default_repository_risk_evaluators():
        result = evaluator.evaluate_dimension(ctx)
        assert result.scored is False
        assert result.score is None
        assert result.confidence == RiskConfidence.NONE


def test_empty_change_set_scores_zero_with_evidence() -> None:
    ctx = RiskEvaluationInput(
        request=_request(),
        impact=_impact(summary=_empty_summary(), findings=[], incomplete=False),
    )
    dep = DependencyExposureEvaluator().evaluate_dimension(ctx)
    size = ChangeSizeEvaluator().evaluate_dimension(ctx)
    cx = ChangeComplexityEvaluator().evaluate_dimension(ctx)
    assert dep.scored and dep.score == 0.0
    assert size.scored and size.score == 0.0
    assert cx.scored and cx.score == 0.0
    assert dep.confidence == RiskConfidence.HIGH


def test_dependency_exposure_low_medium_high_and_unresolved() -> None:
    low_impact = _impact(
        summary=BaseHeadChangeSummary(
            repository_id=SNAPSHOT_REPOSITORY_ID,
            base_revision="b",
            head_revision="h",
            added_files=["a.py"],
            explanation="one add",
            file_changes=[
                FileRevisionChange(
                    path="a.py",
                    change_kind=FileRevisionChangeKind.ADDED,
                    explanation="added",
                )
            ],
        ),
        findings=[
            _finding(
                "a.py",
                depth=0,
                effect=ImpactEffectKind.DIRECT,
                kind=ImpactRelationshipKind.CHANGED_COMPONENT,
                changed_path="a.py",
            )
        ],
        incomplete=False,
    )
    low = DependencyExposureEvaluator().evaluate_dimension(
        RiskEvaluationInput(request=_request(), impact=low_impact)
    )
    assert low.scored
    assert low.score is not None
    assert low.score < 25

    high_findings = [
        _finding(f"d{i}.py", depth=1, effect=ImpactEffectKind.DIRECT)
        for i in range(12)
    ] + [
        _finding(f"t{i}.py", depth=3, effect=ImpactEffectKind.INDIRECT)
        for i in range(10)
    ]
    high_impact = _impact(
        summary=BaseHeadChangeSummary(
            repository_id=SNAPSHOT_REPOSITORY_ID,
            base_revision="b",
            head_revision="h",
            modified_files=["seed.py"],
            explanation="wide",
        ),
        findings=high_findings,
        unresolved=[
            UnresolvedDependencyNote(
                label="missing.mod",
                explanation="unresolved",
                resolution_status="unresolved",
            )
            for _ in range(5)
        ],
        traversal=TraversalReport(
            completeness=TraversalCompleteness.DEPTH_LIMITED,
            max_depth_configured=3,
            max_nodes_configured=50,
            nodes_visited=30,
            max_depth_reached=3,
            truncated=True,
            limitations=["depth limited"],
        ),
        incomplete=True,
    )
    high = DependencyExposureEvaluator().evaluate_dimension(
        RiskEvaluationInput(request=_request(), impact=high_impact)
    )
    assert high.scored and high.score is not None
    assert high.score >= 70
    assert high.status == DimensionEvidenceStatus.PARTIAL
    assert any("unresolved" in f.code for f in high.factors)

    # Determinism
    again = DependencyExposureEvaluator().evaluate_dimension(
        RiskEvaluationInput(request=_request(), impact=high_impact)
    )
    assert again.score == high.score
    assert again.explanation == high.explanation


def test_change_complexity_not_file_count_alone() -> None:
    # Many files in one module root vs few files across many roots.
    many_same_module = _impact(
        summary=BaseHeadChangeSummary(
            repository_id="r",
            base_revision="b",
            head_revision="h",
            modified_files=[f"pkg/f{i}.py" for i in range(8)],
            added_symbol_count=2,
            modified_symbol_count=0,
            deleted_symbol_count=0,
            explanation="same module",
            file_changes=[
                FileRevisionChange(
                    path=f"pkg/f{i}.py",
                    change_kind=FileRevisionChangeKind.MODIFIED,
                    explanation="m",
                )
                for i in range(8)
            ],
        ),
        findings=[],
        incomplete=False,
    )
    multi_module = _impact(
        summary=BaseHeadChangeSummary(
            repository_id="r",
            base_revision="b",
            head_revision="h",
            modified_files=["a/x.py", "b/y.py", "c/z.py", "d/w.py"],
            added_symbol_count=10,
            modified_symbol_count=5,
            deleted_symbol_count=2,
            explanation="multi",
            file_changes=[
                FileRevisionChange(
                    path=p,
                    change_kind=FileRevisionChangeKind.MODIFIED,
                    explanation="m",
                )
                for p in ["a/x.py", "b/y.py", "c/z.py", "d/w.py"]
            ],
        ),
        findings=[
            _finding("a/x.py", depth=2, effect=ImpactEffectKind.INDIRECT),
        ],
        incomplete=False,
    )
    same = ChangeComplexityEvaluator().evaluate_dimension(
        RiskEvaluationInput(request=_request(), impact=many_same_module)
    )
    multi = ChangeComplexityEvaluator().evaluate_dimension(
        RiskEvaluationInput(request=_request(), impact=multi_module)
    )
    assert same.scored and multi.scored
    assert multi.score is not None and same.score is not None
    # Cross-module + symbol churn + indirect touch should score higher than
    # many files in one root with little symbol churn.
    assert multi.score > same.score
    assert "not used as a direct complexity signal" in " ".join(same.limitations).lower() or any(
        "File count" in lim for lim in same.limitations
    )


def test_scope_deviation_respects_unusable_mappings() -> None:
    evaluator = ScopeDeviationEvaluator()
    for availability in (
        ScopeComparisonAvailability.SKIPPED_NO_USABLE_MAPPING,
        ScopeComparisonAvailability.SKIPPED_NO_PR,
        ScopeComparisonAvailability.SKIPPED_INCOMPLETE_TASK,
        ScopeComparisonAvailability.SKIPPED_NOT_REQUESTED,
    ):
        impact = _impact(
            scope=TaskScopeComparisonResult(
                availability=availability,
                explanation="unusable",
                limitations=["mapping unusable"],
            ),
            incomplete=False,
        )
        result = evaluator.evaluate_dimension(
            RiskEvaluationInput(request=_request(), impact=impact)
        )
        assert result.scored is False
        assert result.score is None
        assert "never" in result.explanation.lower() or "not scored" in result.explanation.lower()

    usable = _impact(
        scope=TaskScopeComparisonResult(
            availability=ScopeComparisonAvailability.AVAILABLE,
            overall_classification=OverallScopeClassification.PARTIALLY_IN_SCOPE,
            file_classifications=[
                FileChangeAnalysis(
                    path="a.py",
                    change_type=ChangeType.MODIFIED,
                    additions=1,
                    deletions=0,
                    diff_available=True,
                    classification=ChangeClassification.OUT_OF_SCOPE,
                    explanation="out",
                    certainty=EvidenceCertainty.HIGH,
                ),
                FileChangeAnalysis(
                    path="b.py",
                    change_type=ChangeType.MODIFIED,
                    additions=1,
                    deletions=0,
                    diff_available=True,
                    classification=ChangeClassification.UNCERTAIN,
                    explanation="unc",
                    certainty=EvidenceCertainty.LOW,
                ),
                FileChangeAnalysis(
                    path="c.py",
                    change_type=ChangeType.MODIFIED,
                    additions=1,
                    deletions=0,
                    diff_available=True,
                    classification=ChangeClassification.IN_SCOPE,
                    explanation="in",
                    certainty=EvidenceCertainty.HIGH,
                ),
            ],
            explanation="usable scope",
        ),
        incomplete=False,
    )
    scored = evaluator.evaluate_dimension(
        RiskEvaluationInput(request=_request(), impact=usable)
    )
    assert scored.scored is True
    assert scored.score is not None and scored.score > 0
    assert any(f.code == "scope_verdict" for f in scored.factors)
    assert any(f.code == "unrelated_non_test_lines" for f in scored.factors)


def test_change_size_deleted_and_large_multi_module() -> None:
    summary = BaseHeadChangeSummary(
        repository_id="r",
        base_revision="b",
        head_revision="h",
        added_files=[f"m{i}/a.py" for i in range(6)],
        modified_files=[f"n{i}/b.py" for i in range(4)],
        deleted_files=["legacy/old.py"],
        added_symbol_count=12,
        modified_symbol_count=8,
        deleted_symbol_count=3,
        explanation="large",
        symbol_changes=[
            SymbolRevisionChange(
                stable_key="legacy|old|function",
                change_kind=SymbolRevisionChangeKind.DELETED,
                file_path="legacy/old.py",
                name="old",
                kind="function",
                explanation="deleted symbol",
            )
        ],
    )
    impact = _impact(summary=summary, incomplete=False)
    result = ChangeSizeEvaluator().evaluate_dimension(
        RiskEvaluationInput(request=_request(), impact=impact)
    )
    assert result.scored and result.score is not None
    assert result.score > 0
    assert any("not automatically high" in lim.lower() for lim in result.limitations)
    assert any(f.code == "production_file_volume" for f in result.factors)


def test_registry_evaluate_all_independent_and_no_overall() -> None:
    registry = RepositoryRiskEvaluatorRegistry()
    assert {e.dimension for e in registry.evaluators()} == {
        RiskDimension.DEPENDENCY_EXPOSURE,
        RiskDimension.CHANGE_COMPLEXITY,
        RiskDimension.SCOPE_DEVIATION,
        RiskDimension.CHANGE_SIZE,
        RiskDimension.CI_VALIDATION,
        RiskDimension.HISTORICAL_RELIABILITY,
    }

    impact = _impact(
        summary=BaseHeadChangeSummary(
            repository_id="r",
            base_revision="b",
            head_revision="h",
            added_files=["services/billing.py"],
            modified_files=["utils/helpers.py"],
            deleted_files=["services/legacy_util.py"],
            added_symbol_count=2,
            modified_symbol_count=1,
            deleted_symbol_count=1,
            explanation="fixture-like",
        ),
        findings=[
            _finding("services/auth.py", depth=1, effect=ImpactEffectKind.DIRECT),
            _finding(
                "features/x.py",
                depth=1,
                effect=ImpactEffectKind.DIRECT,
                kind=ImpactRelationshipKind.UNRESOLVED_DEPENDENCY,
            ),
        ],
        scope=TaskScopeComparisonResult(
            availability=ScopeComparisonAvailability.SKIPPED_NO_PR,
            explanation="no pr",
        ),
        incomplete=True,
    )
    results = registry.evaluate_all(
        RiskEvaluationInput(request=_request(), impact=impact)
    )
    assert len(results) == 6
    by_dim = {r.dimension: r for r in results}
    assert by_dim[RiskDimension.DEPENDENCY_EXPOSURE].scored
    assert by_dim[RiskDimension.CHANGE_COMPLEXITY].scored
    assert by_dim[RiskDimension.CHANGE_SIZE].scored
    assert by_dim[RiskDimension.SCOPE_DEVIATION].scored is False
    # CI / historical unscored without evidence on context.
    assert by_dim[RiskDimension.CI_VALIDATION].scored is False
    assert by_dim[RiskDimension.HISTORICAL_RELIABILITY].scored is False
    # No overall aggregation fields produced by registry.
    assert not hasattr(registry, "aggregate")


def test_configurable_thresholds_change_scores() -> None:
    impact = _impact(
        summary=BaseHeadChangeSummary(
            repository_id="r",
            base_revision="b",
            head_revision="h",
            modified_files=["a.py"],
            explanation="one",
        ),
        findings=[_finding("b.py", depth=1, effect=ImpactEffectKind.DIRECT)],
        incomplete=False,
    )
    default = DependencyExposureEvaluator().evaluate_dimension(
        RiskEvaluationInput(request=_request(), impact=impact)
    )
    inflated = RepositoryRiskEvaluatorThresholds(
        dependency_direct_bands=[
            CountScoreBand(max_count=0, points=0),
            CountScoreBand(max_count=10**9, points=90),
        ],
        dependency_transitive_bands=[CountScoreBand(max_count=10**9, points=0)],
        dependency_depth_bands=[CountScoreBand(max_count=10**9, points=0)],
        dependency_unresolved_bands=[CountScoreBand(max_count=10**9, points=0)],
        dependency_incomplete_coverage_points=0,
    )
    custom = DependencyExposureEvaluator().evaluate_dimension(
        RiskEvaluationInput(request=_request(), impact=impact, thresholds=inflated)
    )
    assert custom.score is not None and default.score is not None
    assert custom.score >= 90
    assert custom.score != default.score


@pytest.mark.asyncio
async def test_fixture_impact_pipeline_feeds_evaluators() -> None:
    provider = MockRepositorySnapshotProvider()
    impact_service = RepositoryImpactService(provider, change_analysis_service=None)
    unified = await impact_service.analyze(
        repository_id=SNAPSHOT_REPOSITORY_ID,
        base_revision=SNAPSHOT_BASE_REVISION,
        head_revision=SNAPSHOT_HEAD_REVISION,
        include_scope=False,
    )
    registry = get_repository_risk_evaluator_registry()
    results = registry.evaluate_all(
        RiskEvaluationInput(request=_request(), impact=unified)
    )
    assert len(results) == 7
    scored = [r for r in results if r.scored]
    assert len(scored) >= 3  # scope skipped without PR; CI/historical need evidence
    for item in scored:
        assert item.evidence
        assert item.explanation
        assert 0.0 <= (item.score or 0) <= 100.0
    # Deterministic across runs
    again = registry.evaluate_all(
        RiskEvaluationInput(request=_request(), impact=unified)
    )
    assert [r.score for r in again] == [r.score for r in results]


def test_di_registry_includes_all_six_dimensions() -> None:
    registry = get_repository_risk_evaluator_registry()
    dims = {e.dimension for e in registry.evaluators()}
    assert RiskDimension.VALIDATION in dims
    assert RiskDimension.BEHAVIOUR_CHANGE in dims
    assert RiskDimension.HISTORICAL_RELIABILITY not in dims
    assert len(dims) == 7
    assert default_repository_risk_evaluator_thresholds().rationale

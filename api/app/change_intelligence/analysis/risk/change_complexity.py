"""Change complexity dimension evaluator (weight 15%).

File count alone is not treated as complexity — module spread, symbol churn,
dependency-touching changes, and structural uncertainty drive the score.
"""

from __future__ import annotations

from app.change_intelligence.analysis.risk._common import (
    change_summary_evidence,
    changed_file_paths,
    evidence_id,
    factor_id,
    has_structural_change_signal,
    impact_available,
    module_roots,
    scored,
    unavailable_file_count,
    unscored,
)
from app.change_intelligence.analysis.risk.context import RiskEvaluationInput
from app.change_intelligence.analysis.risk.thresholds import points_for_count
from app.change_intelligence.schemas.impact import ImpactEffectKind
from app.change_intelligence.schemas.risk import (
    DimensionEvidenceStatus,
    DimensionRiskAssessment,
    RiskConfidence,
    RiskDimension,
    RiskEvidence,
    RiskEvidenceSourceKind,
    RiskFactor,
)


class ChangeComplexityEvaluator:
    dimension = RiskDimension.CHANGE_COMPLEXITY

    def evaluate_dimension(self, context: RiskEvaluationInput) -> DimensionRiskAssessment:
        weight = context.weight_for(self.dimension)
        thresholds = context.resolved_thresholds()
        impact = context.impact

        if not impact_available(impact):
            return unscored(
                dimension=self.dimension,
                weight=weight,
                status=DimensionEvidenceStatus.UNAVAILABLE,
                confidence=RiskConfidence.NONE,
                explanation=(
                    "Change complexity cannot be scored without Phase 5.4 "
                    "change detection evidence."
                ),
                limitations=["UnifiedImpactAnalysisResult missing"],
            )
        assert impact is not None

        if not has_structural_change_signal(impact):
            return scored(
                dimension=self.dimension,
                weight=weight,
                score=0.0,
                status=DimensionEvidenceStatus.AVAILABLE,
                confidence=RiskConfidence.HIGH,
                explanation=(
                    "Empty structural change set — complexity score 0 "
                    "(observed absence of change, not missing evidence)."
                ),
                limitations=[],
                evidence=[change_summary_evidence(impact, self.dimension)],
                factors=[],
            )

        summary = impact.change_summary
        paths = changed_file_paths(summary)
        roots = module_roots(paths)
        symbol_churn = (
            summary.added_symbol_count
            + summary.modified_symbol_count
            + summary.deleted_symbol_count
        )
        renamed = sum(1 for item in summary.file_changes if item.possible_rename_peer)
        uncertainty = unavailable_file_count(summary) + len(
            impact.unresolved_dependencies
        )

        changed_set = set(paths)
        has_direct_dep_touch = any(
            (f.depth or 0) == 1
            and f.impact_effect == ImpactEffectKind.DIRECT
            and (f.changed_path in changed_set or f.impacted_path in changed_set)
            for f in impact.findings
        )
        has_indirect_dep_touch = any(
            (f.depth or 0) >= 2 or f.impact_effect == ImpactEffectKind.INDIRECT
            for f in impact.findings
        )

        module_pts = points_for_count(len(roots), thresholds.complexity_module_bands)
        symbol_pts = points_for_count(
            symbol_churn, thresholds.complexity_symbol_churn_bands
        )
        if has_indirect_dep_touch:
            dep_pts = thresholds.complexity_indirect_dependency_touch_points
            dep_label = "indirect_dependency_touch"
        elif has_direct_dep_touch:
            dep_pts = thresholds.complexity_direct_dependency_touch_points
            dep_label = "direct_dependency_touch"
        else:
            dep_pts = 0.0
            dep_label = "no_dependency_touch"
        # Renames add a small structural uncertainty bump inside uncertainty count.
        uncertainty_input = uncertainty + (1 if renamed else 0)
        uncertainty_pts = points_for_count(
            uncertainty_input, thresholds.complexity_uncertainty_bands
        )
        raw = module_pts + symbol_pts + dep_pts + uncertainty_pts
        score = min(raw, thresholds.complexity_score_cap)

        evidence = [
            change_summary_evidence(impact, self.dimension),
            RiskEvidence(
                evidence_id=evidence_id("cx", "modules", impact.analysis_id),
                dimension=self.dimension,
                source_kind=RiskEvidenceSourceKind.CHANGE_SUMMARY,
                reference=impact.analysis_id,
                summary=(
                    f"module_roots={sorted(roots)}, symbol_churn={symbol_churn}, "
                    f"rename_peers={renamed}, uncertainty_signals={uncertainty_input}"
                ),
                confidence=RiskConfidence.HIGH,
                revision=impact.head_revision,
                related_analysis_id=impact.analysis_id,
                explanation=(
                    "Complexity uses module spread and structural churn — "
                    "not raw file count alone"
                ),
            ),
        ]
        if impact.findings:
            evidence.append(
                RiskEvidence(
                    evidence_id=evidence_id("cx", "impact", impact.analysis_id),
                    dimension=self.dimension,
                    source_kind=RiskEvidenceSourceKind.IMPACT_FINDING,
                    reference=impact.analysis_id,
                    summary=f"dependency_touch={dep_label}",
                    confidence=RiskConfidence.MEDIUM,
                    related_analysis_id=impact.analysis_id,
                )
            )

        factors = [
            RiskFactor(
                factor_id=factor_id("cx", "modules", str(len(roots))),
                dimension=self.dimension,
                code="cross_module_spread",
                summary=f"{len(roots)} module root(s) touched",
                direction="increases_risk" if len(roots) > 1 else "neutral",
                confidence=RiskConfidence.HIGH,
                explanation=f"+{module_pts} points",
            ),
            RiskFactor(
                factor_id=factor_id("cx", "symbols", str(symbol_churn)),
                dimension=self.dimension,
                code="symbol_structural_churn",
                summary=f"{symbol_churn} symbol add/mod/delete event(s)",
                direction="increases_risk" if symbol_churn else "neutral",
                confidence=RiskConfidence.HIGH,
                explanation=f"+{symbol_pts} points",
            ),
            RiskFactor(
                factor_id=factor_id("cx", "dep", dep_label),
                dimension=self.dimension,
                code=dep_label,
                summary="Dependency-related structural modifications",
                direction="increases_risk" if dep_pts else "neutral",
                confidence=RiskConfidence.MEDIUM,
                explanation=f"+{dep_pts} points",
            ),
            RiskFactor(
                factor_id=factor_id("cx", "uncertain", str(uncertainty_input)),
                dimension=self.dimension,
                code="structural_uncertainty",
                summary=(
                    f"{uncertainty_input} unavailable-comparison / unresolved / "
                    f"rename signal(s)"
                ),
                direction="increases_risk" if uncertainty_pts else "neutral",
                confidence=RiskConfidence.LOW,
                explanation=f"+{uncertainty_pts} points",
            ),
        ]

        limitations = [
            "File count is not used as a direct complexity signal",
            "Complexity score is not an automatic high-risk classification",
        ]
        if uncertainty_input:
            limitations.append(
                "Structural uncertainty present — confidence reduced to medium/low factors"
            )

        confidence = RiskConfidence.HIGH
        status = DimensionEvidenceStatus.AVAILABLE
        if uncertainty_input or summary.unavailable_files:
            confidence = RiskConfidence.MEDIUM
            status = DimensionEvidenceStatus.PARTIAL

        explanation = (
            f"Change complexity score {score:.0f}/100 from module_spread={module_pts}, "
            f"symbol_churn={symbol_pts}, dependency_touch={dep_pts}, "
            f"uncertainty={uncertainty_pts} (cap {thresholds.complexity_score_cap}). "
            f"Touched module roots: {sorted(roots)}. "
            "Does not claim production failure probability."
        )
        return scored(
            dimension=self.dimension,
            weight=weight,
            score=score,
            status=status,
            confidence=confidence,
            explanation=explanation,
            limitations=limitations,
            evidence=evidence,
            factors=factors,
        )

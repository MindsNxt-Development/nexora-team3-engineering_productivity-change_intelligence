"""Change size dimension evaluator (weight 10%).

Large change volume raises the size score but is explicitly not automatic high risk.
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
    unscored,
)
from app.change_intelligence.analysis.risk.context import RiskEvaluationInput
from app.change_intelligence.analysis.risk.thresholds import points_for_count
from app.change_intelligence.schemas.risk import (
    DimensionEvidenceStatus,
    DimensionRiskAssessment,
    RiskConfidence,
    RiskDimension,
    RiskEvidence,
    RiskEvidenceSourceKind,
    RiskFactor,
)


class ChangeSizeEvaluator:
    dimension = RiskDimension.CHANGE_SIZE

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
                    "Change size cannot be scored without Phase 5.4 change summary."
                ),
                limitations=["UnifiedImpactAnalysisResult missing"],
            )
        assert impact is not None

        summary = impact.change_summary
        if not has_structural_change_signal(impact):
            return scored(
                dimension=self.dimension,
                weight=weight,
                score=0.0,
                status=DimensionEvidenceStatus.AVAILABLE,
                confidence=RiskConfidence.HIGH,
                explanation=(
                    "No added/modified/deleted files or symbols — size score 0 "
                    "(observed empty change set)."
                ),
                limitations=[],
                evidence=[change_summary_evidence(impact, self.dimension)],
                factors=[],
            )

        file_total = (
            len(summary.added_files)
            + len(summary.modified_files)
            + len(summary.deleted_files)
        )
        symbol_total = (
            summary.added_symbol_count
            + summary.modified_symbol_count
            + summary.deleted_symbol_count
        )
        paths = changed_file_paths(summary)
        roots = module_roots(paths)

        file_pts = points_for_count(file_total, thresholds.size_file_change_bands)
        symbol_pts = points_for_count(symbol_total, thresholds.size_symbol_change_bands)
        dist_pts = points_for_count(len(roots), thresholds.size_module_distribution_bands)
        score = min(file_pts + symbol_pts + dist_pts, thresholds.size_score_cap)

        evidence = [
            change_summary_evidence(impact, self.dimension),
            RiskEvidence(
                evidence_id=evidence_id("size", "distribution", impact.analysis_id),
                dimension=self.dimension,
                source_kind=RiskEvidenceSourceKind.CHANGE_SUMMARY,
                reference=impact.analysis_id,
                summary=(
                    f"file_changes={file_total}, symbol_changes={symbol_total}, "
                    f"module_roots={sorted(roots)}"
                ),
                confidence=RiskConfidence.HIGH,
                revision=impact.head_revision,
                related_analysis_id=impact.analysis_id,
                explanation=(
                    "Size reflects volume and distribution — not automatic high risk"
                ),
            ),
        ]
        if summary.unavailable_files:
            evidence.append(
                RiskEvidence(
                    evidence_id=evidence_id("size", "unavailable", impact.analysis_id),
                    dimension=self.dimension,
                    source_kind=RiskEvidenceSourceKind.CHANGE_SUMMARY,
                    reference="unavailable_files",
                    summary=f"unavailable_comparisons={len(summary.unavailable_files)}",
                    confidence=RiskConfidence.LOW,
                    explanation="Unavailable paths excluded from size totals",
                )
            )

        factors = [
            RiskFactor(
                factor_id=factor_id("size", "files", str(file_total)),
                dimension=self.dimension,
                code="file_change_volume",
                summary=(
                    f"+{len(summary.added_files)} ~{len(summary.modified_files)} "
                    f"-{len(summary.deleted_files)} files"
                ),
                direction="increases_risk" if file_total else "neutral",
                confidence=RiskConfidence.HIGH,
                explanation=f"+{file_pts} points",
            ),
            RiskFactor(
                factor_id=factor_id("size", "symbols", str(symbol_total)),
                dimension=self.dimension,
                code="symbol_change_volume",
                summary=(
                    f"+{summary.added_symbol_count} ~{summary.modified_symbol_count} "
                    f"-{summary.deleted_symbol_count} symbols"
                ),
                direction="increases_risk" if symbol_total else "neutral",
                confidence=RiskConfidence.HIGH,
                explanation=f"+{symbol_pts} points",
            ),
            RiskFactor(
                factor_id=factor_id("size", "modules", str(len(roots))),
                dimension=self.dimension,
                code="module_distribution",
                summary=f"Changes span {len(roots)} module root(s)",
                direction="increases_risk" if len(roots) > 1 else "neutral",
                confidence=RiskConfidence.MEDIUM,
                explanation=f"+{dist_pts} points",
            ),
        ]

        limitations = [
            "Large change size is not automatically high deployment risk",
            "Unavailable/truncated/binary paths are not counted as sized changes",
            *summary.limitations[:3],
        ]
        confidence = RiskConfidence.HIGH
        status = DimensionEvidenceStatus.AVAILABLE
        if summary.unavailable_files:
            confidence = RiskConfidence.MEDIUM
            status = DimensionEvidenceStatus.PARTIAL

        explanation = (
            f"Change size score {score:.0f}/100 from files={file_pts}, "
            f"symbols={symbol_pts}, distribution={dist_pts} "
            f"(cap {thresholds.size_score_cap}). "
            "Volume indicator only — not production failure probability."
        )
        return scored(
            dimension=self.dimension,
            weight=weight,
            score=score,
            status=status,
            confidence=confidence,
            explanation=explanation,
            limitations=list(dict.fromkeys(limitations)),
            evidence=evidence,
            factors=factors,
        )

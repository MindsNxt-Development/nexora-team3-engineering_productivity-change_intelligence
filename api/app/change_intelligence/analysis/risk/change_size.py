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

        from app.change_intelligence.analysis.risk.facts import (
            changed_line_count,
            collect_facts,
            is_product_path,
        )

        facts = collect_facts(context)
        paths = [path for path in changed_file_paths(summary) if is_product_path(path)]
        excluded = [path for path in changed_file_paths(summary) if not is_product_path(path)]
        file_total = len(paths)
        sources_available = facts is not None and facts.sources_available
        line_total = 0
        if sources_available:
            line_total = sum(
                changed_line_count(facts.base_sources.get(path), facts.head_sources.get(path))
                for path in paths
            )
        file_pts = points_for_count(file_total, thresholds.size_production_file_bands)
        line_pts = points_for_count(line_total, thresholds.size_production_line_bands)
        score = min(file_pts + line_pts, thresholds.size_score_cap)

        evidence = [
            change_summary_evidence(impact, self.dimension),
            RiskEvidence(
                evidence_id=evidence_id("size", "distribution", impact.analysis_id),
                dimension=self.dimension,
                source_kind=RiskEvidenceSourceKind.CHANGE_SUMMARY,
                reference=impact.analysis_id,
                summary=(
                    f"production_files={file_total}, production_lines={line_total}, "
                    f"excluded_test_or_docs={len(excluded)}"
                ),
                confidence=RiskConfidence.HIGH,
                revision=impact.head_revision,
                related_analysis_id=impact.analysis_id,
                explanation="Production lines and files only; tests and documentation are excluded.",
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
                code="production_file_volume",
                summary=f"{file_total} production file(s) changed",
                direction="increases_risk" if file_total else "neutral",
                confidence=RiskConfidence.HIGH,
                explanation=f"+{file_pts:.0f} points",
            ),
            RiskFactor(
                factor_id=factor_id("size", "lines", str(line_total)),
                dimension=self.dimension,
                code="production_line_volume",
                summary=f"{line_total} production line(s) changed",
                direction="increases_risk" if line_total else "neutral",
                confidence=RiskConfidence.HIGH,
                explanation=f"+{line_pts:.0f} points",
            ),
            RiskFactor(
                factor_id=factor_id("size", "excluded", str(len(excluded))),
                dimension=self.dimension,
                code="excluded_test_or_documentation",
                summary=f"{len(excluded)} test or documentation file(s) excluded",
                direction="neutral",
                confidence=RiskConfidence.HIGH,
                explanation="+0 points; tests and documentation are excluded",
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
        if not sources_available:
            confidence = RiskConfidence.LOW
            status = DimensionEvidenceStatus.PARTIAL
            limitations.append("Production line counts unavailable without base and head sources")

        explanation = (
            f"Change size score {score:.0f}/100 from production files={file_pts:.0f} "
            f"+ production lines={line_pts:.0f} "
            f"(cap {thresholds.size_score_cap:.0f}); tests and documentation excluded. "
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

"""Scope deviation dimension evaluator (weight 15%).

Reuses Phase 4 / 5.4.5 scope results. Unavailable or ambiguous mappings are never
treated as confirmed out-of-scope deviation.
"""

from __future__ import annotations

from app.change_intelligence.analysis.risk._common import (
    evidence_id,
    factor_id,
    impact_available,
    scored,
    unscored,
)
from app.change_intelligence.analysis.risk.context import RiskEvaluationInput
from app.change_intelligence.schemas.analysis import (
    ChangeClassification,
    OverallScopeClassification,
)
from app.change_intelligence.schemas.repository_impact import ScopeComparisonAvailability
from app.change_intelligence.schemas.risk import (
    DimensionEvidenceStatus,
    DimensionRiskAssessment,
    RiskConfidence,
    RiskDimension,
    RiskEvidence,
    RiskEvidenceSourceKind,
    RiskFactor,
)


_USABLE = {ScopeComparisonAvailability.AVAILABLE}


class ScopeDeviationEvaluator:
    dimension = RiskDimension.SCOPE_DEVIATION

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
                    "Scope deviation cannot be scored without Phase 5.4 scope "
                    "comparison context."
                ),
                limitations=["UnifiedImpactAnalysisResult missing"],
            )
        assert impact is not None
        scope = impact.scope

        if scope is None:
            return unscored(
                dimension=self.dimension,
                weight=weight,
                status=DimensionEvidenceStatus.UNAVAILABLE,
                confidence=RiskConfidence.NONE,
                explanation="Scope comparison was not attached to the impact result.",
                limitations=["Task/PR scope section unavailable"],
            )

        if scope.availability not in _USABLE:
            status = (
                DimensionEvidenceStatus.UNAVAILABLE
                if scope.availability
                == ScopeComparisonAvailability.SKIPPED_NOT_REQUESTED
                else DimensionEvidenceStatus.INSUFFICIENT_EVIDENCE
            )
            return unscored(
                dimension=self.dimension,
                weight=weight,
                status=status,
                confidence=RiskConfidence.NONE,
                explanation=(
                    f"Scope deviation not scored: scope availability is "
                    f"'{scope.availability.value}'. Missing, ambiguous, rejected, "
                    f"stale, reopened, or absent mappings are never classified as "
                    f"confirmed out-of-scope deviation."
                ),
                limitations=list(scope.limitations)
                + [
                    "Unavailable/ambiguous mapping evidence ≠ confirmed scope deviation",
                ],
                evidence=[
                    RiskEvidence(
                        evidence_id=evidence_id(
                            "scope", "availability", scope.availability.value
                        ),
                        dimension=self.dimension,
                        source_kind=RiskEvidenceSourceKind.SCOPE_COMPARISON,
                        reference=scope.availability.value,
                        summary=scope.explanation,
                        confidence=RiskConfidence.NONE,
                        explanation=scope.explanation,
                    )
                ],
                factors=[
                    RiskFactor(
                        factor_id=factor_id("scope", "unusable", scope.availability.value),
                        dimension=self.dimension,
                        code="mapping_unusable",
                        summary=f"Scope availability={scope.availability.value}",
                        direction="unknown",
                        confidence=RiskConfidence.NONE,
                        explanation="No confirmed deviation score emitted",
                    )
                ],
            )

        files = list(scope.file_classifications)
        out_n = sum(
            1 for f in files if f.classification == ChangeClassification.OUT_OF_SCOPE
        )
        partial_n = sum(
            1
            for f in files
            if f.classification == ChangeClassification.PARTIALLY_IN_SCOPE
        )
        uncertain_n = sum(
            1 for f in files if f.classification == ChangeClassification.UNCERTAIN
        )
        in_n = sum(
            1 for f in files if f.classification == ChangeClassification.IN_SCOPE
        )

        file_pts = (
            out_n * thresholds.scope_out_of_scope_points_per_file
            + partial_n * thresholds.scope_partial_points_per_file
            + uncertain_n * thresholds.scope_uncertain_points_per_file
        )
        overall_pts = 0.0
        overall = scope.overall_classification
        if overall == OverallScopeClassification.OUT_OF_SCOPE:
            overall_pts = thresholds.scope_overall_out_of_scope_points
        elif overall == OverallScopeClassification.PARTIALLY_IN_SCOPE:
            overall_pts = thresholds.scope_overall_partial_points
        elif overall == OverallScopeClassification.UNCERTAIN:
            overall_pts = thresholds.scope_overall_uncertain_points
        elif overall in {
            OverallScopeClassification.UNRESOLVED,
            OverallScopeClassification.INCOMPLETE,
        }:
            # Usable availability but unresolved overall — do not invent deviation.
            return unscored(
                dimension=self.dimension,
                weight=weight,
                status=DimensionEvidenceStatus.INSUFFICIENT_EVIDENCE,
                confidence=RiskConfidence.LOW,
                explanation=(
                    f"Overall scope classification is '{overall.value}' — not treated "
                    "as confirmed deviation."
                ),
                limitations=[
                    "Unresolved/incomplete overall scope is insufficient evidence",
                    *scope.limitations,
                ],
                evidence=[
                    RiskEvidence(
                        evidence_id=evidence_id("scope", "overall", str(overall)),
                        dimension=self.dimension,
                        source_kind=RiskEvidenceSourceKind.SCOPE_COMPARISON,
                        reference=str(overall),
                        summary=scope.explanation,
                        confidence=RiskConfidence.LOW,
                    )
                ],
            )

        score = min(file_pts + overall_pts, thresholds.scope_score_cap)

        evidence = [
            RiskEvidence(
                evidence_id=evidence_id("scope", "files", impact.analysis_id),
                dimension=self.dimension,
                source_kind=RiskEvidenceSourceKind.SCOPE_COMPARISON,
                reference=impact.analysis_id,
                summary=(
                    f"in_scope={in_n}, out_of_scope={out_n}, "
                    f"partial={partial_n}, uncertain={uncertain_n}"
                ),
                confidence=RiskConfidence.HIGH,
                related_analysis_id=(
                    scope.phase4_analysis.analysis_id if scope.phase4_analysis else None
                ),
                explanation=scope.explanation,
            )
        ]
        if scope.phase4_analysis is not None:
            evidence.append(
                RiskEvidence(
                    evidence_id=evidence_id(
                        "scope", "phase4", scope.phase4_analysis.analysis_id
                    ),
                    dimension=self.dimension,
                    source_kind=RiskEvidenceSourceKind.PHASE4_ANALYSIS,
                    reference=scope.phase4_analysis.analysis_id,
                    summary="Phase 4 code-change analysis reused for scope",
                    confidence=RiskConfidence.HIGH,
                    related_analysis_id=scope.phase4_analysis.analysis_id,
                )
            )

        factors = [
            RiskFactor(
                factor_id=factor_id("scope", "out", str(out_n)),
                dimension=self.dimension,
                code="confirmed_out_of_scope_files",
                summary=f"{out_n} confirmed out-of-scope file(s)",
                direction="increases_risk" if out_n else "neutral",
                confidence=RiskConfidence.HIGH,
                explanation=f"+{out_n * thresholds.scope_out_of_scope_points_per_file} points",
            ),
            RiskFactor(
                factor_id=factor_id("scope", "partial", str(partial_n)),
                dimension=self.dimension,
                code="partially_in_scope_files",
                summary=f"{partial_n} partially in-scope file(s)",
                direction="increases_risk" if partial_n else "neutral",
                confidence=RiskConfidence.MEDIUM,
                explanation=f"+{partial_n * thresholds.scope_partial_points_per_file} points",
            ),
            RiskFactor(
                factor_id=factor_id("scope", "uncertain", str(uncertain_n)),
                dimension=self.dimension,
                code="uncertain_scope_files",
                summary=f"{uncertain_n} uncertain classification(s)",
                direction="increases_risk" if uncertain_n else "neutral",
                confidence=RiskConfidence.LOW,
                explanation=(
                    f"+{uncertain_n * thresholds.scope_uncertain_points_per_file} points "
                    "(uncertain ≠ confirmed out-of-scope)"
                ),
            ),
        ]

        confidence = RiskConfidence.HIGH if out_n or partial_n or in_n else RiskConfidence.MEDIUM
        if uncertain_n and not out_n:
            confidence = RiskConfidence.MEDIUM

        explanation = (
            f"Scope deviation score {score:.0f}/100 from confirmed classifications "
            f"(out={out_n}, partial={partial_n}, uncertain={uncertain_n}, "
            f"overall={overall.value if overall else 'n/a'}). "
            "Unusable mappings never produce a confirmed deviation score. "
            "Not a production failure probability."
        )
        return scored(
            dimension=self.dimension,
            weight=weight,
            score=score,
            status=DimensionEvidenceStatus.AVAILABLE,
            confidence=confidence,
            explanation=explanation,
            limitations=list(scope.limitations),
            evidence=evidence,
            factors=factors,
        )

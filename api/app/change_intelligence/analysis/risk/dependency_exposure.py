"""Dependency exposure dimension evaluator (weight 20%)."""

from __future__ import annotations

from app.change_intelligence.analysis.risk._common import (
    change_summary_evidence,
    direct_impact_paths,
    evidence_id,
    factor_id,
    has_structural_change_signal,
    impact_available,
    max_finding_depth,
    scored,
    transitive_impact_paths,
    unscored,
)
from app.change_intelligence.analysis.risk.context import RiskEvaluationInput
from app.change_intelligence.analysis.risk.thresholds import points_for_count
from app.change_intelligence.schemas.impact import ImpactRelationshipKind
from app.change_intelligence.schemas.risk import (
    DimensionEvidenceStatus,
    DimensionRiskAssessment,
    RiskConfidence,
    RiskDimension,
    RiskEvidence,
    RiskEvidenceSourceKind,
    RiskFactor,
)
from app.change_intelligence.schemas.repository_impact import TraversalCompleteness


class DependencyExposureEvaluator:
    """Score blast-radius style exposure from Phase 5.4 impact findings."""

    dimension = RiskDimension.DEPENDENCY_EXPOSURE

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
                    "Dependency exposure cannot be scored without a Phase 5.4 "
                    "unified impact analysis result."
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
                    "No structural file/symbol changes or impact findings — "
                    "dependency exposure score is 0 with full evidence of an "
                    "empty change set (not missing data)."
                ),
                limitations=[],
                evidence=[change_summary_evidence(impact, self.dimension)],
                factors=[
                    RiskFactor(
                        factor_id=factor_id("dep", "empty"),
                        dimension=self.dimension,
                        code="empty_change_set",
                        summary="No changed components to expose",
                        direction="decreases_risk",
                        confidence=RiskConfidence.HIGH,
                    )
                ],
            )

        findings = list(impact.findings)
        direct_paths = direct_impact_paths(findings)
        transitive_paths = transitive_impact_paths(findings)
        depth = max(
            max_finding_depth(findings),
            impact.traversal.max_depth_reached if impact.traversal else 0,
        )
        unresolved_findings = [
            f
            for f in findings
            if f.relationship_kind
            in {
                ImpactRelationshipKind.UNRESOLVED_DEPENDENCY,
                ImpactRelationshipKind.POSSIBLE_DEPENDENCY,
            }
        ]
        unresolved_notes = list(impact.unresolved_dependencies)
        unresolved_count = len(unresolved_findings) + len(unresolved_notes)
        incomplete = bool(
            impact.coverage.incomplete_coverage
            or (
                impact.traversal
                and (
                    impact.traversal.truncated
                    or impact.traversal.completeness
                    in {
                        TraversalCompleteness.DEPTH_LIMITED,
                        TraversalCompleteness.NODE_LIMITED,
                        TraversalCompleteness.INCOMPLETE_GRAPH,
                    }
                )
            )
        )

        direct_pts = points_for_count(
            len(direct_paths), thresholds.dependency_direct_bands
        )
        transitive_pts = points_for_count(
            len(transitive_paths), thresholds.dependency_transitive_bands
        )
        depth_pts = points_for_count(depth, thresholds.dependency_depth_bands)
        unresolved_pts = points_for_count(
            unresolved_count, thresholds.dependency_unresolved_bands
        )
        incomplete_pts = (
            thresholds.dependency_incomplete_coverage_points if incomplete else 0.0
        )
        raw = direct_pts + transitive_pts + depth_pts + unresolved_pts + incomplete_pts
        score = min(raw, thresholds.dependency_score_cap)

        evidence: list[RiskEvidence] = [
            change_summary_evidence(impact, self.dimension),
            RiskEvidence(
                evidence_id=evidence_id("dep", "findings", impact.analysis_id),
                dimension=self.dimension,
                source_kind=RiskEvidenceSourceKind.IMPACT_FINDING,
                reference=impact.analysis_id,
                summary=(
                    f"direct_paths={len(direct_paths)}, "
                    f"transitive_paths={len(transitive_paths)}, "
                    f"max_depth={depth}, unresolved_signals={unresolved_count}"
                ),
                confidence=RiskConfidence.HIGH,
                revision=impact.head_revision,
                related_analysis_id=impact.analysis_id,
                explanation="Aggregated from Phase 5.4 impact findings",
            ),
        ]
        if impact.head_dependency_graph is not None:
            graph = impact.head_dependency_graph
            evidence.append(
                RiskEvidence(
                    evidence_id=evidence_id("dep", "graph", graph.revision),
                    dimension=self.dimension,
                    source_kind=RiskEvidenceSourceKind.DEPENDENCY_GRAPH,
                    reference=f"graph:{graph.revision}",
                    summary=(
                        f"head graph nodes={graph.node_count}, "
                        f"edges={graph.edge_count}, "
                        f"unresolved_edges={graph.unresolved_edge_count}"
                    ),
                    confidence=RiskConfidence.MEDIUM,
                    revision=graph.revision,
                    explanation="Head dependency graph structural envelope",
                )
            )

        factors = [
            RiskFactor(
                factor_id=factor_id("dep", "direct", str(len(direct_paths))),
                dimension=self.dimension,
                code="direct_dependents",
                summary=f"{len(direct_paths)} unique directly impacted path(s)",
                direction="increases_risk" if direct_paths else "neutral",
                evidence_ids=[evidence[1].evidence_id],
                confidence=RiskConfidence.HIGH,
                explanation=f"+{direct_pts} points",
            ),
            RiskFactor(
                factor_id=factor_id("dep", "transitive", str(len(transitive_paths))),
                dimension=self.dimension,
                code="transitive_dependents",
                summary=f"{len(transitive_paths)} unique transitively impacted path(s)",
                direction="increases_risk" if transitive_paths else "neutral",
                evidence_ids=[evidence[1].evidence_id],
                confidence=RiskConfidence.HIGH,
                explanation=f"+{transitive_pts} points",
            ),
            RiskFactor(
                factor_id=factor_id("dep", "depth", str(depth)),
                dimension=self.dimension,
                code="dependency_depth",
                summary=f"Max impact depth {depth}",
                direction="increases_risk" if depth_pts else "neutral",
                confidence=RiskConfidence.MEDIUM,
                explanation=f"+{depth_pts} points",
            ),
            RiskFactor(
                factor_id=factor_id("dep", "unresolved", str(unresolved_count)),
                dimension=self.dimension,
                code="unresolved_or_ambiguous",
                summary=f"{unresolved_count} unresolved/ambiguous dependency signal(s)",
                direction="increases_risk" if unresolved_count else "neutral",
                confidence=RiskConfidence.MEDIUM,
                explanation=f"+{unresolved_pts} points (not treated as resolved impact)",
            ),
        ]
        if incomplete:
            factors.append(
                RiskFactor(
                    factor_id=factor_id("dep", "incomplete"),
                    dimension=self.dimension,
                    code="incomplete_coverage_or_traversal",
                    summary="Incomplete repository coverage and/or truncated traversal",
                    direction="increases_risk",
                    confidence=RiskConfidence.LOW,
                    explanation=f"+{incomplete_pts} points for unknown exposure",
                )
            )

        limitations: list[str] = []
        if incomplete:
            limitations.append(
                "Coverage/traversal incomplete — exposure score includes uncertainty "
                "points and confidence is reduced"
            )
        if unresolved_count:
            limitations.append(
                "Unresolved/ambiguous dependencies increase exposure uncertainty; "
                "they are not inventing resolved edges"
            )
        for note in impact.traversal.limitations[:5] if impact.traversal else []:
            limitations.append(note)

        confidence = RiskConfidence.HIGH
        status = DimensionEvidenceStatus.AVAILABLE
        if incomplete or unresolved_count:
            confidence = RiskConfidence.MEDIUM
            status = DimensionEvidenceStatus.PARTIAL

        explanation = (
            f"Dependency exposure score {score:.0f}/100 from direct={direct_pts}, "
            f"transitive={transitive_pts}, depth={depth_pts}, "
            f"unresolved={unresolved_pts}, incomplete={incomplete_pts} "
            f"(cap {thresholds.dependency_score_cap}). "
            "Score reflects structural reachability volume, not production failure probability."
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

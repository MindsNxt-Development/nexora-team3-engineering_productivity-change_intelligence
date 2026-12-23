"""Blast Radius factor: product-code dependents of modified and renamed symbols."""

from __future__ import annotations

from app.change_intelligence.analysis.risk._common import (
    evidence_id,
    factor_id,
    impact_available,
    scored,
    unscored,
)
from app.change_intelligence.analysis.risk.context import RiskEvaluationInput
from app.change_intelligence.analysis.risk.facts import band_points, collect_facts, is_product_path
from app.change_intelligence.schemas.risk import (
    DimensionEvidenceStatus,
    DimensionRiskAssessment,
    RiskConfidence,
    RiskDimension,
    RiskEvidence,
    RiskEvidenceSourceKind,
    RiskFactor,
)


class BlastRadiusEvaluator:
    dimension = RiskDimension.BLAST_RADIUS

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
                explanation="Blast Radius not scored: Impact Analysis is unavailable.",
                limitations=["Impact Analysis unavailable"],
                unscored_reason="Impact Analysis unavailable",
            )
        facts = collect_facts(context)
        assert facts is not None
        if (
            impact.head_dependency_graph is None
            and getattr(impact, "base_dependency_graph", None) is None
            and not facts.sources_available
        ):
            return unscored(
                dimension=self.dimension,
                weight=weight,
                status=DimensionEvidenceStatus.UNAVAILABLE,
                confidence=RiskConfidence.NONE,
                explanation="Blast Radius not scored: the dependency graph is unavailable.",
                limitations=["Dependency graph unavailable"],
                unscored_reason="Dependency graph unavailable",
            )
        direct: set[str] = set()
        transitive: set[str] = set()
        tests: set[str] = set()
        unresolved: set[str] = set()
        origins: list[str] = []
        dominant = ""
        dominant_reach = -1
        # Scope attribution is intentionally ignored here: every modified or
        # renamed product symbol contributes its dependents.
        for symbol in facts.symbols:
            if not is_product_path(symbol.path):
                continue
            if symbol.behaviour_preserving:
                continue
            if symbol.change == "modified" or symbol.renamed_to or symbol.rename_of:
                callers = facts.product_callers[(symbol.path, symbol.name)]
            else:
                continue
            origins.append(f"{symbol.path}::{symbol.name}")
            reach = len(callers.direct_product) + len(callers.transitive_product)
            if reach >= dominant_reach:
                dominant_reach = reach
                dominant = f"{symbol.path}::{symbol.name}"
            direct |= callers.direct_product
            transitive |= callers.transitive_product
            tests |= callers.direct_test | callers.transitive_test
            unresolved |= callers.unresolved_internal
        transitive -= direct
        direct_pts = band_points(thresholds.blast_direct_bands, len(direct))
        transitive_pts = band_points(thresholds.blast_transitive_bands, len(transitive))
        unresolved_pts = band_points(thresholds.blast_unresolved_internal_bands, len(unresolved))
        score = min(direct_pts + transitive_pts + unresolved_pts, 100.0)
        ev = evidence_id("blast", impact.analysis_id)
        evidence = [
            RiskEvidence(
                evidence_id=ev,
                dimension=self.dimension,
                source_kind=RiskEvidenceSourceKind.DEPENDENCY_GRAPH,
                    reference=dominant or impact.analysis_id,
                    summary=(
                        f"product dependents direct={len(direct)} transitive={len(transitive)}; "
                    f"unresolved internal={len(unresolved)}; test dependents={len(tests)}"
                ),
                confidence=RiskConfidence.HIGH,
                explanation="Test dependents are listed separately and not scored. "
                "Standard-library and external references are ignored.",
            )
        ]
        factors = [
            RiskFactor(
                factor_id=factor_id("blast", "direct", str(len(direct))),
                dimension=self.dimension,
                code="direct_product_dependents",
                summary=f"{len(direct)} direct product-code dependent(s)",
                direction="increases_risk" if direct else "neutral",
                evidence_ids=[ev],
                confidence=RiskConfidence.HIGH,
                explanation=f"+{direct_pts:.0f} points",
            ),
            RiskFactor(
                factor_id=factor_id("blast", "transitive", str(len(transitive))),
                dimension=self.dimension,
                code="transitive_product_dependents",
                summary=f"{len(transitive)} transitive product-code dependent(s)",
                direction="increases_risk" if transitive else "neutral",
                evidence_ids=[ev],
                confidence=RiskConfidence.MEDIUM,
                explanation=f"+{transitive_pts:.0f} points",
            ),
            RiskFactor(
                factor_id=factor_id("blast", "unresolved", str(len(unresolved))),
                dimension=self.dimension,
                code="unresolved_internal_references",
                summary=f"{len(unresolved)} unresolved internal reference(s)",
                direction="increases_risk" if unresolved else "neutral",
                evidence_ids=[ev],
                confidence=RiskConfidence.MEDIUM,
                explanation=f"+{unresolved_pts:.0f} points",
            ),
            RiskFactor(
                factor_id=factor_id("blast", "tests", str(len(tests))),
                dimension=self.dimension,
                code="test_dependents",
                summary=f"{len(tests)} test dependent(s) listed separately",
                direction="neutral",
                evidence_ids=[ev],
                confidence=RiskConfidence.HIGH,
                explanation="+0 points; test dependents are not scored",
            ),
        ]
        return scored(
            dimension=self.dimension,
            weight=weight,
            score=score,
            status=DimensionEvidenceStatus.AVAILABLE,
            confidence=RiskConfidence.HIGH,
            explanation=(
                f"Blast Radius score {score:.0f}/100 = direct {direct_pts:.0f} + "
                f"transitive {transitive_pts:.0f} + unresolved internal {unresolved_pts:.0f}. "
                f"Test dependents listed separately: {len(tests)}."
            ),
            limitations=[],
            evidence=evidence,
            factors=factors,
        )

"""Behaviour Change factor.

Only modified product symbols are scored. Added symbols introduce new behaviour
rather than changing existing behaviour, so they contribute about 0.
"""

from __future__ import annotations

import math

from app.change_intelligence.analysis.risk._common import (
    evidence_id,
    factor_id,
    impact_available,
    scored,
    unscored,
)
from app.change_intelligence.analysis.risk.context import RiskEvaluationInput
from app.change_intelligence.analysis.risk.facts import (
    ChangeFacts,
    collect_facts,
    is_product_path,
)
from app.change_intelligence.schemas.risk import (
    DimensionEvidenceStatus,
    DimensionRiskAssessment,
    RiskConfidence,
    RiskDimension,
    RiskEvidence,
    RiskEvidenceSourceKind,
    RiskFactor,
)


def behaviour_symbol_facts(facts: ChangeFacts, context: RiskEvaluationInput) -> list[dict]:
    thresholds = context.resolved_thresholds()
    rows: list[dict] = []
    # Scope attribution is intentionally ignored here: every modified product
    # symbol is scored, whichever task its hunk was attributed to.
    for symbol in facts.symbols:
        if symbol.change != "modified" or not is_product_path(symbol.path):
            continue
        if symbol.behaviour_preserving:
            continue
        behaviour = symbol.facts
        if behaviour is None:
            continue
        points = 0.0
        labels: list[str] = []
        if behaviour.new_raises:
            points += thresholds.behaviour_new_raise_points
            labels.append("new raise/throw: " + ", ".join(behaviour.new_raises))
        if behaviour.return_changed:
            points += thresholds.behaviour_return_changed_points
            labels.append("changed return")
        if behaviour.params_changed:
            points += thresholds.behaviour_params_changed_points
            labels.append("changed parameters")
        if behaviour.defaults_changed:
            points += thresholds.behaviour_defaults_changed_points
            labels.append("changed defaults")
        if behaviour.new_validation or behaviour.new_normalisation:
            points += thresholds.behaviour_validation_points
            names = sorted(set(behaviour.new_validation) | set(behaviour.new_normalisation))
            labels.append("new validation/normalisation: " + ", ".join(names))
        if points == 0.0 and behaviour.body_changed:
            points += thresholds.behaviour_other_body_points
            labels.append("modified executable body")
        if points == 0.0:
            continue
        points = min(points, thresholds.behaviour_symbol_fact_cap)
        callers = facts.product_callers[(symbol.path, symbol.name)]
        direct = len(callers.direct_product)
        transitive = len(callers.transitive_product)
        exposure = direct + thresholds.behaviour_transitive_caller_weight * transitive
        if symbol.public:
            exposure = max(exposure, thresholds.behaviour_public_minimum_exposure)
        exposure = min(exposure, thresholds.behaviour_exposure_cap)
        multiplier = 1.0 + thresholds.behaviour_caller_scale * exposure
        rows.append(
            {
                "symbol": symbol,
                "fact_points": points,
                "labels": labels,
                "direct_product": direct,
                "transitive_product": transitive,
                "test_callers": len(callers.direct_test | callers.direct_test | callers.transitive_test),
                "exposure": exposure,
                "points": points * multiplier,
            }
        )
    return rows


class BehaviourChangeEvaluator:
    dimension = RiskDimension.BEHAVIOUR_CHANGE

    def evaluate_dimension(self, context: RiskEvaluationInput) -> DimensionRiskAssessment:
        weight = context.weight_for(self.dimension)
        impact = context.impact
        if not impact_available(impact):
            return unscored(
                dimension=self.dimension,
                weight=weight,
                status=DimensionEvidenceStatus.UNAVAILABLE,
                confidence=RiskConfidence.NONE,
                explanation="Behaviour Change not scored: Impact Analysis is unavailable.",
                limitations=["Impact Analysis unavailable"],
                unscored_reason="Impact Analysis unavailable",
            )
        facts = collect_facts(context)
        assert facts is not None
        if not facts.sources_available:
            return unscored(
                dimension=self.dimension,
                weight=weight,
                status=DimensionEvidenceStatus.UNAVAILABLE,
                confidence=RiskConfidence.NONE,
                explanation="Behaviour Change not scored: base and head sources are unavailable.",
                limitations=["Source unavailable"],
                unscored_reason="Source unavailable",
            )
        rows = behaviour_symbol_facts(facts, context)
        total = sum(row["points"] for row in rows)
        # Saturating accumulation: independent modified symbols add risk, but the
        # factor cannot exceed 100.
        score = 100.0 * (1.0 - math.exp(-total / 40.0))
        evidence = []
        factors = []
        for row in rows:
            symbol = row["symbol"]
            ev = evidence_id("behaviour", symbol.path, symbol.name)
            evidence.append(
                RiskEvidence(
                    evidence_id=ev,
                    dimension=self.dimension,
                    source_kind=RiskEvidenceSourceKind.CHANGE_SUMMARY,
                    reference=f"{symbol.path}::{symbol.name}",
                    summary=(
                        f"{symbol.name}: {'; '.join(row['labels'])}; "
                        f"product callers direct={row['direct_product']} "
                        f"transitive={row['transitive_product']}; "
                        f"test callers={row['test_callers']} (reported, not scored)"
                    ),
                    confidence=RiskConfidence.HIGH,
                    file_path=symbol.path,
                    explanation=(
                        f"fact points {row['fact_points']:.0f} × exposure multiplier "
                        f"{1.0 + context.resolved_thresholds().behaviour_caller_scale * row['exposure']:.2f}"
                        f" = {row['points']:.1f}"
                    ),
                )
            )
            factors.append(
                RiskFactor(
                    factor_id=factor_id("behaviour", symbol.path, symbol.name),
                    dimension=self.dimension,
                    code="modified_symbol_behaviour",
                    summary=evidence[-1].summary,
                    direction="increases_risk",
                    evidence_ids=[ev],
                    confidence=RiskConfidence.HIGH,
                    explanation=evidence[-1].explanation,
                )
            )
        preserved = [
            symbol
            for symbol in facts.symbols
            if symbol.behaviour_preserving and is_product_path(symbol.path)
        ]
        if preserved:
            factors.append(
                RiskFactor(
                    factor_id=factor_id("behaviour", "preserving", str(len(preserved))),
                    dimension=self.dimension,
                    code="behaviour_preserving",
                    summary=(
                        f"{len(preserved)} behaviour-preserving product symbol(s) contribute 0: "
                        + ", ".join(symbol.name for symbol in preserved)
                    ),
                    direction="neutral",
                    confidence=RiskConfidence.HIGH,
                    explanation=(
                        "Renames, moves, call-site updates, and import changes detected by "
                        "the behaviour-preserving detector add 0."
                    ),
                )
            )
        added = [
            symbol
            for symbol in facts.symbols
            if symbol.change == "added" and is_product_path(symbol.path)
        ]
        if added:
            factors.append(
                RiskFactor(
                    factor_id=factor_id("behaviour", "added", str(len(added))),
                    dimension=self.dimension,
                    code="added_symbols",
                    summary=f"{len(added)} added product symbol(s) contribute 0",
                    direction="neutral",
                    confidence=RiskConfidence.HIGH,
                    explanation="Added symbols introduce new behaviour and add 0 points.",
                )
            )
        explanation = (
            f"Behaviour Change score {score:.0f}/100 = 100 × (1 − exp(−{total:.1f}/40)), "
            f"where {total:.1f} is the sum over modified product symbols of behaviour-fact "
            "points scaled by product-code callers. Added symbols add 0. "
            "Test callers are reported but not scored."
        )
        return scored(
            dimension=self.dimension,
            weight=weight,
            score=score,
            status=DimensionEvidenceStatus.AVAILABLE,
            confidence=RiskConfidence.HIGH,
            explanation=explanation,
            limitations=[],
            evidence=evidence,
            factors=factors,
        )

"""Validation factor: CI checks and tests that serve in-scope behaviour changes."""

from __future__ import annotations

from app.change_intelligence.analysis.risk._common import (
    evidence_id,
    factor_id,
    impact_available,
    scored,
    unscored,
)
from app.change_intelligence.analysis.risk.behaviour_change import behaviour_symbol_facts
from app.change_intelligence.analysis.risk.ci_validation import ci_part_score
from app.change_intelligence.analysis.risk.context import RiskEvaluationInput
from app.change_intelligence.analysis.risk.facts import collect_facts, mentions
from app.change_intelligence.schemas.risk import (
    DimensionEvidenceStatus,
    DimensionRiskAssessment,
    RiskConfidence,
    RiskDimension,
    RiskEvidence,
    RiskEvidenceSourceKind,
    RiskFactor,
)

NO_CI_EVIDENCE = "No CI evidence"
_IN_SCOPE_ROLES = {"implements", "supports"}


def _test_serves(test_hunk: dict, product_hunk: dict, symbol_name: str) -> bool:
    leaf = symbol_name.split(".")[-1]
    test_text = "\n".join(test_hunk["body_lines"] or test_hunk["changed_lines"])
    if mentions(test_text, leaf):
        return True
    served = set(test_hunk.get("serves_criteria") or [])
    criteria = set(product_hunk.get("serves_criteria") or [])
    return bool(served & criteria)


class ValidationEvaluator:
    dimension = RiskDimension.VALIDATION

    def evaluate_dimension(self, context: RiskEvaluationInput) -> DimensionRiskAssessment:
        weight = context.weight_for(self.dimension)
        thresholds = context.resolved_thresholds()
        impact = context.impact
        ci_score, ci_reason, ci_factors, ci_evidence = ci_part_score(context)
        test_score, test_reason, test_factors, test_evidence = self._tests(context)

        parts: list[tuple[float, float]] = []
        if ci_score is not None:
            parts.append((thresholds.validation_ci_share, ci_score))
        if test_score is not None:
            parts.append((thresholds.validation_test_share, test_score))
        if not parts:
            reason = ci_reason or test_reason or NO_CI_EVIDENCE
            return unscored(
                dimension=self.dimension,
                weight=weight,
                status=DimensionEvidenceStatus.UNAVAILABLE,
                confidence=RiskConfidence.NONE,
                explanation=f"Validation not scored: {reason}.",
                limitations=[reason],
                unscored_reason=reason,
            )
        part_weight = sum(share for share, _ in parts)
        score = sum(share * value for share, value in parts) / part_weight
        ci_text = (
            f"CI part {ci_score:.0f}"
            if ci_score is not None
            else f"CI part unscored ({ci_reason or NO_CI_EVIDENCE})"
        )
        test_text = (
            f"tests part {test_score:.0f}"
            if test_score is not None
            else f"tests part unscored ({test_reason})"
        )
        status = (
            DimensionEvidenceStatus.AVAILABLE
            if ci_score is not None and test_score is not None
            else DimensionEvidenceStatus.PARTIAL
        )
        limitations: list[str] = []
        if ci_score is None:
            limitations.append(ci_reason or NO_CI_EVIDENCE)
        if test_score is None and test_reason:
            limitations.append(test_reason)
        explanation = (
            f"Validation score {score:.0f}/100 from {ci_text} and {test_text}. "
            "Scored parts are averaged with their weights renormalised."
        )
        return scored(
            dimension=self.dimension,
            weight=weight,
            score=score,
            status=status,
            confidence=RiskConfidence.MEDIUM,
            explanation=explanation,
            limitations=limitations,
            evidence=[*ci_evidence, *test_evidence],
            factors=[*ci_factors, *test_factors],
            unscored_reason=None if ci_score is not None else (ci_reason or NO_CI_EVIDENCE),
        )

    def _tests(self, context: RiskEvaluationInput):
        thresholds = context.resolved_thresholds()
        impact = context.impact
        if not impact_available(impact):
            return None, "Impact Analysis unavailable", [], []
        facts = collect_facts(context)
        if facts is None or not facts.sources_available:
            return None, "Test evidence unavailable", [], []
        behaviour_rows = behaviour_symbol_facts(facts, context)
        in_scope_behaviour = []
        for row in behaviour_rows:
            symbol = row["symbol"]
            hunks = [
                hunk
                for hunk in facts.hunks
                if hunk["path"] == symbol.path
                and str(hunk.get("enclosing_symbol") or "").split(".")[-1] == symbol.name.split(".")[-1]
            ]
            roles = {hunk["role"] for hunk in hunks}
            if roles & _IN_SCOPE_ROLES:
                in_scope_behaviour.append((symbol, hunks))
            elif hunks and not (roles - {"", "insufficient_evidence"}):
                # Scope did not classify the hunk; treat the behaviour change as in scope
                # so an untested behaviour change is not silently ignored.
                in_scope_behaviour.append((symbol, hunks))
        test_hunks = [hunk for hunk in facts.hunks if hunk["path_kind"] == "test"]
        uncovered = []
        for symbol, hunks in in_scope_behaviour:
            served = any(
                _test_serves(test, hunk, symbol.name)
                for hunk in hunks
                for test in test_hunks
            )
            if not served:
                uncovered.append(symbol)
        if not in_scope_behaviour:
            score = 0.0
            summary = "No in-scope behaviour change without a serving test hunk"
        else:
            share = len(uncovered) / len(in_scope_behaviour)
            score = thresholds.validation_untested_behaviour_points * share
            summary = (
                f"{len(uncovered)} of {len(in_scope_behaviour)} in-scope behaviour change(s) "
                "have no test hunk serving them"
            )
        ev = evidence_id("validation-tests", impact.analysis_id, str(len(uncovered)))
        evidence = [
            RiskEvidence(
                evidence_id=ev,
                dimension=self.dimension,
                source_kind=RiskEvidenceSourceKind.OTHER,
                reference=(
                    f"{uncovered[0].path}::{uncovered[0].name}" if uncovered else impact.analysis_id
                ),
                summary=summary,
                confidence=RiskConfidence.MEDIUM,
                explanation=(
                    f"+{score:.0f} tests-part points = "
                    f"{thresholds.validation_untested_behaviour_points:.0f} × "
                    f"{len(uncovered)}/{max(len(in_scope_behaviour), 1)}"
                ),
            )
        ]
        factors = [
            RiskFactor(
                factor_id=factor_id("validation-tests", impact.analysis_id),
                dimension=self.dimension,
                code="untested_in_scope_behaviour",
                summary=summary,
                direction="increases_risk" if score else "neutral",
                evidence_ids=[ev],
                confidence=RiskConfidence.MEDIUM,
                explanation=evidence[0].explanation,
            )
        ]
        return score, None, factors, evidence

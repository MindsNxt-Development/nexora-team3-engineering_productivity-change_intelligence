"""CI validation dimension evaluator (weight 20%) — Phase 5.5.3."""

from __future__ import annotations

from app.change_intelligence.analysis.risk._common import (
    evidence_id,
    factor_id,
    scored,
    unscored,
)
from app.change_intelligence.analysis.risk.context import RiskEvaluationInput
from app.change_intelligence.schemas.ci_validation import (
    ContinuousIntegrationCheckRequirement,
    ContinuousIntegrationCheckStatus,
    ContinuousIntegrationValidationAvailability,
    ContinuousIntegrationValidationResult,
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


class CiValidationEvaluator:
    """Score CI validation risk from normalized check evidence.

    Successful CI never claims production deployment safety.
    Missing checks are not treated as passed or failed.
    """

    dimension = RiskDimension.CI_VALIDATION

    def evaluate_dimension(self, context: RiskEvaluationInput) -> DimensionRiskAssessment:
        weight = context.weight_for(self.dimension)
        thresholds = context.resolved_thresholds()
        validation = context.ci_validation

        if validation is None:
            return unscored(
                dimension=self.dimension,
                weight=weight,
                status=DimensionEvidenceStatus.UNAVAILABLE,
                confidence=RiskConfidence.NONE,
                explanation=(
                    "CI validation cannot be scored — no ContinuousIntegrationValidationResult "
                    "was supplied (provider missing or not requested)."
                ),
                limitations=[
                    "CI validation evidence absent from evaluation context",
                    "Missing evidence is not interpreted as zero CI risk",
                ],
            )

        if validation.availability == ContinuousIntegrationValidationAvailability.UNAVAILABLE:
            return unscored(
                dimension=self.dimension,
                weight=weight,
                status=DimensionEvidenceStatus.UNAVAILABLE,
                confidence=RiskConfidence.NONE,
                explanation=validation.explanation,
                limitations=list(validation.limitations)
                + ["CI provider reported unavailable validation evidence"],
                evidence=[self._envelope_evidence(validation)],
            )

        if not validation.checks:
            return unscored(
                dimension=self.dimension,
                weight=weight,
                status=DimensionEvidenceStatus.INSUFFICIENT_EVIDENCE,
                confidence=RiskConfidence.NONE,
                explanation=(
                    "CI validation evidence is present as an envelope but contains no "
                    "check records — insufficient to score."
                ),
                limitations=list(validation.limitations)
                + ["Empty check list cannot produce a CI risk score"],
                evidence=[self._envelope_evidence(validation)],
            )

        points = 0.0
        factors: list[RiskFactor] = []
        evidence: list[RiskEvidence] = [self._envelope_evidence(validation)]
        limitations = list(validation.limitations)

        counts = {
            "required_failed": 0,
            "optional_failed": 0,
            "unknown_failed": 0,
            "pending": 0,
            "cancelled": 0,
            "skipped": 0,
            "missing": 0,
            "passed": 0,
            "stale": 0,
        }

        for check in validation.checks:
            evidence.append(
                RiskEvidence(
                    evidence_id=evidence_id("ci", check.check_id, check.status.value),
                    dimension=self.dimension,
                    source_kind=RiskEvidenceSourceKind.CI_RUN,
                    reference=check.check_id,
                    summary=f"{check.name}={check.status.value} ({check.requirement.value})",
                    confidence=RiskConfidence.HIGH,
                    revision=check.commit_sha,
                    explanation=check.explanation,
                )
            )
            req = check.requirement
            status = check.status
            add = 0.0
            code = f"{status.value}_{req.value}"

            if status == ContinuousIntegrationCheckStatus.PASSED:
                counts["passed"] += 1
            elif status == ContinuousIntegrationCheckStatus.FAILED:
                if req == ContinuousIntegrationCheckRequirement.REQUIRED:
                    add = thresholds.ci_required_failed_points
                    counts["required_failed"] += 1
                elif req == ContinuousIntegrationCheckRequirement.OPTIONAL:
                    add = thresholds.ci_optional_failed_points
                    counts["optional_failed"] += 1
                else:
                    add = thresholds.ci_unknown_requirement_failed_points
                    counts["unknown_failed"] += 1
            elif status == ContinuousIntegrationCheckStatus.PENDING:
                add = thresholds.ci_pending_points
                counts["pending"] += 1
            elif status == ContinuousIntegrationCheckStatus.CANCELLED:
                counts["cancelled"] += 1
                add = (
                    thresholds.ci_cancelled_required_points
                    if req == ContinuousIntegrationCheckRequirement.REQUIRED
                    else thresholds.ci_cancelled_optional_points
                )
            elif status == ContinuousIntegrationCheckStatus.SKIPPED:
                counts["skipped"] += 1
                add = (
                    thresholds.ci_skipped_required_points
                    if req == ContinuousIntegrationCheckRequirement.REQUIRED
                    else thresholds.ci_skipped_optional_points
                )
            elif status == ContinuousIntegrationCheckStatus.MISSING:
                counts["missing"] += 1
                # Missing is incomplete validation — not a silent pass or fail.
                add = (
                    thresholds.ci_missing_required_points
                    if req == ContinuousIntegrationCheckRequirement.REQUIRED
                    else thresholds.ci_missing_optional_points
                )

            if check.stale_relative_to_head:
                counts["stale"] += 1
                add += thresholds.ci_stale_check_points
                if status == ContinuousIntegrationCheckStatus.PASSED:
                    code = f"stale_{status.value}_{req.value}"

            # Passed (non-stale) contributes no risk points; still record evidence above.
            if add == 0.0 and status == ContinuousIntegrationCheckStatus.PASSED:
                continue

            points += add
            factors.append(
                RiskFactor(
                    factor_id=factor_id("ci", check.check_id, status.value),
                    dimension=self.dimension,
                    code=code,
                    summary=f"{check.name}: {status.value} ({req.value})",
                    direction="increases_risk" if add else "neutral",
                    evidence_ids=[evidence[-1].evidence_id],
                    confidence=(
                        RiskConfidence.MEDIUM
                        if status
                        in {
                            ContinuousIntegrationCheckStatus.PENDING,
                            ContinuousIntegrationCheckStatus.MISSING,
                        }
                        else RiskConfidence.HIGH
                    ),
                    explanation=f"+{add} points",
                )
            )

        if not validation.required_checks_configured:
            # Absent required-check configuration is not itself a failed check.
            # Passed checks stay at 0.
            factors.append(
                RiskFactor(
                    factor_id=factor_id("ci", "no_required_config"),
                    dimension=self.dimension,
                    code="missing_required_check_configuration",
                    summary="Required-check configuration not available",
                    direction="neutral",
                    confidence=RiskConfidence.LOW,
                    explanation=(
                        "+0 points; absent required-check configuration is not a failed check"
                    ),
                )
            )
            limitations.append(
                "Missing required-check configuration reported as a limitation — "
                "not invented"
            )

        # All observed required checks passed and nothing pending/missing → baseline.
        required_checks = [
            c
            for c in validation.checks
            if c.requirement == ContinuousIntegrationCheckRequirement.REQUIRED
        ]
        if (
            validation.required_checks_configured
            and required_checks
            and all(c.status == ContinuousIntegrationCheckStatus.PASSED for c in required_checks)
            and counts["pending"] == 0
            and counts["missing"] == 0
            and counts["required_failed"] == 0
        ):
            points = max(points, thresholds.ci_all_required_passed_baseline)

        score = min(points, thresholds.ci_score_cap)

        incomplete = (
            counts["pending"] > 0
            or counts["missing"] > 0
            or counts["stale"] > 0
        )
        status_dim = (
            DimensionEvidenceStatus.PARTIAL
            if incomplete
            else DimensionEvidenceStatus.AVAILABLE
        )
        confidence = RiskConfidence.HIGH
        if incomplete:
            confidence = RiskConfidence.MEDIUM
        if not validation.required_checks_configured or counts["stale"]:
            confidence = RiskConfidence.LOW if counts["stale"] else RiskConfidence.MEDIUM

        limitations.append(
            "Successful CI checks do not prove production deployment safety"
        )
        if counts["missing"]:
            limitations.append(
                "Missing checks are incomplete validation evidence — "
                "not treated as passed or failed outcomes"
            )
        if counts["pending"]:
            limitations.append("Pending checks indicate incomplete validation")

        explanation = (
            f"CI validation score {score:.0f}/100 from "
            f"required_failed={counts['required_failed']} "
            f"(+{thresholds.ci_required_failed_points} ea), "
            f"optional_failed={counts['optional_failed']} "
            f"(+{thresholds.ci_optional_failed_points} ea), "
            f"pending={counts['pending']}, missing={counts['missing']}, "
            f"cancelled={counts['cancelled']}, skipped={counts['skipped']}, "
            f"stale={counts['stale']}, passed={counts['passed']}. "
            "Not a production failure probability."
        )
        return scored(
            dimension=self.dimension,
            weight=weight,
            score=score,
            status=status_dim,
            confidence=confidence,
            explanation=explanation,
            limitations=list(dict.fromkeys(limitations)),
            evidence=evidence,
            factors=factors,
        )

def ci_part_score(context: RiskEvaluationInput):
    """CI part of Validation. Absent CI is unscored and labelled No CI evidence."""
    result = CiValidationEvaluator().evaluate_dimension(context)
    if not result.scored or result.score is None:
        return None, "No CI evidence", [], []
    factors = [
        factor.model_copy(update={"dimension": RiskDimension.VALIDATION})
        for factor in result.factors
    ]
    evidence = [
        item.model_copy(update={"dimension": RiskDimension.VALIDATION})
        for item in result.evidence
    ]
    return float(result.score), None, factors, evidence


def _envelope_evidence(
        self,
        validation: ContinuousIntegrationValidationResult,
    ) -> RiskEvidence:
        return RiskEvidence(
            evidence_id=evidence_id(
                "ci",
                "envelope",
                validation.repository_id,
                str(validation.pull_request_number or ""),
            ),
            dimension=RiskDimension.CI_VALIDATION,
            source_kind=RiskEvidenceSourceKind.CI_RUN,
            reference=(
                f"{validation.repository_id}:"
                f"{validation.pull_request_number or validation.head_commit_sha or 'unknown'}"
            ),
            summary=(
                f"availability={validation.availability.value}, "
                f"checks={len(validation.checks)}, "
                f"required_configured={validation.required_checks_configured}, "
                f"duplicates_collapsed={validation.duplicate_checks_collapsed}, "
                f"stale={validation.stale_check_count}"
            ),
            confidence=RiskConfidence.MEDIUM,
            revision=validation.head_commit_sha,
            explanation=validation.explanation,
        )


CiValidationEvaluator._envelope_evidence = _envelope_evidence  # type: ignore[method-assign]

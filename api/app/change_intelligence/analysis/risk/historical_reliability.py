"""Historical reliability dimension evaluator (weight 20%) — Phase 5.5.4."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.change_intelligence.analysis.risk._common import (
    changed_file_paths,
    evidence_id,
    factor_id,
    impact_available,
    scored,
    unscored,
)
from app.change_intelligence.analysis.risk.context import RiskEvaluationInput
from app.change_intelligence.schemas.historical_reliability import (
    HistoricalAssociationKind,
    HistoricalEventType,
    HistoricalReliabilityAvailability,
    HistoricalReliabilityEvent,
    HistoricalReliabilityResult,
)
from app.change_intelligence.schemas.repository_impact import UnifiedImpactAnalysisResult
from app.change_intelligence.schemas.risk import (
    DimensionEvidenceStatus,
    DimensionRiskAssessment,
    RiskConfidence,
    RiskDimension,
    RiskEvidence,
    RiskEvidenceSourceKind,
    RiskFactor,
)


def affected_component_identifiers(
    impact: UnifiedImpactAnalysisResult | None,
) -> set[str]:
    """Collect explicit component identifiers from Phase 5.4 impact evidence only."""
    ids: set[str] = set()
    if impact is None:
        return ids
    if impact.change_summary is not None:
        for path in changed_file_paths(impact.change_summary):
            ids.add(path)
        for symbol in impact.change_summary.symbol_changes:
            if symbol.file_path:
                ids.add(symbol.file_path)
            if symbol.module_id:
                ids.add(symbol.module_id)
    for finding in impact.findings:
        if finding.impacted_path:
            ids.add(finding.impacted_path)
        if finding.changed_path:
            ids.add(finding.changed_path)
        symbol = finding.impacted_symbol
        if symbol is not None:
            if getattr(symbol, "module_id", None):
                ids.add(symbol.module_id)
            if getattr(symbol, "file_path", None):
                ids.add(symbol.file_path)
    return ids


def event_associates_with_components(
    event: HistoricalReliabilityEvent,
    components: set[str],
) -> bool:
    """Return True only for explicit associations — no name-based inference."""
    if not components:
        return False
    if event.association_kind == HistoricalAssociationKind.REPOSITORY_ONLY:
        return False
    if event.association_kind == HistoricalAssociationKind.UNASSOCIATED:
        return False
    if event.association_kind in {
        HistoricalAssociationKind.EXACT_PATH,
        HistoricalAssociationKind.MODULE_ID,
    }:
        return bool(set(event.component_identifiers) & components)
    if event.association_kind == HistoricalAssociationKind.EXPLICIT_PREFIX:
        for prefix in event.explicit_path_prefixes:
            if not prefix:
                continue
            for component in components:
                if component.startswith(prefix):
                    return True
        return False
    return False


def _recency_multiplier(
    occurred_at: datetime | None,
    *,
    as_of: datetime,
    recent_days: int,
    medium_days: int,
    recent_mult: float,
    medium_mult: float,
    older_mult: float,
) -> float:
    if occurred_at is None:
        return older_mult
    age = as_of - occurred_at
    if age <= timedelta(days=recent_days):
        return recent_mult
    if age <= timedelta(days=medium_days):
        return medium_mult
    return older_mult


def _points_for_type(event_type: HistoricalEventType, thresholds) -> float:
    if event_type == HistoricalEventType.HISTORICAL_CI_FAILURE:
        return thresholds.hr_ci_failure_points
    if event_type == HistoricalEventType.DEPLOYMENT_FAILURE:
        return thresholds.hr_deployment_failure_points
    if event_type == HistoricalEventType.ROLLBACK:
        return thresholds.hr_rollback_points
    if event_type == HistoricalEventType.PRODUCTION_INCIDENT:
        return thresholds.hr_production_incident_points
    return 0.0


class HistoricalReliabilityEvaluator:
    """Score historical reliability risk from explicitly associated events.

    Historical failures do not claim the current change will fail.
    """

    dimension = RiskDimension.HISTORICAL_RELIABILITY

    def evaluate_dimension(self, context: RiskEvaluationInput) -> DimensionRiskAssessment:
        weight = context.weight_for(self.dimension)
        thresholds = context.resolved_thresholds()
        history = context.historical_reliability

        if history is None:
            return unscored(
                dimension=self.dimension,
                weight=weight,
                status=DimensionEvidenceStatus.UNAVAILABLE,
                confidence=RiskConfidence.NONE,
                explanation=(
                    "Historical reliability cannot be scored — no "
                    "HistoricalReliabilityResult was supplied (provider missing "
                    "or not requested)."
                ),
                limitations=[
                    "Historical reliability evidence absent from evaluation context",
                    "Missing evidence is not interpreted as zero historical risk",
                ],
                unscored_reason="Not configured",
            )

        if history.availability == HistoricalReliabilityAvailability.UNAVAILABLE:
            return unscored(
                dimension=self.dimension,
                weight=weight,
                status=DimensionEvidenceStatus.UNAVAILABLE,
                confidence=RiskConfidence.NONE,
                explanation=history.explanation,
                limitations=list(history.limitations)
                + ["Historical provider reported unavailable evidence"],
                evidence=[self._envelope_evidence(history)],
            )

        components = affected_component_identifiers(context.impact)
        if not components and not impact_available(context.impact):
            return unscored(
                dimension=self.dimension,
                weight=weight,
                status=DimensionEvidenceStatus.INSUFFICIENT_EVIDENCE,
                confidence=RiskConfidence.NONE,
                explanation=(
                    "Historical reliability cannot be scored without affected "
                    "component identifiers from Phase 5.4 impact evidence."
                ),
                limitations=list(history.limitations)
                + [
                    "No impact/change summary available to identify affected components",
                    "Component relationships are never inferred from event names alone",
                ],
                evidence=[self._envelope_evidence(history)],
            )

        if not history.sample_sufficient:
            return unscored(
                dimension=self.dimension,
                weight=weight,
                status=DimensionEvidenceStatus.INSUFFICIENT_EVIDENCE,
                confidence=RiskConfidence.LOW,
                explanation=(
                    "Historical reliability sample is insufficient for a deterministic "
                    "score — provider reported sample_sufficient=False."
                ),
                limitations=list(history.limitations)
                + ["Insufficient historical sample size"],
                evidence=[self._envelope_evidence(history)],
                factors=[
                    RiskFactor(
                        factor_id=factor_id("hr", "insufficient_sample"),
                        dimension=self.dimension,
                        code="insufficient_sample",
                        summary="Historical sample below sufficiency threshold",
                        direction="neutral",
                        confidence=RiskConfidence.LOW,
                        explanation="Provider flagged sample as insufficient",
                    )
                ],
            )

        as_of = history.window_end or history.analyzed_at or datetime.now(tz=UTC)
        associated = [
            event
            for event in history.events
            if event_associates_with_components(event, components)
        ]

        # Clean history with sufficient examined sample and no associated adverse events.
        if not associated:
            if history.examined_event_count < thresholds.hr_minimum_examined_for_clean_score:
                return unscored(
                    dimension=self.dimension,
                    weight=weight,
                    status=DimensionEvidenceStatus.INSUFFICIENT_EVIDENCE,
                    confidence=RiskConfidence.LOW,
                    explanation=(
                        "No associated historical events for affected components, but "
                        "examined sample is too small to treat as a clean history score."
                    ),
                    limitations=list(history.limitations)
                    + [
                        "Unrelated repository events are excluded from scoring",
                        "Insufficient examined events for clean-history score",
                    ],
                    evidence=[self._envelope_evidence(history)],
                )
            limitations = list(history.limitations) + [
                "No explicitly associated historical events for affected components",
                "Historical failures do not imply the current change will fail",
                "Repository-only and unrelated-component events were excluded",
            ]
            if history.incomplete or history.stale:
                limitations.append("Historical feed is incomplete or stale")
            status = (
                DimensionEvidenceStatus.PARTIAL
                if history.incomplete
                or history.stale
                or history.availability == HistoricalReliabilityAvailability.PARTIAL
                else DimensionEvidenceStatus.AVAILABLE
            )
            confidence = RiskConfidence.MEDIUM if status == DimensionEvidenceStatus.PARTIAL else RiskConfidence.HIGH
            return scored(
                dimension=self.dimension,
                weight=weight,
                score=0.0,
                status=status,
                confidence=confidence,
                explanation=(
                    "Historical reliability score 0/100 — sufficient examined sample "
                    f"({history.examined_event_count}) with zero explicitly associated "
                    "adverse events for affected components. Not a production failure "
                    "probability."
                ),
                limitations=list(dict.fromkeys(limitations)),
                evidence=[self._envelope_evidence(history)],
                factors=[],
            )

        points = 0.0
        factors: list[RiskFactor] = []
        evidence: list[RiskEvidence] = [self._envelope_evidence(history)]
        counts = {
            "historical_ci_failure": 0,
            "deployment_failure": 0,
            "rollback": 0,
            "production_incident": 0,
        }

        for event in associated:
            base = _points_for_type(event.event_type, thresholds)
            mult = _recency_multiplier(
                event.occurred_at,
                as_of=as_of,
                recent_days=thresholds.hr_recent_days,
                medium_days=thresholds.hr_medium_days,
                recent_mult=thresholds.hr_recent_multiplier,
                medium_mult=thresholds.hr_medium_multiplier,
                older_mult=thresholds.hr_older_multiplier,
            )
            add = base * mult
            points += add
            counts[event.event_type.value] = counts.get(event.event_type.value, 0) + 1
            ev = RiskEvidence(
                evidence_id=evidence_id("hr", event.event_id, event.event_type.value),
                dimension=self.dimension,
                source_kind=RiskEvidenceSourceKind.HISTORICAL_INCIDENT,
                reference=event.event_id,
                summary=(
                    f"{event.event_type.value} "
                    f"components={event.component_identifiers or event.explicit_path_prefixes} "
                    f"outcome={event.outcome.value}"
                ),
                confidence=RiskConfidence.HIGH,
                revision=event.commit_sha,
                explanation=event.explanation,
            )
            evidence.append(ev)
            factors.append(
                RiskFactor(
                    factor_id=factor_id("hr", event.event_id),
                    dimension=self.dimension,
                    code=event.event_type.value,
                    summary=(
                        f"{event.event_type.value} associated via "
                        f"{event.association_kind.value}"
                    ),
                    direction="increases_risk",
                    evidence_ids=[ev.evidence_id],
                    confidence=RiskConfidence.MEDIUM if mult < 1.0 else RiskConfidence.HIGH,
                    explanation=f"+{add:.1f} points (base {base} × recency {mult})",
                )
            )

        if len(associated) < thresholds.hr_minimum_associated_events_to_score:
            return unscored(
                dimension=self.dimension,
                weight=weight,
                status=DimensionEvidenceStatus.INSUFFICIENT_EVIDENCE,
                confidence=RiskConfidence.LOW,
                explanation=(
                    f"Only {len(associated)} associated historical event(s); "
                    f"minimum required to score is "
                    f"{thresholds.hr_minimum_associated_events_to_score}."
                ),
                limitations=list(history.limitations)
                + ["Associated event sample below scoring minimum"],
                evidence=evidence,
                factors=factors,
            )

        if history.stale:
            points += thresholds.hr_stale_feed_points
            factors.append(
                RiskFactor(
                    factor_id=factor_id("hr", "stale_feed"),
                    dimension=self.dimension,
                    code="stale_historical_feed",
                    summary="Historical feed marked stale",
                    direction="increases_risk",
                    confidence=RiskConfidence.LOW,
                    explanation=f"+{thresholds.hr_stale_feed_points} points",
                )
            )
        if history.incomplete:
            points += thresholds.hr_incomplete_feed_points
            factors.append(
                RiskFactor(
                    factor_id=factor_id("hr", "incomplete_feed"),
                    dimension=self.dimension,
                    code="incomplete_historical_feed",
                    summary="Historical feed incomplete",
                    direction="increases_risk",
                    confidence=RiskConfidence.MEDIUM,
                    explanation=f"+{thresholds.hr_incomplete_feed_points} points",
                )
            )

        score = min(points, thresholds.hr_score_cap)
        incomplete = (
            history.incomplete
            or history.stale
            or history.availability == HistoricalReliabilityAvailability.PARTIAL
        )
        status = (
            DimensionEvidenceStatus.PARTIAL
            if incomplete
            else DimensionEvidenceStatus.AVAILABLE
        )
        confidence = RiskConfidence.MEDIUM if incomplete else RiskConfidence.HIGH
        if history.stale:
            confidence = RiskConfidence.LOW

        limitations = list(history.limitations) + [
            "Historical failures do not imply the current change will fail",
            "No causal relationship or production failure probability is claimed",
            "Only explicitly associated component evidence is scored",
        ]

        explanation = (
            f"Historical reliability score {score:.0f}/100 from "
            f"associated_events={len(associated)} "
            f"(ci_failures={counts.get('historical_ci_failure', 0)}, "
            f"deploy_failures={counts.get('deployment_failure', 0)}, "
            f"rollbacks={counts.get('rollback', 0)}, "
            f"incidents={counts.get('production_incident', 0)}); "
            f"affected_components={sorted(components)}. "
            "Not a production failure probability."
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

    @staticmethod
    def _envelope_evidence(
        history: HistoricalReliabilityResult,
    ) -> RiskEvidence:
        return RiskEvidence(
            evidence_id=evidence_id("hr", "envelope", history.repository_id),
            dimension=RiskDimension.HISTORICAL_RELIABILITY,
            source_kind=RiskEvidenceSourceKind.HISTORICAL_CHANGE,
            reference=history.repository_id,
            summary=(
                f"availability={history.availability.value}, "
                f"events={len(history.events)}, "
                f"examined={history.examined_event_count}, "
                f"sample_sufficient={history.sample_sufficient}, "
                f"duplicates_collapsed={history.duplicate_events_collapsed}, "
                f"stale={history.stale}, incomplete={history.incomplete}"
            ),
            confidence=RiskConfidence.MEDIUM,
            explanation=history.explanation,
        )

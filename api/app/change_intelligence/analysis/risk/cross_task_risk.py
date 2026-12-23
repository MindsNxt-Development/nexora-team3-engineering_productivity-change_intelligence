"""Cross-Task Risk factor from published cross-task findings."""

from __future__ import annotations

from app.change_intelligence.analysis.risk._common import (
    evidence_id,
    factor_id,
    impact_available,
    scored,
    unscored,
)
from app.change_intelligence.analysis.risk.context import RiskEvaluationInput
from app.change_intelligence.schemas.risk import (
    DimensionEvidenceStatus,
    DimensionRiskAssessment,
    RiskConfidence,
    RiskDimension,
    RiskEvidence,
    RiskEvidenceSourceKind,
    RiskFactor,
)

_DONE = {"done", "closed", "completed", "complete"}
_IN_PROGRESS = {"in progress", "in_progress", "working on it", "working_on_it", "in-progress"}
_TODO = {"to do", "todo", "to_do", "open", "backlog"}


def _is_done(status: object) -> bool:
    return str(status or "").strip().casefold() in _DONE


def _status_weight(status: object, thresholds) -> float:
    value = str(status or "").strip().casefold()
    if value in _DONE:
        return thresholds.cross_task_done_weight
    if value in _IN_PROGRESS:
        return thresholds.cross_task_in_progress_weight
    if value in _TODO:
        return thresholds.cross_task_todo_weight
    return thresholds.cross_task_todo_weight


def _causing_symbol(row: dict, symbols: list[str]) -> str:
    """The pull-request symbol that causes this finding."""
    import re

    reason = str(row.get("reason") or "")
    text = " ".join(
        [reason, " ".join(str(item) for item in (row.get("evidence") or []))]
    )
    # The subject of the finding is the pull-request symbol that causes it.
    subject = re.search(
        r"(?:rely on:\s*|edit\s+|behavior of\s+|behaviour of\s+|removes or renames\s+)([A-Za-z_][\w.]*)",
        reason,
    )
    if subject:
        leaf = subject.group(1).rstrip(".").split(".")[-1]
        for symbol in symbols:
            if symbol.split(".")[-1] == leaf:
                return symbol
        return leaf
    named = []
    for symbol in symbols:
        leaf = symbol.split(".")[-1]
        if re.search(rf"\b{re.escape(leaf)}\b", reason):
            named.append(symbol)
    if named:
        return named[0]
    for symbol in symbols:
        leaf = symbol.split(".")[-1]
        if re.search(rf"\b{re.escape(leaf)}\b", text):
            named.append(symbol)
    if named:
        return named[0]
    return str(row.get("task_id") or "unknown")


def conflict_kind(row: dict) -> str:
    """textual_or_semantic or same_function_clean_merge."""
    severity = str(row.get("severity") or "").strip().lower()
    if severity == "high":
        return "textual_or_semantic"
    if severity == "low":
        return "same_function_clean_merge"
    reason = str(row.get("reason") or "").casefold()
    if "removes or renames" in reason or "overlap" in reason or "textual" in reason or "semantic" in reason:
        return "textual_or_semantic"
    return "same_function_clean_merge"


class CrossTaskRiskEvaluator:
    dimension = RiskDimension.CROSS_TASK_RISK

    def evaluate_dimension(self, context: RiskEvaluationInput) -> DimensionRiskAssessment:
        weight = context.weight_for(self.dimension)
        thresholds = context.resolved_thresholds()
        impact = context.impact
        if not impact_available(impact) or impact.scope is None or impact.scope.semantic_scope is None:
            return unscored(
                dimension=self.dimension,
                weight=weight,
                status=DimensionEvidenceStatus.UNAVAILABLE,
                confidence=RiskConfidence.NONE,
                explanation="Cross-Task Risk not scored: cross-task findings are unavailable.",
                limitations=["Cross-task findings unavailable"],
                unscored_reason="Cross-task findings unavailable",
            )
        decision = impact.scope.semantic_scope.scope_decision
        if decision is None:
            return unscored(
                dimension=self.dimension,
                weight=weight,
                status=DimensionEvidenceStatus.UNAVAILABLE,
                confidence=RiskConfidence.NONE,
                explanation="Cross-Task Risk not scored: no scope decision.",
                limitations=["Scope decision unavailable"],
                unscored_reason="Cross-task findings unavailable",
            )
        notes = [str(item) for item in (decision.cross_task_notes or [])]
        impacts = [item for item in (decision.cross_task_impacts or []) if isinstance(item, dict)]
        if any("could not be completed" in note for note in notes) or (
            not impacts and any("not run" in note for note in notes)
        ):
            return unscored(
                dimension=self.dimension,
                weight=weight,
                status=DimensionEvidenceStatus.UNAVAILABLE,
                confidence=RiskConfidence.NONE,
                explanation="Cross-Task Risk not scored: cross-task judgement was not run.",
                limitations=notes,
                unscored_reason="Cross-task findings unavailable",
            )
        if not impacts:
            return unscored(
                dimension=self.dimension,
                weight=weight,
                status=DimensionEvidenceStatus.UNAVAILABLE,
                confidence=RiskConfidence.NONE,
                explanation="Cross-Task Risk not scored: no cross-task assessment is attached.",
                limitations=notes,
                unscored_reason="Cross-task findings unavailable",
            )

        changed_symbols: list[str] = []
        summary = impact.change_summary
        for item in summary.symbol_changes:
            change = str(getattr(item.change_kind, "value", item.change_kind))
            if change == "unchanged":
                continue
            name = item.qualname or item.name
            if name not in changed_symbols:
                changed_symbols.append(name)
        groups: dict[str, tuple[float, dict, str]] = {}
        evidence: list[RiskEvidence] = []
        factors: list[RiskFactor] = []
        for row in impacts:
            kind = str(row.get("impact_type") or "no_impact")
            task = str(row.get("task_id") or "other task")
            points = 0.0
            label = kind
            if kind == "regression_risk":
                if _is_done(row.get("status")):
                    points = thresholds.cross_task_high_points
                    label = "regression_risk on a Done task"
                else:
                    # A regression on a task that is not Done is still a regression,
                    # but the Done-task case is the specified high case.
                    points = thresholds.cross_task_low_points
                    label = "regression_risk on an unfinished task"
            elif kind == "conflict_risk":
                if conflict_kind(row) == "textual_or_semantic":
                    points = thresholds.cross_task_high_points
                    label = "conflict_risk (textual or semantic)"
                else:
                    points = thresholds.cross_task_low_points
                    label = "conflict_risk (same-function clean merge)"
            elif kind == "behaviour_change":
                points = thresholds.cross_task_high_points
                label = "behaviour_change on another task"
            elif kind == "possibly_impacted":
                points = thresholds.cross_task_possibly_points
                label = "possibly_impacted"
            elif kind == "implements_other_task":
                points = thresholds.cross_task_implements_points
                label = "implements_other_task"
            if points <= 0:
                continue
            points *= _status_weight(row.get("status"), thresholds)
            group = _causing_symbol(row, changed_symbols)
            previous = groups.get(group)
            if previous is None or points > previous[0]:
                groups[group] = (points, row, label)
        survival = 1.0
        for group, (points, row, label) in groups.items():
            task = str(row.get("task_id") or "other task")
            kind = str(row.get("impact_type") or "no_impact")
            survival *= 1.0 - points / 100.0
            ev = evidence_id("cross-task", group, task, kind)
            evidence.append(
                RiskEvidence(
                    evidence_id=ev,
                    dimension=self.dimension,
                    source_kind=RiskEvidenceSourceKind.SCOPE_COMPARISON,
                    reference=f"{task}::{group}",
                    summary=f"{group}: {task}: {label}",
                    confidence=RiskConfidence.MEDIUM,
                    explanation=f"{row.get('reason') or label} +{points:.0f} points",
                )
            )
            factors.append(
                RiskFactor(
                    factor_id=factor_id("cross-task", task, kind),
                    dimension=self.dimension,
                    code=kind,
                    summary=f"{task}: {label}",
                    direction="increases_risk",
                    evidence_ids=[ev],
                    confidence=RiskConfidence.MEDIUM,
                    explanation=f"+{points:.0f} points on this task",
                )
            )
        score = 100.0 * (1.0 - survival)
        explanation = (
            f"Cross-Task Risk score {score:.0f}/100 from {len(factors)} causing symbol group(s). "
            "Each group keeps its strongest status-weighted finding, and groups are combined "
            "with diminishing returns as 100 × (1 − Π(1 − p))."
        )
        return scored(
            dimension=self.dimension,
            weight=weight,
            score=score,
            status=DimensionEvidenceStatus.AVAILABLE,
            confidence=RiskConfidence.MEDIUM,
            explanation=explanation,
            limitations=notes,
            evidence=evidence,
            factors=factors,
        )

"""Shared helpers for Phase 5.5.2 risk evaluators."""

from __future__ import annotations

from hashlib import sha1

from app.change_intelligence.schemas.impact import ImpactEffectKind, ImpactFinding
from app.change_intelligence.schemas.repository_impact import (
    BaseHeadChangeSummary,
    FileRevisionChangeKind,
    UnifiedImpactAnalysisResult,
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


def evidence_id(*parts: str) -> str:
    digest = sha1("|".join(parts).encode()).hexdigest()[:16]
    return f"risk-ev:{digest}"


def factor_id(*parts: str) -> str:
    digest = sha1("|".join(parts).encode()).hexdigest()[:12]
    return f"risk-f:{digest}"


def clamp_score(value: float, cap: float = 100.0) -> float:
    return round(min(max(value, 0.0), cap), 6)


def module_roots(paths: list[str]) -> set[str]:
    roots: set[str] = set()
    for path in paths:
        parts = path.replace("\\", "/").split("/")
        if len(parts) == 1:
            roots.add("(repo-root)")
        else:
            roots.add(parts[0])
    return roots


def changed_file_paths(summary: BaseHeadChangeSummary) -> list[str]:
    return sorted(
        set(summary.added_files)
        | set(summary.modified_files)
        | set(summary.deleted_files)
    )


def direct_impact_paths(findings: list[ImpactFinding]) -> set[str]:
    return {
        f.impacted_path
        for f in findings
        if f.impact_effect == ImpactEffectKind.DIRECT and (f.depth or 0) == 1
    }


def transitive_impact_paths(findings: list[ImpactFinding]) -> set[str]:
    return {
        f.impacted_path
        for f in findings
        if f.impact_effect == ImpactEffectKind.INDIRECT or (f.depth or 0) >= 2
    }


def max_finding_depth(findings: list[ImpactFinding]) -> int:
    depths = [f.depth or 0 for f in findings]
    return max(depths) if depths else 0


def unscored(
    *,
    dimension: RiskDimension,
    weight: float,
    status: DimensionEvidenceStatus,
    confidence: RiskConfidence,
    explanation: str,
    limitations: list[str],
    evidence: list[RiskEvidence] | None = None,
    factors: list[RiskFactor] | None = None,
    unscored_reason: str | None = None,
) -> DimensionRiskAssessment:
    return DimensionRiskAssessment(
        unscored_reason=unscored_reason,
        dimension=dimension,
        weight=weight,
        score=None,
        status=status,
        confidence=confidence,
        evidence=evidence or [],
        factors=factors or [],
        explanation=explanation,
        limitations=limitations,
        scored=False,
    )


def scored(
    *,
    dimension: RiskDimension,
    weight: float,
    score: float,
    status: DimensionEvidenceStatus,
    confidence: RiskConfidence,
    explanation: str,
    limitations: list[str],
    evidence: list[RiskEvidence],
    factors: list[RiskFactor],
    unscored_reason: str | None = None,
) -> DimensionRiskAssessment:
    return DimensionRiskAssessment(
        unscored_reason=unscored_reason,
        dimension=dimension,
        weight=weight,
        score=clamp_score(score),
        status=status,
        confidence=confidence,
        evidence=evidence,
        factors=factors,
        explanation=explanation,
        limitations=limitations,
        scored=True,
    )


def impact_available(impact: UnifiedImpactAnalysisResult | None) -> bool:
    return impact is not None and impact.change_summary is not None


def has_structural_change_signal(impact: UnifiedImpactAnalysisResult) -> bool:
    summary = impact.change_summary
    return bool(
        summary.added_files
        or summary.modified_files
        or summary.deleted_files
        or summary.symbol_changes
        or impact.findings
    )


def unavailable_file_count(summary: BaseHeadChangeSummary) -> int:
    return sum(
        1
        for item in summary.file_changes
        if item.change_kind == FileRevisionChangeKind.COMPARISON_UNAVAILABLE
    )


def change_summary_evidence(
    impact: UnifiedImpactAnalysisResult,
    dimension: RiskDimension,
) -> RiskEvidence:
    summary = impact.change_summary
    return RiskEvidence(
        evidence_id=evidence_id("change_summary", impact.analysis_id, dimension.value),
        dimension=dimension,
        source_kind=RiskEvidenceSourceKind.CHANGE_SUMMARY,
        reference=impact.analysis_id,
        summary=(
            f"files +{len(summary.added_files)} ~{len(summary.modified_files)} "
            f"-{len(summary.deleted_files)}; "
            f"symbols +{summary.added_symbol_count} ~{summary.modified_symbol_count} "
            f"-{summary.deleted_symbol_count}"
        ),
        confidence=RiskConfidence.HIGH,
        revision=impact.head_revision,
        related_analysis_id=impact.analysis_id,
        explanation=summary.explanation,
    )

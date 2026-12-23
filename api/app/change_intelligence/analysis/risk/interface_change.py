"""Interface Change factor: renamed, removed, and signature-changed symbols."""

from __future__ import annotations

import ast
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
    collect_callers,
    collect_facts,
    function_signature_issues,
    is_product_path,
    member_changes,
    mentions,
    other_open_pr_references,
    _symbol_node,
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


class InterfaceChangeEvaluator:
    dimension = RiskDimension.INTERFACE_CHANGE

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
                explanation="Interface Change not scored: Impact Analysis is unavailable.",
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
                explanation="Interface Change not scored: base and head sources are unavailable.",
                limitations=["Source unavailable"],
                unscored_reason="Source unavailable",
            )

        total = 0.0
        member_items: list[tuple] = []
        evidence: list[RiskEvidence] = []
        factors: list[RiskFactor] = []
        for symbol in facts.symbols:
            if not is_product_path(symbol.path):
                continue
            if symbol.change == "modified":
                members = member_changes(
                    facts.base_sources.get(symbol.path) or "",
                    facts.head_sources.get(symbol.path) or "",
                    symbol.name,
                    facts.head_sources,
                )
                if members is not None:
                    base_members = member_changes(
                        facts.base_sources.get(symbol.path) or "",
                        facts.head_sources.get(symbol.path) or "",
                        symbol.name,
                        facts.base_sources,
                    ) or []
                    base_readers = {item.name: item.readers for item in base_members}
                    for member in members:
                        readers = max(member.readers, base_readers.get(member.name, 0))
                        if member.kind == "optional_added":
                            member_points = thresholds.interface_optional_member_points
                            label = f"optional member {symbol.name}.{member.name} added"
                        elif member.kind == "breaking":
                            member_points = thresholds.interface_breaking_member_points
                            label = (
                                f"breaking member change of {symbol.name}.{member.name}: "
                                "removed, renamed, required, or inserted before existing positional fields"
                            )
                        else:
                            scale = thresholds.interface_member_type_unread_factor + (
                                (1.0 - thresholds.interface_member_type_unread_factor)
                                * min(readers, thresholds.interface_member_reader_saturation)
                                / thresholds.interface_member_reader_saturation
                            )
                            member_points = thresholds.interface_member_type_points * scale
                            label = (
                                f"type of {symbol.name}.{member.name} changed; "
                                f"{readers} product symbol(s) read that member"
                            )
                        member_items.append((symbol, member.name, member_points, label))
                    continue
            if symbol.change == "deleted":
                kind = "renamed" if symbol.renamed_to else "removed"
                base = thresholds.interface_removed_points
                old_name = symbol.name
                if symbol.renamed_to:
                    old_fn = _symbol_node(facts.base_sources.get(symbol.path) or "", symbol.name)
                    partner = next(
                        (
                            item
                            for item in facts.symbols
                            if item.change == "added" and item.name == symbol.renamed_to
                        ),
                        None,
                    )
                    new_fn = (
                        _symbol_node(facts.head_sources.get(partner.path) or "", partner.name)
                        if partner is not None
                        else None
                    )
                    if isinstance(old_fn, (ast.FunctionDef, ast.AsyncFunctionDef)) and isinstance(
                        new_fn, (ast.FunctionDef, ast.AsyncFunctionDef)
                    ):
                        for issue in function_signature_issues(old_fn, new_fn):
                            if issue.kind == "compatible":
                                points = thresholds.interface_optional_member_points
                            elif issue.kind == "moderate":
                                points = thresholds.interface_member_type_points
                            else:
                                points = thresholds.interface_breaking_member_points
                            member_items.append(
                                (
                                    symbol,
                                    issue.name,
                                    points,
                                    f"{issue.kind} signature change of renamed {symbol.name}: {issue.detail}",
                                )
                            )
            elif symbol.change == "modified":
                old_fn = _symbol_node(facts.base_sources.get(symbol.path) or "", symbol.name)
                new_fn = _symbol_node(facts.head_sources.get(symbol.path) or "", symbol.name)
                if isinstance(old_fn, (ast.FunctionDef, ast.AsyncFunctionDef)) and isinstance(
                    new_fn, (ast.FunctionDef, ast.AsyncFunctionDef)
                ):
                    issues = function_signature_issues(old_fn, new_fn)
                    if not issues:
                        continue
                    base_graph = getattr(impact, "base_dependency_graph", None) or impact.head_dependency_graph
                    base_callers = collect_callers(
                        base_graph,
                        symbol.path,
                        symbol.name,
                        internal_names={symbol.name.split(".")[-1]},
                        sources=facts.base_sources,
                    )
                    head_callers = collect_callers(
                        impact.head_dependency_graph,
                        symbol.path,
                        symbol.name,
                        internal_names={symbol.name.split(".")[-1]},
                        sources=facts.head_sources,
                    )
                    unresolved = set(head_callers.unresolved_internal)
                    for caller in base_callers.direct_product | base_callers.direct_test:
                        caller_path, _, _caller = caller.partition("::")
                        head_body = facts.head_sources.get(caller_path)
                        base_body = facts.base_sources.get(caller_path)
                        if head_body is None or not mentions(head_body, symbol.name):
                            continue
                        if head_body == base_body:
                            unresolved.add(caller)
                    other = other_open_pr_references(facts, symbol.name)
                    in_repo = base_callers.direct_product | base_callers.direct_test
                    product_callers = len(base_callers.direct_product)
                    for issue in issues:
                        if issue.kind == "compatible":
                            points = thresholds.interface_optional_member_points
                            label = f"compatible signature change of {symbol.name}: {issue.detail}"
                        elif issue.kind == "moderate":
                            scale = thresholds.interface_member_type_unread_factor + (
                                (1.0 - thresholds.interface_member_type_unread_factor)
                                * min(product_callers, thresholds.interface_member_reader_saturation)
                                / thresholds.interface_member_reader_saturation
                            )
                            points = thresholds.interface_member_type_points * scale
                            label = f"moderate signature change of {symbol.name}: {issue.detail}"
                        else:
                            points = thresholds.interface_breaking_member_points
                            if unresolved or other:
                                points = min(100.0, points + thresholds.interface_breaking_exposure_points)
                            elif in_repo:
                                points *= thresholds.interface_breaking_updated_factor
                            else:
                                points *= thresholds.interface_breaking_updated_factor
                            label = f"breaking signature change of {symbol.name}: {issue.detail}"
                        member_items.append((symbol, issue.name, points, label))
                    continue
                if not symbol.signature_changed:
                    continue
                kind = "signature-changed"
                base = thresholds.interface_signature_points
                old_name = symbol.name
            else:
                continue

            # Callers of the old interface on the base revision.
            base_graph = getattr(impact, "base_dependency_graph", None) or impact.head_dependency_graph
            base_callers = collect_callers(
                base_graph,
                symbol.path,
                old_name,
                internal_names={old_name.split(".")[-1]},
                sources=facts.base_sources,
            )
            head_callers = collect_callers(
                impact.head_dependency_graph,
                symbol.path,
                old_name,
                internal_names={old_name.split(".")[-1]},
                sources=facts.head_sources,
            )
            unresolved = set(head_callers.unresolved_internal)
            # A caller still present at head that still names the old interface is unresolved.
            remaining = set()
            for caller in base_callers.direct_product | base_callers.direct_test:
                caller_path, _, _caller = caller.partition("::")
                head_body = facts.head_sources.get(caller_path)
                base_body = facts.base_sources.get(caller_path)
                if head_body is None or not mentions(head_body, old_name):
                    continue
                if kind == "signature-changed":
                    if head_body == base_body:
                        remaining.add(caller)
                else:
                    remaining.add(caller)
            unresolved |= remaining
            other = other_open_pr_references(facts, old_name)
            in_repo = base_callers.direct_product | base_callers.direct_test
            points = base
            notes = [f"{kind} {old_name} +{base:.0f}"]
            if unresolved:
                points += thresholds.interface_unresolved_caller_points
                notes.append(
                    f"{len(unresolved)} unresolved in-repo caller(s) "
                    f"+{thresholds.interface_unresolved_caller_points:.0f}"
                )
            if other:
                points += thresholds.interface_other_open_pr_points
                notes.append(
                    f"referenced by other open PR(s) {', '.join(other)} "
                    f"+{thresholds.interface_other_open_pr_points:.0f}"
                )
            if in_repo and not unresolved and not other:
                points *= thresholds.interface_all_callers_updated_factor
                notes.append(
                    "all in-repo callers updated × "
                    f"{thresholds.interface_all_callers_updated_factor:.1f}"
                )
            elif not in_repo and not unresolved and not other:
                points *= thresholds.interface_no_caller_factor
                notes.append(
                    f"no in-repo callers × {thresholds.interface_no_caller_factor:.1f}"
                )
            total += points
            ev = evidence_id("interface", symbol.path, old_name, kind)
            evidence.append(
                RiskEvidence(
                    evidence_id=ev,
                    dimension=self.dimension,
                    source_kind=RiskEvidenceSourceKind.CHANGE_SUMMARY,
                    reference=f"{symbol.path}::{old_name}",
                    summary=f"{kind} {old_name}",
                    confidence=RiskConfidence.HIGH,
                    file_path=symbol.path,
                    explanation="; ".join(notes),
                )
            )
            factors.append(
                RiskFactor(
                    factor_id=factor_id("interface", symbol.path, old_name, kind),
                    dimension=self.dimension,
                    code=kind.replace("-", "_"),
                    summary=f"{kind} {old_name}: " + "; ".join(notes),
                    direction="increases_risk",
                    evidence_ids=[ev],
                    confidence=RiskConfidence.HIGH,
                    explanation=f"+{points:.1f} points",
                )
            )
        symbol_score = 100.0 * (1.0 - math.exp(-total / 30.0))
        survival = 1.0 - symbol_score / 100.0
        for symbol, member_name, member_points, label in member_items:
            survival *= 1.0 - member_points / 100.0
            ev = evidence_id("interface-member", symbol.path, symbol.name, member_name)
            evidence.append(
                RiskEvidence(
                    evidence_id=ev,
                    dimension=self.dimension,
                    source_kind=RiskEvidenceSourceKind.CHANGE_SUMMARY,
                    reference=f"{symbol.path}::{symbol.name}.{member_name}",
                    summary=label,
                    confidence=RiskConfidence.HIGH,
                    file_path=symbol.path,
                    explanation=f"+{member_points:.1f} member-level points",
                )
            )
            factors.append(
                RiskFactor(
                    factor_id=factor_id("interface-member", symbol.path, symbol.name, member_name),
                    dimension=self.dimension,
                    code="member_change",
                    summary=label,
                    direction="increases_risk",
                    evidence_ids=[ev],
                    confidence=RiskConfidence.HIGH,
                    explanation=f"+{member_points:.1f} points",
                )
            )
        score = 100.0 * (1.0 - survival)
        explanation = (
            f"Interface Change score {score:.0f}/100 from renamed, removed, and "
            "signature-changed product symbols and member-level class changes. "
            "Member changes are combined with diminishing returns."
        )
        return scored(
            dimension=self.dimension,
            weight=weight,
            score=score,
            status=DimensionEvidenceStatus.AVAILABLE,
            confidence=RiskConfidence.HIGH if facts.other_open_pr_sources else RiskConfidence.MEDIUM,
            explanation=explanation,
            limitations=[]
            if facts.other_open_pr_sources
            else ["Other open pull requests were not available for interface references"],
            evidence=evidence,
            factors=factors,
        )

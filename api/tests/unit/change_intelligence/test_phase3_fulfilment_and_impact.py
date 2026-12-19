"""Phase 3 fulfilment guards, label normalisation, and reverse callers."""

from __future__ import annotations

from app.change_intelligence.analysis.fulfilment_judge import apply_fulfilment_guards
from app.change_intelligence.analysis.hunk_scope_verdict import (
    HunkAttribution,
    normalize_contribution_labels,
    scope_verdict_from_hunks,
)
from app.change_intelligence.analysis.symbol_callers import (
    python_callers_in_source,
    text_search_callers,
)


def test_implements_without_criteria_normalises_to_unrelated() -> None:
    rows, notes = normalize_contribution_labels(
        [
            HunkAttribution(
                hunk_id="a#1",
                path="src/app.py",
                role="implements",
                serves_criteria=(),
                what_it_does="Changes a helper.",
                evidence_lines=("+x = 1",),
                path_kind="source",
            )
        ]
    )
    assert rows[0].role == "unrelated"
    assert notes[0]["from_role"] == "implements"
    verdict = scope_verdict_from_hunks(rows)
    assert verdict.scope_verdict == "out_of_scope"


def test_unproven_only_when_evidence_was_not_inspected() -> None:
    label, _, guard = apply_fulfilment_guards(
        {
            "evidence_inspected": True,
            "has_implementation": True,
            "has_asserting_test": True,
        },
        "unproven",
        "unsure",
    )
    assert label == "delivered_by_pr"
    assert guard is not None
    label, _, _ = apply_fulfilment_guards(
        {
            "evidence_inspected": False,
            "has_implementation": True,
            "has_asserting_test": True,
        },
        "delivered_by_pr",
        "looks done",
    )
    assert label == "unproven"


def test_python_and_text_search_find_reverse_callers() -> None:
    source = "from svc import compute\n\ndef handle():\n    return compute()\n"
    assert python_callers_in_source("api/handlers.py", source, {"compute"}) == [
        ("handle", "compute")
    ]
    findings = text_search_callers(
        {"web/page.ts": "compute()", "svc.py": "def compute():\n    return 1\n"},
        symbol_names={"compute"},
        exclude_paths={"svc.py"},
    )
    assert findings
    assert findings[0].confidence.value == "low"
    assert "text search" in findings[0].explanation


def test_baseline_excerpts_include_unchanged_head_proof() -> None:
    from app.change_intelligence.analysis.scope_validation_llm import _baseline_excerpts_for
    from app.change_intelligence.schemas.requirement_evidence import (
        EvidenceItemKind,
        EvidenceNovelty,
        EvidenceSelectionReason,
        RequirementEvidencePackage,
        RetrievedEvidenceItem,
    )

    package = RequirementEvidencePackage(
        requirement_id="req:1",
        statement="Inactive members cannot start a reserved session.",
        source_kind="acceptance_criterion",
        items=[
            RetrievedEvidenceItem(
                evidence_id="reqev-001",
                kind=EvidenceItemKind.BASELINE_SOURCE,
                path="src/members.py",
                revision_role="head",
                excerpt="def validate_member_active(member):\n    if not member.active:\n        raise InactiveMemberError()",
                symbol_name="validate_member_active",
                selection_reason=EvidenceSelectionReason.BASELINE_IMPLEMENTATION,
                selection_explanation="Unchanged helper.",
                novelty=EvidenceNovelty.UNCHANGED,
            )
        ],
    )
    excerpts = _baseline_excerpts_for(package, package.statement)
    assert excerpts
    assert excerpts[0]["path"] == "src/members.py"

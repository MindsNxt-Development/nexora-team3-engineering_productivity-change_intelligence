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


def test_supports_without_criteria_on_non_test_hunk_normalises_to_unrelated() -> None:
    rows, notes = normalize_contribution_labels(
        [
            HunkAttribution(
                hunk_id="src#1",
                path="src/service.py",
                role="implements",
                serves_criteria=("req:ac:example:1",),
                what_it_does="Adds the requested behaviour.",
                evidence_lines=("+    return compute()",),
                path_kind="source",
            ),
            HunkAttribution(
                hunk_id="src#2",
                path="src/helpers.py",
                role="supports",
                serves_criteria=(),
                what_it_does="Changes a helper.",
                evidence_lines=("+x = 1",),
                path_kind="source",
            ),
        ]
    )
    assert rows[1].role == "unrelated"
    assert notes[0]["from_role"] == "supports"
    assert notes[0]["to_role"] == "unrelated"
    verdict = scope_verdict_from_hunks(rows)
    assert verdict.scope_verdict == "partially_in_scope"


def test_test_file_helper_keeps_role_test_and_stays_in_scope() -> None:
    rows, notes = normalize_contribution_labels(
        [
            HunkAttribution(
                hunk_id="src#1",
                path="src/service.py",
                role="implements",
                serves_criteria=("req:ac:example:1",),
                what_it_does="Adds the requested behaviour.",
                evidence_lines=("+    return compute()",),
                path_kind="source",
            ),
            HunkAttribution(
                hunk_id="test#1",
                path="tests/test_service.py",
                role="supports",
                serves_criteria=(),
                what_it_does="Adds a helper used by the tests.",
                evidence_lines=("+def _fixture():",),
                path_kind="test",
            ),
        ]
    )
    assert rows[1].role == "test"
    assert rows[1].serves_criteria == ()
    assert notes[0]["from_role"] == "supports"
    assert notes[0]["to_role"] == "test"
    verdict = scope_verdict_from_hunks(rows)
    assert verdict.scope_verdict == "in_scope"
    unrelated_non_test = [
        item
        for item in rows
        if item.role == "unrelated" and item.path_kind != "test"
    ]
    assert unrelated_non_test == []


def test_guards_never_raise_an_unproven_label() -> None:
    label, _, guard = apply_fulfilment_guards(
        {
            "evidence_inspected": True,
            "has_implementation": True,
            "has_asserting_test": True,
        },
        "unproven",
        "unsure",
    )
    assert label == "unproven"
    assert guard is None
    label, _, guard = apply_fulfilment_guards(
        {
            "evidence_inspected": True,
            "has_implementation": False,
            "has_asserting_test": False,
        },
        "unproven",
        "unsure",
    )
    assert label == "not_delivered"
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

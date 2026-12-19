"""Close-out tests for scope roll-up, confidence, gate negatives, and linking."""

from __future__ import annotations

from app.change_intelligence.analysis.scope_assessment_gate import (
    _RequirementResult,
    _candidate_rejection_category,
)
from app.change_intelligence.analysis.scope_assessment_utils import (
    _package_catalogue,
    corpus_low_signal_terms,
)
from app.change_intelligence.analysis.scope_decision import (
    decision_confidence,
    scope_rollup,
)
from app.change_intelligence.providers.task_link import extract_explicit_task_ids
from app.change_intelligence.schemas.analysis import EvidenceCertainty
from app.change_intelligence.schemas.requirement_evidence import (
    EvidenceItemKind,
    EvidenceNovelty,
    EvidenceSelectionReason,
    RequirementEvidencePackage,
    RetrievedEvidenceItem,
)
from app.change_intelligence.schemas.semantic_scope import (
    RequirementSemanticAssessment,
    SemanticFulfilmentClassification,
)


def _row(
    requirement_id: str,
    classification: SemanticFulfilmentClassification,
    *,
    method: str = "llm",
) -> RequirementSemanticAssessment:
    return RequirementSemanticAssessment(
        requirement_id=requirement_id,
        statement=f"Criterion {requirement_id}",
        source_kind="acceptance_criterion",
        classification=classification,
        certainty=EvidenceCertainty.MEDIUM,
        explanation="fixture",
        assessment_method=method,  # type: ignore[arg-type]
    )


def test_scope_rollup_truth_table() -> None:
    """Truth table for scope_rollup.

    | case | labels | paths inspected | unrelated file | verdict |
    | all insufficient | yes | no | insufficient_evidence |
    | implements + unrelated file | yes | yes | partially_in_scope |
    | all unrelated/not_implemented | yes | no | out_of_scope |
    | insufficient, no contribution, paths incomplete | no | no | insufficient_evidence |
    | contradicts only | yes | no | in_scope |
    """
    insufficient = [
        _row("ac1", SemanticFulfilmentClassification.INSUFFICIENT_EVIDENCE),
        _row("ac2", SemanticFulfilmentClassification.INSUFFICIENT_EVIDENCE),
    ]
    assert (
        scope_rollup(insufficient, evidence_inspected=True)
        == "insufficient_evidence"
    )
    mixed = [
        _row("ac1", SemanticFulfilmentClassification.IMPLEMENTS),
        _row("ac2", SemanticFulfilmentClassification.RELATED_SUPPORTING),
    ]
    assert (
        scope_rollup(
            mixed,
            evidence_inspected=True,
            unrelated_changed_path=True,
        )
        == "partially_in_scope"
    )
    negatives = [
        _row("ac1", SemanticFulfilmentClassification.UNRELATED),
        _row("ac2", SemanticFulfilmentClassification.NOT_IMPLEMENTED),
    ]
    assert (
        scope_rollup(
            negatives,
            evidence_inspected=True,
            all_changed_paths_inspected=True,
        )
        == "out_of_scope"
    )
    assert (
        scope_rollup(
            [
                _row("ac1", SemanticFulfilmentClassification.INSUFFICIENT_EVIDENCE),
                _row("ac2", SemanticFulfilmentClassification.RELATED_SUPPORTING),
            ],
            evidence_inspected=False,
            all_changed_paths_inspected=False,
        )
        == "insufficient_evidence"
    )
    contradicted = [_row("ac1", SemanticFulfilmentClassification.CONTRADICTS)]
    assert scope_rollup(contradicted, evidence_inspected=True) == "in_scope"
    assert scope_rollup(contradicted, evidence_inspected=True) != "out_of_scope"
    mixed_unproven = [
        _row("ac1", SemanticFulfilmentClassification.INSUFFICIENT_EVIDENCE),
        _row("ac2", SemanticFulfilmentClassification.RELATED_SUPPORTING),
    ]
    assert (
        scope_rollup(
            mixed_unproven,
            evidence_inspected=True,
            all_changed_paths_inspected=True,
        )
        == "insufficient_evidence"
    )


def test_confidence_rule() -> None:
    accepted = [_row("ac1", SemanticFulfilmentClassification.IMPLEMENTS)]
    assert (
        decision_confidence(
            accepted,
            evidence_complete=True,
            llm_failed=False,
            changed_content_complete=True,
            context_omitted=False,
        )
        == "high"
    )
    assert (
        decision_confidence(
            accepted,
            evidence_complete=True,
            llm_failed=False,
            changed_content_complete=True,
            context_omitted=True,
        )
        == "medium"
    )
    assert (
        decision_confidence(
            accepted,
            evidence_complete=False,
            llm_failed=False,
            changed_content_complete=False,
        )
        == "low"
    )
    fallback = [
        _row(
            "ac1",
            SemanticFulfilmentClassification.UNRELATED,
            method="deterministic",
        )
    ]
    assert (
        decision_confidence(
            fallback,
            evidence_complete=True,
            llm_failed=False,
            changed_content_complete=True,
        )
        == "low"
    )


def _diff_package() -> RequirementEvidencePackage:
    item = RetrievedEvidenceItem(
        evidence_id="reqev-001",
        kind=EvidenceItemKind.DIFF,
        path="src/search.py",
        revision_role="diff",
        excerpt="+def search(query):\n+    return lookup(query)\n",
        selection_reason=EvidenceSelectionReason.CHANGED_DIFF_MATCH,
        selection_explanation="Inspected pull-request diff.",
        novelty=EvidenceNovelty.INTRODUCED_BY_PR,
    )
    return RequirementEvidencePackage(
        requirement_id="req:ac:1",
        statement="A fourth borrow is rejected.",
        source_kind="acceptance_criterion",
        items=[item],
        pr_change_inspection_complete=True,
        retrieval_complete=False,
        baseline_complete=False,
    )


def test_unrelated_reply_with_inspected_diff_is_accepted() -> None:
    package = _diff_package()
    candidate = _RequirementResult(
        requirement_id="req:ac:1",
        classification="unrelated",
        rationale="The diff only adds search and does not change borrowing.",
        evidence_refs=["reqev-001"],
        interpretation={
            "expected_behaviour": "A fourth borrow is rejected.",
            "inputs_outputs": "borrow request",
            "preconditions": "member exists",
            "state_changes": "none in this diff",
            "success_failure": "rejection",
            "error_handling": "error",
            "observable_evidence": "diff",
        },
        unrelated_changes=[
            {
                "description": "Adds a search helper.",
                "evidence_refs": ["reqev-001"],
            }
        ],
    )
    assert (
        _candidate_rejection_category(
            candidate,
            _package_catalogue(package),
            requirement_statement=package.statement,
            package=package,
        )
        is None
    )


def test_unrelated_reply_with_no_citations_is_accepted_when_diff_inspected() -> None:
    package = _diff_package()
    candidate = _RequirementResult(
        requirement_id="req:ac:1",
        classification="unrelated",
        rationale="No implementation evidence for this criterion exists in the diff.",
        evidence_refs=[],
        interpretation={
            "expected_behaviour": "A fourth borrow is rejected.",
            "inputs_outputs": "borrow request",
            "preconditions": "member exists",
            "state_changes": "none",
            "success_failure": "rejection",
            "error_handling": "error",
            "observable_evidence": "none in the diff",
        },
    )
    assert (
        _candidate_rejection_category(
            candidate,
            _package_catalogue(package),
            requirement_statement=package.statement,
            package=package,
        )
        is None
    )


def test_not_implemented_reply_citing_inspected_diff_is_accepted() -> None:
    package = _diff_package()
    candidate = _RequirementResult(
        requirement_id="req:ac:1",
        classification="not_implemented",
        rationale="The inspected diff does not reject a fourth borrow.",
        evidence_refs=["reqev-001"],
        interpretation={
            "expected_behaviour": "A fourth borrow is rejected.",
            "inputs_outputs": "borrow request",
            "preconditions": "member exists",
            "state_changes": "none",
            "success_failure": "rejection",
            "error_handling": "error",
            "observable_evidence": "diff",
        },
        missing_functionality=[
            {
                "description": "No rejection of a fourth borrow appears in the diff.",
                "evidence_refs": ["reqev-001"],
            }
        ],
    )
    assert (
        _candidate_rejection_category(
            candidate,
            _package_catalogue(package),
            requirement_statement=package.statement,
            package=package,
        )
        is None
    )


def test_explicit_task_id_is_read_from_pr_text_not_domain_words() -> None:
    assert extract_explicit_task_ids(
        "Refund window",
        "Implements team2:task:refund-window",
        "feature/refund",
    ) == ["team2:task:refund-window"]
    assert extract_explicit_task_ids("Search books", "borrow loan member", "main") == []


def test_corpus_specificity_marks_repeated_terms_low_signal() -> None:
    low = corpus_low_signal_terms(
        [
            "refund payment window",
            "refund payment receipt",
            "refund payment ledger",
        ]
    )
    assert "refund" in low
    assert "window" not in low

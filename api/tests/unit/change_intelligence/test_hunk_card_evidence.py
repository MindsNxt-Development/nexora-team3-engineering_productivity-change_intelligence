"""Published fulfilment cards keep only attributed hunk evidence."""

from __future__ import annotations

import json

import pytest

from app.change_intelligence.analysis.hunk_inventory import DiffHunk
from app.change_intelligence.analysis.hunk_scope_verdict import HunkAttribution
from app.change_intelligence.analysis.scope_validation_llm import _assess_hunk_fulfilment
from app.change_intelligence.schemas.analysis import EvidenceCertainty
from app.change_intelligence.schemas.repository_impact import (
    ScopeComparisonAvailability,
    TaskScopeComparisonResult,
)
from app.change_intelligence.schemas.scope_evidence import ScopeEvidenceSpine, ScopeTaskEvidence
from app.change_intelligence.schemas.semantic_scope import (
    OverallSemanticScopeClassification,
    RequirementSemanticAssessment,
    ScopeDecisionRecord,
    SemanticFulfilmentClassification,
    SemanticScopeAnalysis,
    SemanticScopeSummary,
)
from app.change_intelligence.services.poc_dashboard import _evidence_items_for_requirement
from app.llm.models import LLMCompletion, LLMCompletionRequest
from app.llm.service import LLMService

_REQ = "req:ac:example:1"
_LINE = "+    return compute(limit)"


class _FulfilmentModel:
    model = "test-model"
    provider_name = "test"

    def __init__(self, label: str) -> None:
        self.label = label

    async def complete(self, request: LLMCompletionRequest) -> LLMCompletion:
        user = next(item.content for item in request.messages if item.role == "user")
        payload = json.loads(user)
        rows = [
            {
                "requirement_id": item["requirement_id"],
                "label": self.label,
                "rationale": "The attributed changed lines implement the criterion.",
            }
            for item in payload["criteria"]
        ]
        return LLMCompletion(content=json.dumps({"criteria": rows}), model=self.model)

    def connection_report(self, **kwargs):
        raise AssertionError("connection_report is unused")


def _hunk(*, evidence_lines: tuple[str, ...] = (_LINE,), changed: tuple[str, ...] = (_LINE,)) -> DiffHunk:
    return DiffHunk(
        hunk_id="src/service.py#1",
        path="src/service.py",
        header="@@ -1,2 +1,3 @@",
        old_start=1,
        new_start=1,
        added_lines=changed,
        removed_lines=(),
        changed_lines=changed,
        enclosing_symbol="compute",
        symbol_limitation=None,
        path_kind="source",
        body_lines=(" def compute():", "     return 0", _LINE),
        head_source="def compute():\n    return 0\n    return compute(limit)\n",
    )


def _attribution(*, evidence_lines: tuple[str, ...] = (_LINE,)) -> HunkAttribution:
    return HunkAttribution(
        hunk_id="src/service.py#1",
        path="src/service.py",
        role="implements",
        serves_criteria=(_REQ,),
        what_it_does="Returns the computed value.",
        evidence_lines=evidence_lines,
        path_kind="source",
        enclosing_symbol="compute",
    )


def _result() -> TaskScopeComparisonResult:
    assessment = RequirementSemanticAssessment(
        requirement_id=_REQ,
        statement="The service returns the computed limit.",
        source_kind="acceptance_criterion",
        classification=SemanticFulfilmentClassification.INSUFFICIENT_EVIDENCE,
        certainty=EvidenceCertainty.LOW,
        explanation="Not yet judged.",
    )
    semantic = SemanticScopeAnalysis(
        overall_classification=OverallSemanticScopeClassification.INSUFFICIENT_EVIDENCE,
        summary=SemanticScopeSummary(explanation="Pending fulfilment."),
        requirements=[assessment],
        evaluated_requirement_count=1,
        explanation="Pending fulfilment.",
        scope_decision=ScopeDecisionRecord(
            scope_verdict="in_scope",
            hunk_attributions=[
                {
                    "hunk_id": "src/service.py#1",
                    "path": "src/service.py",
                    "role": "implements",
                    "serves_criteria": [_REQ],
                    "evidence_lines": [_LINE],
                    "path_kind": "source",
                    "enclosing_symbol": "compute",
                }
            ],
        ),
    )
    return TaskScopeComparisonResult(
        availability=ScopeComparisonAvailability.AVAILABLE,
        explanation="Scope comparison is available.",
        evidence_spine=ScopeEvidenceSpine(
            task=ScopeTaskEvidence(
                task_id="task:example",
                title="Compute the limit",
                acceptance_criteria=["The service returns the computed limit."],
            )
        ),
        semantic_scope=semantic,
    )


@pytest.mark.asyncio
async def test_delivered_criterion_in_published_record_has_attributed_evidence_line() -> None:
    hunk = _hunk()
    attribution = _attribution()
    result = await _assess_hunk_fulfilment(
        _result(),
        {"hunks": [hunk], "attributions": [attribution]},
        LLMService(_FulfilmentModel("delivered_by_pr")),
    )
    semantic = result.semantic_scope
    assert semantic is not None
    published = [
        item
        for item in semantic.requirements
        if item.classification == SemanticFulfilmentClassification.IMPLEMENTS
    ]
    assert published
    for item in published:
        attributed = [
            citation
            for citation in item.evidence
            if citation.kind in {"implementation_hunk", "test_hunk"}
            and (citation.excerpt or "").strip()
        ]
        assert attributed, item.requirement_id
        assert any(_LINE in (citation.excerpt or "") for citation in attributed)
        assert attributed[0].path == "src/service.py"
        assert attributed[0].symbol_stable_key == "compute"
        shown = _evidence_items_for_requirement(
            item,
            None,
            {},
            [],
            hunk_pipeline=True,
        )
        assert shown
        assert all(row.kind in {"implementation_hunk", "test_hunk"} for row in shown)
        assert any(_LINE in (row.excerpt or "") for row in shown)


@pytest.mark.asyncio
async def test_delivered_without_attributed_lines_is_downgraded_to_unproven() -> None:
    hunk = _hunk(changed=())
    attribution = _attribution(evidence_lines=())
    result = await _assess_hunk_fulfilment(
        _result(),
        {"hunks": [hunk], "attributions": [attribution]},
        LLMService(_FulfilmentModel("delivered_by_pr")),
    )
    semantic = result.semantic_scope
    assert semantic is not None
    item = semantic.requirements[0]
    assert item.classification == SemanticFulfilmentClassification.INSUFFICIENT_EVIDENCE
    assert item.assessment_trace is not None
    assert any(
        override.component == "fulfilment_evidence"
        for override in item.assessment_trace.overrides
    )
    assert any(
        "no attributed hunk evidence" in note for note in semantic.limitations
    )

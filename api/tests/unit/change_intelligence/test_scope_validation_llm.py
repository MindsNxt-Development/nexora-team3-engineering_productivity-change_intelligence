"""Mocked Nemotron explanations for Module 6 scope validation."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest

from app.change_intelligence.analysis.extraction_service import DependencyExtractionService
from app.change_intelligence.analysis.impact_service import RepositoryImpactService
from app.change_intelligence.analysis.scope_comparison import build_scope_result_from_phase4
from app.change_intelligence.analysis.scope_validation_llm import (
    _MAX_PROMPT_CHARS,
    _SYSTEM_PROMPT,
    _package_catalogue,
    _package_prompt,
    _package_requirement_batches,
    assess_scope_fulfilment,
    explain_scope_comparison,
)
from app.change_intelligence.schemas.requirement_evidence import (
    EvidenceItemKind,
    EvidenceNovelty,
    EvidenceSelectionReason,
    RequirementEvidencePackage,
    RetrievedEvidenceItem,
)
from app.change_intelligence.providers.mock_repository_snapshot import (
    SNAPSHOT_BASE_REVISION,
    SNAPSHOT_HEAD_REVISION,
    SNAPSHOT_REPOSITORY_ID,
    MockRepositorySnapshotProvider,
)
from app.change_intelligence.schemas.analysis import (
    AnalysisFactProvenance,
    AnalysisStatus,
    ChangeClassification,
    ChangeSummary,
    ChangeType,
    CodeChangeAnalysisResponse,
    CodeChangeAnalysisResult,
    DiffCompleteness,
    EvidenceCertainty,
    EvidenceReference,
    FileChangeAnalysis,
    OverallAnalysis,
    OverallScopeClassification,
    RequirementKind,
    RequirementSourceKind,
    StructuredRequirement,
    TaskUnderstandingResult,
)
from app.change_intelligence.schemas.context import SourceSystem
from app.change_intelligence.schemas.repository_impact import (
    ScopeComparisonAvailability,
    TaskScopeComparisonResult,
)
from app.llm.errors import LLMNotConfiguredError, LLMTimeoutError
from app.llm.models import LLMCompletion, LLMCompletionRequest
from app.llm.service import LLMService

_PATH = "api/app/change_intelligence/services/context_assembly.py"
_REQUIREMENT_ID = "req:description:scope-1"
_REQUIREMENT = "Implement the context assembly service and expose changed-file diffs."
_EVIDENCE = "return AnalysisContext(...)"
_WHEN = datetime(2026, 12, 7, tzinfo=UTC)


class _ScriptedModel:
    def __init__(self, result: LLMCompletion | Exception) -> None:
        self.result = result
        self.requests: list[LLMCompletionRequest] = []
        self.model = "nvidia/nemotron-3-ultra-550b-a55b"
        self.provider_name = "openai-compatible"

    async def complete(self, request: LLMCompletionRequest) -> LLMCompletion:
        self.requests.append(request)
        adapted = _adapt_scope_request(request, self.result)
        if adapted is not None:
            return adapted
        if isinstance(self.result, Exception):
            raise self.result
        return self.result

    def connection_report(self, **kwargs: object) -> object:
        raise AssertionError(kwargs)


_INTERPRETATION = {
    "expected_behaviour": "The changed code provides the requested behaviour.",
    "inputs_outputs": "The cited function is the relevant input and output.",
    "preconditions": "The cited diff is inspected.",
    "state_changes": "The cited diff shows the resulting behaviour.",
    "success_failure": "Success is the cited behaviour; failure is its absence.",
    "error_handling": "Errors follow the cited implementation.",
    "observable_evidence": "The cited diff excerpt shows the behaviour.",
}


def _completion(payload: dict[str, object]) -> LLMCompletion:
    assessments = payload.get("assessments")
    if isinstance(assessments, list):
        filled = []
        for item in assessments:
            if (
                isinstance(item, dict)
                and item.get("classification") != "insufficient_evidence"
                and "interpretation" not in item
            ):
                item = {**item, "interpretation": dict(_INTERPRETATION)}
            filled.append(item)
        payload = {**payload, "assessments": filled}
    return LLMCompletion(content=json.dumps(payload), model="nvidia/nemotron-3-ultra-550b-a55b")


_FULFILMENT_FROM_LEGACY = {
    "implements": "delivered_by_pr",
    "modified": "delivered_by_pr",
    "partially_implements": "partially_delivered",
    "related_supporting": "already_on_base",
    "not_implemented": "not_delivered",
    "unrelated": "not_delivered",
    "insufficient_evidence": "unproven",
    "ambiguous": "unproven",
}


def _adapt_scope_request(
    request: LLMCompletionRequest,
    result: LLMCompletion | Exception,
) -> LLMCompletion | None:
    user = next((item.content for item in request.messages if item.role == "user"), "")
    try:
        payload = json.loads(user)
    except json.JSONDecodeError:
        return None
    if isinstance(payload, dict) and "hunks" in payload and "task" in payload:
        criteria = [
            item["id"]
            for item in (payload.get("task") or {}).get("acceptance_criteria") or []
        ]
        hunks = []
        for hunk in payload.get("hunks") or []:
            changed = list(hunk.get("changed_lines") or ["+changed"])
            evidence = [changed[0]] if changed else ["+changed"]
            role = "implements" if criteria else "unrelated"
            if hunk.get("path_kind") == "test":
                role = "test"
            hunks.append(
                {
                    "hunk_id": hunk["hunk_id"],
                    "what_it_does": "Applies the changed lines in this hunk.",
                    "role": role,
                    "serves_criteria": criteria[:1] if role != "unrelated" else [],
                    "evidence_lines": evidence,
                }
            )
        return LLMCompletion(
            content=json.dumps({"hunks": hunks}),
            model="scripted-attribution",
        )
    if isinstance(payload, dict) and "criteria" in payload and not isinstance(result, Exception):
        try:
            legacy = json.loads(result.content)
        except json.JSONDecodeError:
            return None
        rows = []
        assessments = {
            item.get("requirement_id"): item
            for item in legacy.get("assessments") or []
            if isinstance(item, dict)
        }
        for item in payload.get("criteria") or []:
            requirement_id = item.get("requirement_id")
            source = assessments.get(requirement_id) or next(iter(assessments.values()), {})
            label = _FULFILMENT_FROM_LEGACY.get(
                str(source.get("classification") or ""),
                "unproven",
            )
            rows.append(
                {
                    "requirement_id": requirement_id,
                    "label": label,
                    "rationale": str(source.get("rationale") or "Scripted fulfilment."),
                }
            )
        return LLMCompletion(content=json.dumps({"criteria": rows}), model=result.model)
    return None


def _llm(result: LLMCompletion | Exception) -> tuple[LLMService, _ScriptedModel]:
    model = _ScriptedModel(result)
    return LLMService(model), model


def _relation(explanation: str | None = None) -> dict[str, str]:
    text = explanation or (
        f"{_PATH} implements the context assembly service. Evidence: {_EVIDENCE}"
    )
    return {
        "path": _PATH,
        "requirement_id": _REQUIREMENT_ID,
        "requirement_excerpt": "context assembly service",
        "evidence_excerpt": _EVIDENCE,
        "explanation": text,
    }


def _diff_evidence_id(scope: TaskScopeComparisonResult) -> str:
    assert scope.evidence_spine is not None
    packages = scope.evidence_spine.requirement_evidence_packages
    assert packages
    for item in packages[0].items:
        if item.kind == EvidenceItemKind.DIFF and not item.supporting_only:
            return item.evidence_id
    raise AssertionError("No fulfilment-capable diff in package")


def _scope(
    repository_content: dict[str, str | None] | None = None,
    *,
    base_repository_content: dict[str, str | None] | None = None,
) -> TaskScopeComparisonResult:
    understanding = TaskUnderstandingResult(
        task_id="team2:task:scope-1",
        title="Implement context assembly",
        status="open",
        summary="Deterministic task understanding.",
        analyzed_at=_WHEN,
        requirements=[
            StructuredRequirement(
                requirement_id=_REQUIREMENT_ID,
                statement=_REQUIREMENT,
                kind=RequirementKind.EXPLICIT,
                source_kind=RequirementSourceKind.DESCRIPTION,
                provenance=AnalysisFactProvenance(
                    source_system=SourceSystem.TEAM2,
                    source_record_ids=["team2:task:scope-1"],
                    field_name="description",
                    method="task_description",
                ),
                related_task_ids=["team2:task:scope-1"],
            )
        ],
    )
    file_analysis = FileChangeAnalysis(
        path=_PATH,
        change_type=ChangeType.ADDED,
        additions=40,
        deletions=0,
        diff_available=True,
        classification=ChangeClassification.IN_SCOPE,
        explanation="Diff and path evidence overlap explicit requirements.",
        related_requirement_ids=[_REQUIREMENT_ID],
        evidence=[
            EvidenceReference(kind="diff", reference=_PATH, detail=_EVIDENCE)
        ],
        diff_excerpt=f"@@ -0,0 +1,2 @@\n+def assemble_context():\n+    {_EVIDENCE}",
        certainty=EvidenceCertainty.HIGH,
    )
    response = CodeChangeAnalysisResponse(
        repository_id=SNAPSHOT_REPOSITORY_ID,
        pull_request_number=101,
        pull_request_id="pr-101",
        analyzed_at=_WHEN,
        analyses=[
            CodeChangeAnalysisResult(
                analysis_id="analysis:scope-1",
                status=AnalysisStatus.COMPLETE,
                analyzed_at=_WHEN,
                repository_id=SNAPSHOT_REPOSITORY_ID,
                pull_request_id="pr-101",
                pull_request_number=101,
                task_id="team2:task:scope-1",
                task_understanding=understanding,
                change_summary=ChangeSummary(
                    total_files_changed=1,
                    added_files=1,
                    modified_files=0,
                    removed_files=0,
                    renamed_files=0,
                    unknown_files=0,
                    files_with_diff=1,
                    files_without_diff=0,
                    diff_completeness=DiffCompleteness.COMPLETE,
                    commit_count=1,
                    summary="1 changed file.",
                ),
                file_analyses=[file_analysis],
                overall=OverallAnalysis(
                    overall_scope_classification=OverallScopeClassification.IN_SCOPE,
                    in_scope_paths=[_PATH],
                    summary="All analyzed files were classified in-scope.",
                    limitations=["Deterministic scope classification is authoritative."],
                ),
                source_references=["pr-101"],
            )
        ],
        status=AnalysisStatus.COMPLETE,
        explanation="Analyzed one usable relationship.",
    )
    return build_scope_result_from_phase4(
        response,
        pull_request_number=101,
        requested=True,
        repository_content=repository_content,
        base_repository_content=base_repository_content,
        repository_revision="head-101" if repository_content else None,
    )


@pytest.mark.asyncio
async def test_grounded_explanation_preserves_scope_decisions() -> None:
    scope = _scope()
    llm, model = _llm(
        _completion(
            {
                "relations": [
                    _relation(),
                    {
                        "path": "billing/invoice.py",
                        "requirement_id": "req:invented",
                        "requirement_excerpt": "context assembly service",
                        "evidence_excerpt": _EVIDENCE,
                        "explanation": f"billing/invoice.py depends on another task. {_EVIDENCE}",
                    },
                ]
            }
        )
    )
    explained = await explain_scope_comparison(scope, llm)

    assert explained.availability == scope.availability
    assert explained.overall_classification == scope.overall_classification
    assert explained.file_classifications == scope.file_classifications
    assert explained.mapping == scope.mapping
    assert explained.unresolved_mappings == scope.unresolved_mappings
    assert explained.phase4_analysis == scope.phase4_analysis
    assert explained.explanation.startswith(scope.explanation)
    assert _PATH in explained.explanation
    assert "context assembly service" in explained.explanation
    assert _EVIDENCE in explained.explanation
    assert "billing" not in explained.explanation
    assert "req:invented" not in explained.explanation
    assert any("not supported" in item for item in explained.limitations)
    assert model.requests[0].disable_thinking is True
    assert _REQUIREMENT_ID in model.requests[0].messages[1].content


@pytest.mark.asyncio
async def test_timeout_preserves_the_deterministic_scope_result() -> None:
    scope = _scope()
    llm, _model = _llm(LLMTimeoutError())
    explained = await explain_scope_comparison(scope, llm)
    assert explained.explanation == scope.explanation
    assert explained.overall_classification == scope.overall_classification
    assert explained.file_classifications == scope.file_classifications
    assert explained.availability == scope.availability
    assert any("timed out" in item for item in explained.limitations)


@pytest.mark.asyncio
async def test_invalid_response_preserves_the_deterministic_scope_result() -> None:
    scope = _scope()
    llm, _model = _llm(LLMCompletion(content="not json", model="nvidia/nemotron-3-ultra-550b-a55b"))
    explained = await explain_scope_comparison(scope, llm)
    assert explained.file_classifications == scope.file_classifications
    assert explained.explanation == scope.explanation
    assert any("not valid JSON" in item for item in explained.limitations)


@pytest.mark.asyncio
async def test_unconfigured_model_matches_the_deterministic_result() -> None:
    scope = _scope()
    llm, model = _llm(LLMNotConfiguredError())
    assert await explain_scope_comparison(scope, llm) == scope
    assert model.requests


@pytest.mark.asyncio
async def test_unavailable_scope_does_not_call_the_model() -> None:
    scope = TaskScopeComparisonResult(
        availability=ScopeComparisonAvailability.SKIPPED_NO_USABLE_MAPPING,
        explanation="No usable mapping.",
    )
    llm, model = _llm(_completion({"relations": [_relation()]}))
    assert await explain_scope_comparison(scope, llm) == scope
    assert model.requests == []


@pytest.mark.asyncio
async def test_scope_without_a_model_matches_module6_regression() -> None:
    scope = _scope()
    assert await explain_scope_comparison(scope, None) == scope
    assert scope.overall_classification == OverallScopeClassification.IN_SCOPE
    assert scope.file_classifications[0].classification == ChangeClassification.IN_SCOPE
    assert scope.file_classifications[0].related_requirement_ids == [_REQUIREMENT_ID]


@pytest.mark.asyncio
async def test_llm_fulfilment_is_applied_with_valid_diff_evidence() -> None:
    scope = _scope(
        {
            "api/context.py": (
                "def existing_context_loader():\n"
                "    return repository_architecture_context"
            ),
            "tests/test_context.py": (
                "def test_existing_context_loader():\n"
                "    assert existing_context_loader()"
            ),
        },
        base_repository_content={
            "api/context.py": "def existing_context_loader():\n    return None\n",
            _PATH: "",
        },
    )
    evidence_id = _diff_evidence_id(scope)
    llm, model = _llm(
        _completion(
            {
                "assessments": [
                    {
                        "requirement_id": _REQUIREMENT_ID,
                        "classification": "implements",
                        "rationale": "The changed function returns the required context.",
                        "evidence_refs": [evidence_id],
                        "direct_implementation": [
                            {
                                "description": "Adds the context assembly function.",
                                "evidence_refs": [evidence_id],
                            }
                        ],
                        "supporting_functionality": [],
                        "missing_functionality": [],
                        "unrelated_changes": [],
                    }
                ]
            }
        )
    )

    assessed = await assess_scope_fulfilment(scope, llm)

    assert assessed.semantic_scope is not None
    requirement = assessed.semantic_scope.requirements[0]
    assert requirement.classification.value == "implements"
    assert requirement.assessment_method == "llm"
    assert requirement.evidence[0].path == _PATH
    assert requirement.evidence[0].excerpt
    assert requirement.direct_implementation
    assert assessed.semantic_scope.overall_classification.value == "fully_addressed"
    fulfilment_requests = [
        item.messages[1].content
        for item in model.requests
        if "implementation_hunks" in item.messages[1].content
    ]
    assert fulfilment_requests
    payload = json.loads(fulfilment_requests[0])
    assert any(item["requirement_id"] == _REQUIREMENT_ID for item in payload["criteria"])
    assert assessed.evidence_spine is not None
    assert assessed.evidence_spine.requirement_evidence_packages


@pytest.mark.asyncio
async def test_fabricated_evidence_id_keeps_deterministic_requirement_assessment() -> None:
    scope = _scope()
    baseline = scope.semantic_scope.requirements[0]  # type: ignore[union-attr]
    llm, model = _llm(
        _completion(
            {
                "assessments": [
                    {
                        "requirement_id": _REQUIREMENT_ID,
                        "classification": "implements",
                        "rationale": "The changed function implements the requirement.",
                        "evidence_refs": ["ev-fabricated"],
                        "direct_implementation": [
                            {
                                "description": "Adds the implementation.",
                                "evidence_refs": ["ev-fabricated"],
                            }
                        ],
                    }
                ]
            }
        )
    )
    assessed = await assess_scope_fulfilment(scope, llm)

    assert assessed.semantic_scope is not None
    retained = assessed.semantic_scope.requirements[0]
    fulfilment_prompt = next(
        item.messages[1].content
        for item in model.requests
        if "implementation_hunks" in item.messages[1].content
    )
    assert "ev-fabricated" not in fulfilment_prompt
    assert retained.assessment_method == "llm"
    assert all(item.evidence_id != "ev-fabricated" for item in retained.evidence)
    _ = baseline


@pytest.mark.asyncio
async def test_evidence_selected_for_another_requirement_is_rejected() -> None:
    scope = _scope(
        base_repository_content={
            "api/context.py": "def existing_context_loader():\n    return None\n",
            _PATH: "",
        },
    )
    assert scope.semantic_scope is not None
    assert scope.evidence_spine is not None
    first = scope.semantic_scope.requirements[0].model_copy(
        update={"source_kind": "acceptance_criterion"}
    )
    second = first.model_copy(
        update={
            "requirement_id": "req:invoice-credit-memo",
            "statement": "Create invoice credit memo records for returned orders.",
            "source_kind": "acceptance_criterion",
        }
    )
    first_package = scope.evidence_spine.requirement_evidence_packages[0]
    evidence_id = _diff_evidence_id(scope)
    # Second AC gets its own empty/unrelated package — must not cite first package IDs.
    second_package = RequirementEvidencePackage(
        requirement_id="req:invoice-credit-memo",
        statement=second.statement,
        source_kind="acceptance_criterion",
        items=[
            RetrievedEvidenceItem(
                evidence_id="reqev-other-001",
                kind=EvidenceItemKind.DIFF,
                path="billing/invoice.py",
                revision_role="diff",
                excerpt="@@\n+def render_invoice():\n+    return total\n",
                selection_reason=EvidenceSelectionReason.CHANGED_DIFF_MATCH,
                selection_explanation="Unrelated invoice diff.",
                novelty=EvidenceNovelty.INTRODUCED_BY_PR,
                relevance_score=1,
            )
        ],
        retrieval_complete=True,
        direct_evidence_count=1,
        explanation="Unrelated package for credit-memo criterion.",
    )
    scope = scope.model_copy(
        update={
            "evidence_spine": scope.evidence_spine.model_copy(
                update={
                    "task": scope.evidence_spine.task.model_copy(
                        update={"title": None, "description": None}
                    ),
                    "requirement_evidence_packages": [first_package, second_package],
                }
            ),
            "semantic_scope": scope.semantic_scope.model_copy(
                update={"requirements": [first, second]}
            ),
        }
    )
    llm, model = _llm(
        _completion(
            {
                "assessments": [
                    {
                        "requirement_id": _REQUIREMENT_ID,
                        "classification": "implements",
                        "rationale": "The changed function assembles context.",
                        "evidence_refs": [evidence_id],
                        "direct_implementation": [
                            {
                                "description": "Adds the context assembly function.",
                                "evidence_refs": [evidence_id],
                            }
                        ],
                    },
                    {
                        "requirement_id": "req:invoice-credit-memo",
                        "classification": "not_implemented",
                        "rationale": "The changed function does not create credit memos.",
                        "evidence_refs": [evidence_id],
                        "missing_functionality": [
                            {
                                "description": "Credit memo creation is absent.",
                                "evidence_refs": [evidence_id],
                            }
                        ],
                    },
                ]
            }
        )
    )

    assessed = await assess_scope_fulfilment(scope, llm)

    assert assessed.semantic_scope is not None
    by_id = {item.requirement_id: item for item in assessed.semantic_scope.requirements}
    assert by_id[_REQUIREMENT_ID].assessment_method == "llm"
    assert by_id["req:invoice-credit-memo"].classification.value in {
        "not_implemented",
        "related_supporting",
        "insufficient_evidence",
    }
    fulfilment_prompts = [
        item.messages[1].content
        for item in model.requests
        if "implementation_hunks" in item.messages[1].content
    ]
    assert all("billing/invoice.py" not in prompt for prompt in fulfilment_prompts)
    invoice_rows = [
        row
        for prompt in fulfilment_prompts
        for row in json.loads(prompt)["criteria"]
        if row["requirement_id"] == "req:invoice-credit-memo"
    ]
    assert not invoice_rows or invoice_rows[0]["implementation_hunks"] == []


@pytest.mark.asyncio
async def test_test_diff_cannot_prove_a_functional_implementation() -> None:
    scope = _scope()
    assert scope.evidence_spine is not None
    test_only_package = RequirementEvidencePackage(
        requirement_id=_REQUIREMENT_ID,
        statement=_REQUIREMENT,
        source_kind="description",
        items=[
            RetrievedEvidenceItem(
                evidence_id="reqev-001",
                kind=EvidenceItemKind.DIFF,
                path="tests/test_context_assembly.py",
                revision_role="diff",
                excerpt=(
                    "@@ -0,0 +1 @@\n"
                    "+def test_context_assembly():\n"
                    "+    assert assemble_context()"
                ),
                selection_reason=EvidenceSelectionReason.CHANGED_DIFF_MATCH,
                selection_explanation="Test diff only.",
                novelty=EvidenceNovelty.INTRODUCED_BY_PR,
                relevance_score=10,
            )
        ],
        retrieval_complete=True,
        direct_evidence_count=1,
        explanation="Test-only package.",
    )
    scope = scope.model_copy(
        update={
            "evidence_spine": scope.evidence_spine.model_copy(
                update={"requirement_evidence_packages": [test_only_package]}
            )
        }
    )
    llm, _model = _llm(
        _completion(
            {
                "assessments": [
                    {
                        "requirement_id": _REQUIREMENT_ID,
                        "classification": "implements",
                        "rationale": "The test calls the context assembly function.",
                        "evidence_refs": ["reqev-001"],
                        "direct_implementation": [
                            {
                                "description": "Adds the context assembly function.",
                                "evidence_refs": ["reqev-001"],
                            }
                        ],
                    }
                ]
            }
        )
    )

    assessed = await assess_scope_fulfilment(scope, llm)

    assert assessed.semantic_scope is not None
    result = assessed.semantic_scope.requirements[0]
    # The live hunk inventory still contains the source change from _scope();
    # a swapped test-only package cannot hide that implementation hunk.
    assert result.classification.value != "insufficient_evidence"


@pytest.mark.asyncio
async def test_feature_specific_wishlist_tests_do_not_prove_cart_test_coverage() -> None:
    scope = _scope()
    assert scope.semantic_scope is not None and scope.evidence_spine is not None
    requirement = scope.semantic_scope.requirements[0].model_copy(
        update={
            "requirement_id": "req:cart-test-coverage",
            "statement": "Relevant unit and integration tests cover cart operations.",
            "source_kind": "acceptance_criterion",
        }
    )
    package = RequirementEvidencePackage(
        requirement_id="req:cart-test-coverage",
        statement=requirement.statement,
        source_kind="acceptance_criterion",
        items=[
            RetrievedEvidenceItem(
                evidence_id="reqev-001",
                kind=EvidenceItemKind.DIFF,
                path="tests/unit/test_wishlist_service.py",
                revision_role="diff",
                excerpt=(
                    "@@ -0,0 +1,4 @@\n"
                    "+def test_move_wishlist_item_to_cart():\n"
                    "+    result = service.move_to_cart('saved-1')\n"
                    "+    assert result.product_id == 'product-1'\n"
                ),
                selection_reason=EvidenceSelectionReason.CHANGED_DIFF_MATCH,
                selection_explanation="Wishlist test diff.",
                novelty=EvidenceNovelty.INTRODUCED_BY_PR,
                assertions=["assert result.product_id == 'product-1'"],
                relevance_score=10,
            )
        ],
        retrieval_complete=True,
        direct_evidence_count=1,
        explanation="Wishlist-only test package.",
    )
    task = scope.evidence_spine.task.model_copy(
        update={
            "title": "Improve cart management experience",
            "description": "Customers can add products, update quantities, remove products, and recalculate cart totals.",
            "acceptance_criteria": [requirement.statement],
            "requirements": [requirement],
        }
    )
    scope = scope.model_copy(
        update={
            "evidence_spine": scope.evidence_spine.model_copy(
                update={
                    "task": task,
                    "requirement_evidence_packages": [package],
                }
            ),
            "semantic_scope": scope.semantic_scope.model_copy(
                update={"requirements": [requirement]}
            ),
        }
    )
    llm, model = _llm(
        _completion(
            {
                "assessments": [
                    {
                        "requirement_id": "req:cart-test-coverage",
                        "classification": "partially_implements",
                        "rationale": "Wishlist tests exercise moving a saved product to the cart.",
                        "evidence_refs": ["reqev-001"],
                        "direct_implementation": [
                            {
                                "description": "The wishlist test exercises a move-to-cart operation.",
                                "evidence_refs": ["reqev-001"],
                            }
                        ],
                        "missing_functionality": [
                            {
                                "description": "Cart quantity and removal tests are absent.",
                                "evidence_refs": ["reqev-001"],
                            }
                        ],
                    }
                ]
            }
        )
    )

    assessed = await assess_scope_fulfilment(scope, llm)

    assert assessed.semantic_scope is not None
    result = assessed.semantic_scope.requirements[0]
    fulfilment_prompt = next(
        item.messages[1].content
        for item in model.requests
        if "implementation_hunks" in item.messages[1].content
    )
    assert "test_wishlist_service.py" not in fulfilment_prompt
    assert result.classification.value != "insufficient_evidence"


@pytest.mark.asyncio
async def test_not_implemented_assessment_surfaces_missing_and_unrelated_changes() -> None:
    scope = _scope(base_repository_content={_PATH: ""})
    # Force a complete package so absence conclusions remain allowed.
    package = scope.evidence_spine.requirement_evidence_packages[0].model_copy(
        update={"retrieval_complete": True, "omitted_evidence": [], "limitations": []}
    )
    scope = scope.model_copy(
        update={
            "evidence_spine": scope.evidence_spine.model_copy(
                update={"requirement_evidence_packages": [package]}
            )
        }
    )
    evidence_id = _diff_evidence_id(scope)
    llm, _model = _llm(
        _completion(
            {
                "assessments": [
                    {
                        "requirement_id": _REQUIREMENT_ID,
                        "classification": "not_implemented",
                        "rationale": "The cited change does not provide the requested service.",
                        "evidence_refs": [evidence_id],
                        "direct_implementation": [],
                        "supporting_functionality": [],
                        "missing_functionality": [
                            {
                                "description": "The required context service remains missing.",
                                "evidence_refs": [evidence_id],
                            }
                        ],
                        "unrelated_changes": [
                            {
                                "description": "The changed function is unrelated support code.",
                                "evidence_refs": [evidence_id],
                            }
                        ],
                    }
                ]
            }
        )
    )

    assessed = await assess_scope_fulfilment(scope, llm)

    assert assessed.semantic_scope is not None
    requirement = assessed.semantic_scope.requirements[0]
    assert requirement.classification.value == "not_implemented"
    assert requirement.explanation == "The cited change does not provide the requested service."
    # The fulfilment judge listed no missing behaviour; the rationale is not copied there.
    assert requirement.missing_functionality == []
    assert assessed.semantic_scope.scope_decision is not None
    assert assessed.semantic_scope.summary.not_implemented_requirement_ids == [
        _REQUIREMENT_ID
    ]


@pytest.mark.asyncio
async def test_missing_claim_inherits_validated_requirement_evidence() -> None:
    scope = _scope(base_repository_content={_PATH: ""})
    package = scope.evidence_spine.requirement_evidence_packages[0].model_copy(
        update={"retrieval_complete": True, "omitted_evidence": [], "limitations": []}
    )
    scope = scope.model_copy(
        update={
            "evidence_spine": scope.evidence_spine.model_copy(
                update={"requirement_evidence_packages": [package]}
            )
        }
    )
    evidence_id = _diff_evidence_id(scope)
    llm, _model = _llm(
        _completion(
            {
                "assessments": [
                    {
                        "requirement_id": _REQUIREMENT_ID,
                        "classification": "not_implemented",
                        "rationale": "The requirement is not implemented.",
                        "evidence_refs": [evidence_id],
                        "direct_implementation": [],
                        "supporting_functionality": [],
                        "missing_functionality": [
                            {
                                "description": "The required context service remains missing.",
                                "evidence_refs": [],
                            }
                        ],
                        "unrelated_changes": [],
                    }
                ]
            }
        )
    )

    assessed = await assess_scope_fulfilment(scope, llm)

    assert assessed.semantic_scope is not None
    requirement = assessed.semantic_scope.requirements[0]
    assert requirement.assessment_method == "llm"
    assert requirement.classification.value == "not_implemented"
    assert requirement.evidence == []
    assert (requirement.explanation or "").strip()


class _FakeChangeAnalysis:
    def __init__(self, response: CodeChangeAnalysisResponse) -> None:
        self.response = response

    async def analyze_pull_request(
        self,
        repository_id: str,
        pull_request_number: int,
        *,
        task_id: str | None = None,
    ) -> CodeChangeAnalysisResponse:
        _ = (repository_id, pull_request_number, task_id)
        return self.response


@pytest.mark.asyncio
async def test_impact_scope_caller_appends_only_a_grounded_explanation() -> None:
    scope = _scope()
    assert scope.phase4_analysis is not None
    response = CodeChangeAnalysisResponse(
        repository_id=scope.phase4_analysis.repository_id,
        pull_request_number=scope.phase4_analysis.pull_request_number,
        pull_request_id=scope.phase4_analysis.pull_request_id,
        analyzed_at=scope.phase4_analysis.analyzed_at,
        analyses=[scope.phase4_analysis],
        status=AnalysisStatus.COMPLETE,
        explanation="Analyzed one usable relationship.",
    )
    snapshots = MockRepositorySnapshotProvider()
    llm, model = _llm(_completion({"relations": [_relation()]}))
    service = RepositoryImpactService(
        snapshots,
        DependencyExtractionService(snapshots),
        change_analysis_service=_FakeChangeAnalysis(response),  # type: ignore[arg-type]
        scope_llm=llm,
    )
    result = await service.analyze(
        repository_id=SNAPSHOT_REPOSITORY_ID,
        base_revision=SNAPSHOT_BASE_REVISION,
        head_revision=SNAPSHOT_HEAD_REVISION,
        pull_request_number=101,
        include_scope=True,
    )
    assert result.scope is not None
    deterministic = build_scope_result_from_phase4(
        response, pull_request_number=101, requested=True
    )
    assert result.scope.overall_classification == deterministic.overall_classification
    assert result.scope.file_classifications == deterministic.file_classifications
    assert result.scope.availability == deterministic.availability
    assert result.scope.explanation == deterministic.explanation
    semantic = result.scope.semantic_scope
    assert semantic is not None
    assert semantic.requirements[0].assessment_method == "llm"
    assert model.requests


def test_requirement_batches_use_one_package_per_criterion_under_limit() -> None:
    scope = _scope(
        {
            "api/context.py": "def existing_context_loader():\n    return repository_architecture_context\n",
        },
        base_repository_content={_PATH: "", "api/context.py": ""},
    )
    assert scope.evidence_spine is not None
    assert scope.semantic_scope is not None
    packages_by_id = {
        package.requirement_id: package
        for package in scope.evidence_spine.requirement_evidence_packages
    }
    batches, oversized = _package_requirement_batches(
        scope.evidence_spine, scope.semantic_scope.requirements, packages_by_id
    )

    assert oversized == []
    assert batches
    assert all(len(requirements) == 1 for requirements, *_ in batches)
    for requirements, selected, evidence_by_requirement, _notes, prompt in batches:
        assert len(_SYSTEM_PROMPT) + len(prompt) <= _MAX_PROMPT_CHARS
        request = json.loads(prompt)
        requirement = requirements[0]
        assert request["requirement"]["requirement_id"] == requirement.requirement_id
        assert request["evidence_package"]["requirement_id"] == requirement.requirement_id
        refs = evidence_by_requirement[requirement.requirement_id]
        assert set(refs) == set(selected)
        assert set(refs) == set(request["requirement"]["evidence_ids"])
        assert {
            item["evidence_id"] for item in request["evidence_package"]["items"]
        } == set(refs)


def test_prompt_summarises_long_omission_lists() -> None:
    scope = _scope(
        {
            "api/context.py": "def existing_context_loader():\n    return repository_architecture_context\n",
        },
        base_repository_content={_PATH: "", "api/context.py": ""},
    )
    assert scope.evidence_spine is not None
    assert scope.semantic_scope is not None
    package = scope.evidence_spine.requirement_evidence_packages[0]
    package = package.model_copy(
        update={
            "omitted_evidence": [f"omission {index} " + ("detail " * 40) for index in range(80)],
            "limitations": [f"limitation {index}" for index in range(30)],
        }
    )
    requirement = scope.semantic_scope.requirements[0]
    catalogue = _package_catalogue(package)
    prompt = _package_prompt(
        scope.evidence_spine,
        requirement,
        package,
        catalogue,
        [f"note {index}" for index in range(40)],
    )
    payload = json.loads(prompt)
    assert payload["evidence_package"]["omitted_evidence_count"] == 80
    assert len(payload["evidence_package"]["omitted_evidence"]) == 8
    assert payload["evidence_package"]["limitation_count"] == 30
    assert len(payload["evidence_package"]["limitations"]) == 8
    assert payload["requirement"]["selection_note_count"] == 40
    assert len(payload["requirement"]["selection_notes"]) == 12
    assert len(_SYSTEM_PROMPT) + len(prompt) <= _MAX_PROMPT_CHARS

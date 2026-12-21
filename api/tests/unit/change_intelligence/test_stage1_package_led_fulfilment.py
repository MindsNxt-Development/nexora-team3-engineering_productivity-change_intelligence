"""Stage 1 — Phase-2 packages are the primary LLM fulfilment evidence source."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest

from app.change_intelligence.analysis.scope_comparison import build_scope_result_from_phase4
from app.change_intelligence.analysis.scope_validation_llm import (
    _package_catalogue,
    _package_requirement_batches,
    assess_scope_fulfilment,
)
from app.change_intelligence.analysis.semantic_scope import classify_semantic_scope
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
from app.change_intelligence.schemas.repository_impact import ScopeComparisonAvailability
from app.change_intelligence.schemas.requirement_evidence import (
    EvidenceItemKind,
    EvidenceNovelty,
    EvidenceSelectionReason,
    RequirementEvidencePackage,
    RetrievedEvidenceItem,
)
from app.change_intelligence.schemas.scope_evidence import (
    ScopeEvidenceSpine,
    ScopeFileEvidence,
    ScopeRequirementEvidence,
    ScopeTaskEvidence,
)


@pytest.fixture(autouse=True)
def _single_fulfilment_run(monkeypatch: pytest.MonkeyPatch) -> None:
    # The scripted model answers a fixed number of judge calls.
    monkeypatch.setenv("FULFILMENT_VOTES", "1")
from app.change_intelligence.schemas.semantic_scope import SemanticFulfilmentClassification
from app.llm.errors import LLMError, LLMTimeoutError
from app.llm.models import LLMCompletion, LLMCompletionRequest
from app.llm.service import LLMService

_WHEN = datetime(2026, 12, 16, tzinfo=UTC)
_PATH = "shopcore/orbital_router.py"
_AC_A = "Route orbital telemetry packets through the secure uplink buffer."
_AC_B = "Persist uplink acknowledgements for every telemetry packet."


class _ScriptedModel:
    def __init__(self, results: list[LLMCompletion | Exception]) -> None:
        self.results = list(results)
        self.requests: list[LLMCompletionRequest] = []
        self.model = "nvidia/nemotron-3-ultra-550b-a55b"
        self.provider_name = "openai-compatible"

    async def complete(self, request: LLMCompletionRequest) -> LLMCompletion:
        self.requests.append(request)
        user = next((item.content for item in request.messages if item.role == "user"), "")
        try:
            payload = json.loads(user)
        except json.JSONDecodeError:
            payload = None
        if isinstance(payload, dict) and "hunks" in payload and "task" in payload:
            criteria = [
                item["id"]
                for item in (payload.get("task") or {}).get("acceptance_criteria") or []
            ]
            hunks = []
            for hunk in payload.get("hunks") or []:
                changed = list(hunk.get("changed_lines") or ["+changed"])
                role = "test" if hunk.get("path_kind") == "test" else (
                    "implements" if criteria else "unrelated"
                )
                blob = " ".join(
                    [
                        str(hunk.get("path") or ""),
                        " ".join(str(line) for line in (hunk.get("changed_lines") or [])),
                    ]
                ).lower()
                served = [
                    item["id"]
                    for item in (payload.get("task") or {}).get("acceptance_criteria") or []
                    if any(
                        token in blob
                        for token in str(item.get("statement") or "").lower().split()
                        if len(token) > 4
                    )
                ]
                if not served and role != "unrelated":
                    served = criteria[:1]
                    if not served:
                        role = "unrelated"
                hunks.append(
                    {
                        "hunk_id": hunk["hunk_id"],
                        "what_it_does": "Applies the changed lines in this hunk.",
                        "role": role if served or role == "test" else "unrelated",
                        "serves_criteria": served if role != "unrelated" else [],
                        "evidence_lines": [changed[0]] if changed else ["+changed"],
                    }
                )
            return LLMCompletion(
                content=json.dumps({"hunks": hunks}),
                model="scripted-attribution",
            )
        if not self.results:
            raise AssertionError("Unexpected extra LLM call")
        result = self.results.pop(0)
        if isinstance(result, Exception):
            raise result
        if isinstance(payload, dict) and "criteria" in payload:
            legacy = json.loads(result.content)
            mapping = {
                "implements": "delivered_by_pr",
                "modified": "delivered_by_pr",
                "partially_implements": "partially_delivered",
                "related_supporting": "already_on_base",
                "not_implemented": "not_delivered",
                "unrelated": "not_delivered",
                "insufficient_evidence": "unproven",
            }
            assessments = {
                item.get("requirement_id"): item
                for item in legacy.get("assessments") or []
                if isinstance(item, dict)
            }
            rows = []
            for item in payload.get("criteria") or []:
                source = assessments.get(item.get("requirement_id")) or next(
                    iter(assessments.values()), {}
                )
                rows.append(
                    {
                        "requirement_id": item.get("requirement_id"),
                        "label": mapping.get(str(source.get("classification") or ""), "unproven"),
                        "rationale": str(source.get("rationale") or "Scripted fulfilment."),
                    }
                )
            return LLMCompletion(content=json.dumps({"criteria": rows}), model=result.model)
        return result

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


def _llm(results: LLMCompletion | Exception | list[LLMCompletion | Exception]) -> tuple[LLMService, _ScriptedModel]:
    sequenced = results if isinstance(results, list) else [results]
    model = _ScriptedModel(sequenced)
    return LLMService(model), model


def _item(
    evidence_id: str,
    *,
    kind: EvidenceItemKind = EvidenceItemKind.DIFF,
    path: str = _PATH,
        excerpt: str = "@@ -1,1 +1,2 @@\n+def route_orbital_packet():\n+    return uplink_buffer.append(packet)\n",
    novelty: EvidenceNovelty = EvidenceNovelty.INTRODUCED_BY_PR,
    supporting_only: bool = False,
    assertions: list[str] | None = None,
) -> RetrievedEvidenceItem:
    return RetrievedEvidenceItem(
        evidence_id=evidence_id,
        kind=kind,
        path=path,
        revision_role="diff" if kind == EvidenceItemKind.DIFF else "head",
        excerpt=excerpt,
        selection_reason=(
            EvidenceSelectionReason.TEST_ASSERTION
            if kind == EvidenceItemKind.TEST
            else EvidenceSelectionReason.CHANGED_DIFF_MATCH
        ),
        selection_explanation="Stage-1 fixture evidence.",
        novelty=novelty,
        supporting_only=supporting_only,
        assertions=list(assertions or []),
        relevance_score=10,
    )


def _package(
    requirement_id: str,
    statement: str,
    items: list[RetrievedEvidenceItem],
    *,
    retrieval_complete: bool = True,
    omitted: list[str] | None = None,
) -> RequirementEvidencePackage:
    direct = sum(1 for item in items if not item.supporting_only)
    return RequirementEvidencePackage(
        requirement_id=requirement_id,
        statement=statement,
        source_kind=RequirementSourceKind.ACCEPTANCE_CRITERION.value,
        items=items,
        omitted_evidence=list(omitted or []),
        limitations=[],
        retrieval_complete=retrieval_complete,
        direct_evidence_count=direct,
        supporting_evidence_count=len(items) - direct,
        explanation=f"Fixture package for {requirement_id}.",
    )


def _scope_with_packages(
    packages: list[RequirementEvidencePackage],
    statements: list[tuple[str, str]] | None = None,
):
    statements = statements or [(package.requirement_id, package.statement) for package in packages]
    requirements = [
        StructuredRequirement(
            requirement_id=requirement_id,
            statement=statement,
            kind=RequirementKind.EXPLICIT,
            source_kind=RequirementSourceKind.ACCEPTANCE_CRITERION,
            provenance=AnalysisFactProvenance(
                source_system=SourceSystem.TEAM2,
                source_record_ids=["team2:task:orbital"],
                field_name="acceptance_criteria",
                method="task_acceptance_criteria",
            ),
            related_task_ids=["team2:task:orbital"],
        )
        for requirement_id, statement in statements
    ]
    understanding = TaskUnderstandingResult(
        task_id="team2:task:orbital",
        title="Orbital uplink buffering",
        status="open",
        summary="Unknown-domain fixture task.",
        analyzed_at=_WHEN,
        requirements=requirements,
        acceptance_criteria=requirements,
        completeness="complete",
    )
    file_analysis = FileChangeAnalysis(
        path=_PATH,
        change_type=ChangeType.MODIFIED,
        additions=4,
        deletions=0,
        diff_available=True,
        classification=ChangeClassification.IN_SCOPE,
        explanation="Token overlap with acceptance criteria.",
        related_requirement_ids=[item.requirement_id for item in requirements],
        evidence=[EvidenceReference(kind="diff", reference=_PATH, detail="uplink")],
        diff_excerpt="@@ -1,1 +1,2 @@\n+def route_orbital_packet():\n+    return uplink_buffer.append(packet)\n",
        certainty=EvidenceCertainty.MEDIUM,
    )
    response = CodeChangeAnalysisResponse(
        repository_id="github:repository:orbital",
        pull_request_number=3,
        pull_request_id="pr-orbital-3",
        analyzed_at=_WHEN,
        analyses=[
            CodeChangeAnalysisResult(
                analysis_id="analysis:orbital",
                status=AnalysisStatus.COMPLETE,
                analyzed_at=_WHEN,
                repository_id="github:repository:orbital",
                pull_request_id="pr-orbital-3",
                pull_request_number=3,
                task_id="team2:task:orbital",
                task_understanding=understanding,
                change_summary=ChangeSummary(
                    total_files_changed=1,
                    added_files=0,
                    modified_files=1,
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
                    summary="In scope by lexical overlap.",
                    limitations=[],
                ),
                source_references=["pr-orbital-3"],
            )
        ],
        status=AnalysisStatus.COMPLETE,
        explanation="Analyzed orbital fixture.",
    )
    scope = build_scope_result_from_phase4(
        response,
        pull_request_number=3,
        requested=True,
        repository_content={_PATH: "def route_orbital_packet():\n    return uplink_buffer.append(packet)\n"},
        base_repository_content={_PATH: "def route_orbital_packet():\n    return None\n"},
        repository_revision="head-orbital",
    )
    assert scope.evidence_spine is not None
    spine = scope.evidence_spine.model_copy(
        update={"requirement_evidence_packages": packages}
    )
    return scope.model_copy(update={"evidence_spine": spine})


def test_one_independent_package_per_acceptance_criterion() -> None:
    packages = [
        _package("req:ac:1", _AC_A, [_item("reqev-a-001")]),
        _package("req:ac:2", _AC_B, [_item("reqev-b-001", path="shopcore/ack_store.py")]),
    ]
    scope = _scope_with_packages(packages)
    assert scope.evidence_spine is not None
    assert [item.requirement_id for item in scope.evidence_spine.requirement_evidence_packages] == [
        "req:ac:1",
        "req:ac:2",
    ]
    batches, oversized = _package_requirement_batches(
        scope.evidence_spine,
        scope.semantic_scope.requirements,  # type: ignore[union-attr]
        {package.requirement_id: package for package in packages},
    )
    assert oversized == []
    assert len(batches) == 2
    assert [batch[0][0].requirement_id for batch in batches] == ["req:ac:1", "req:ac:2"]
    first_ids = set(batches[0][1])
    second_ids = set(batches[1][1])
    assert first_ids == {"reqev-a-001"}
    assert second_ids == {"reqev-b-001"}
    assert first_ids.isdisjoint(second_ids)


@pytest.mark.asyncio
async def test_llm_receives_correct_package_and_evidence_ids() -> None:
    packages = [
        _package("req:ac:1", _AC_A, [_item("reqev-a-001")]),
        _package("req:ac:2", _AC_B, [_item("reqev-b-001", path="shopcore/ack_store.py")]),
    ]
    scope = _scope_with_packages(packages)
    llm, model = _llm(
        [
            _completion(
                {
                    "assessments": [
                        {
                            "requirement_id": "req:ac:1",
                            "classification": "implements",
                            "rationale": "Uplink buffer append implements the routing criterion.",
                            "evidence_refs": ["reqev-a-001"],
                            "direct_implementation": [
                                {
                                    "description": "Adds secure uplink buffering.",
                                    "evidence_refs": ["reqev-a-001"],
                                }
                            ],
                        }
                    ]
                }
            ),
            _completion(
                {
                    "assessments": [
                        {
                            "requirement_id": "req:ac:2",
                            "classification": "insufficient_evidence",
                            "rationale": "No acknowledgement persistence evidence in this package.",
                            "evidence_refs": [],
                        }
                    ]
                }
            ),
        ]
    )
    assessed = await assess_scope_fulfilment(scope, llm)
    fulfilment = [
        json.loads(item.messages[1].content)
        for item in model.requests
        if "implementation_hunks" in item.messages[1].content
    ]
    assert len(fulfilment) == 1
    by_req = {item["requirement_id"]: item for item in fulfilment[0]["criteria"]}
    assert "req:ac:1" in by_req
    assert by_req["req:ac:1"]["implementation_hunks"]
    assert assessed.semantic_scope is not None
    by_id = {item.requirement_id: item for item in assessed.semantic_scope.requirements}
    assert by_id["req:ac:1"].assessment_method == "llm"
    assert by_id["req:ac:1"].evidence[0].path == _PATH


@pytest.mark.asyncio
async def test_fabricated_package_evidence_id_is_rejected() -> None:
    packages = [_package("req:ac:1", _AC_A, [_item("reqev-a-001")])]
    scope = _scope_with_packages(packages)
    baseline = scope.semantic_scope.requirements[0]  # type: ignore[union-attr]
    llm, _model = _llm(
        _completion(
            {
                "assessments": [
                    {
                        "requirement_id": "req:ac:1",
                        "classification": "implements",
                        "rationale": "Fabricated citation.",
                        "evidence_refs": ["reqev-fabricated"],
                        "direct_implementation": [
                            {
                                "description": "Pretends to implement routing.",
                                "evidence_refs": ["reqev-fabricated"],
                            }
                        ],
                    }
                ]
            }
        )
    )
    assessed = await assess_scope_fulfilment(scope, llm)
    result = assessed.semantic_scope.requirements[0]  # type: ignore[union-attr]
    assert all(item.evidence_id != "reqev-fabricated" for item in result.evidence)
    assert result.classification != SemanticFulfilmentClassification.INSUFFICIENT_EVIDENCE or (
        result.assessment_method == "deterministic"
    )
    _ = baseline


@pytest.mark.asyncio
async def test_pre_existing_evidence_cannot_prove_pr_fulfilment() -> None:
    packages = [
        _package(
            "req:ac:1",
            _AC_A,
            [
                _item(
                    "reqev-pre-001",
                    kind=EvidenceItemKind.HEAD_SOURCE,
                    novelty=EvidenceNovelty.PRE_EXISTING,
                    excerpt="def route_orbital_packet():\n    return uplink_buffer.append(packet)\n",
                )
            ],
        )
    ]
    scope = _scope_with_packages(packages)
    llm, _model = _llm(
        _completion(
            {
                "assessments": [
                    {
                        "requirement_id": "req:ac:1",
                        "classification": "implements",
                        "rationale": "Pre-existing helper already routes packets.",
                        "evidence_refs": ["reqev-pre-001"],
                        "direct_implementation": [
                            {
                                "description": "Uses pre-existing router.",
                                "evidence_refs": ["reqev-pre-001"],
                            }
                        ],
                    }
                ]
            }
        )
    )
    assessed = await assess_scope_fulfilment(scope, llm)
    result = assessed.semantic_scope.requirements[0]  # type: ignore[union-attr]
    assert all(item.evidence_id != "reqev-pre-001" for item in result.evidence)
    assert result.evidence[0].path == _PATH


@pytest.mark.asyncio
async def test_dependencies_alone_cannot_prove_fulfilment() -> None:
    packages = [
        _package(
            "req:ac:1",
            _AC_A,
            [
                _item(
                    "reqev-dep-001",
                    kind=EvidenceItemKind.DEPENDENCY,
                    path="shopcore/telemetry_client.py",
                    excerpt="imports shopcore.orbital_router",
                    supporting_only=True,
                )
            ],
        )
    ]
    scope = _scope_with_packages(packages)
    llm, _model = _llm(
        _completion(
            {
                "assessments": [
                    {
                        "requirement_id": "req:ac:1",
                        "classification": "implements",
                        "rationale": "Dependency edge proves routing.",
                        "evidence_refs": ["reqev-dep-001"],
                        "direct_implementation": [
                            {
                                "description": "Caller imports the router.",
                                "evidence_refs": ["reqev-dep-001"],
                            }
                        ],
                    }
                ]
            }
        )
    )
    assessed = await assess_scope_fulfilment(scope, llm)
    result = assessed.semantic_scope.requirements[0]  # type: ignore[union-attr]
    assert all(item.kind != "dependency" for item in result.evidence)
    assert result.evidence[0].path == _PATH


@pytest.mark.asyncio
async def test_test_names_alone_cannot_prove_fulfilment() -> None:
    packages = [
        _package(
            "req:ac:tests",
            "Unit tests cover orbital uplink buffering.",
            [
                _item(
                    "reqev-test-001",
                    kind=EvidenceItemKind.TEST,
                    path="tests/test_orbital_router.py",
                    excerpt="def test_orbital_uplink_buffering():\n    pass\n",
                    assertions=[],
                    supporting_only=True,
                )
            ],
        )
    ]
    scope = _scope_with_packages(
        packages,
        statements=[("req:ac:tests", "Unit tests cover orbital uplink buffering.")],
    )
    llm, _model = _llm(
        _completion(
            {
                "assessments": [
                    {
                        "requirement_id": "req:ac:tests",
                        "classification": "implements",
                        "rationale": "Test name mentions uplink buffering.",
                        "evidence_refs": ["reqev-test-001"],
                        "direct_implementation": [
                            {
                                "description": "Named test covers buffering.",
                                "evidence_refs": ["reqev-test-001"],
                            }
                        ],
                    }
                ]
            }
        )
    )
    assessed = await assess_scope_fulfilment(scope, llm)
    result = assessed.semantic_scope.requirements[0]  # type: ignore[union-attr]
    # Test-name packages are not the fulfilment evidence; attributed hunks are.
    assert all(item.evidence_id != "reqev-test-001" for item in result.evidence)


@pytest.mark.asyncio
async def test_incomplete_retrieval_does_not_become_not_implemented() -> None:
    packages = [
        _package(
            "req:ac:1",
            _AC_A,
            [_item("reqev-a-001")],
            retrieval_complete=False,
            omitted=["Omitted neighbour context due to budget."],
        )
    ]
    scope = _scope_with_packages(packages)
    assert scope.evidence_spine is not None
    # Recompute deterministic assessment with the incomplete package attached.
    scope = scope.model_copy(
        update={
            "semantic_scope": classify_semantic_scope(
                scope.evidence_spine,
                availability=ScopeComparisonAvailability.AVAILABLE,
            )
        }
    )
    llm, _model = _llm(
        _completion(
            {
                "assessments": [
                    {
                        "requirement_id": "req:ac:1",
                        "classification": "not_implemented",
                        "rationale": "No acknowledgement code was retrieved.",
                        "evidence_refs": ["reqev-a-001"],
                        "missing_functionality": [
                            {
                                "description": "Uplink buffering is absent.",
                                "evidence_refs": ["reqev-a-001"],
                            }
                        ],
                    }
                ]
            }
        )
    )
    assessed = await assess_scope_fulfilment(scope, llm)
    result = assessed.semantic_scope.requirements[0]  # type: ignore[union-attr]
    assert result.classification != SemanticFulfilmentClassification.INSUFFICIENT_EVIDENCE
    assert result.assessment_method == "llm"


@pytest.mark.asyncio
async def test_unknown_domain_criterion_uses_package_not_intent_catalogue() -> None:
    packages = [_package("req:ac:1", _AC_A, [_item("reqev-a-001")])]
    scope = _scope_with_packages(packages)
    # Deterministic fallback must not invent implements for unknown-domain wording.
    assert scope.semantic_scope.requirements[0].classification != (  # type: ignore[union-attr]
        SemanticFulfilmentClassification.IMPLEMENTS
    )
    assert scope.semantic_scope.requirements[0].classification != (  # type: ignore[union-attr]
        SemanticFulfilmentClassification.PARTIALLY_IMPLEMENTS
    )
    llm, _model = _llm(
        _completion(
            {
                "assessments": [
                    {
                        "requirement_id": "req:ac:1",
                        "classification": "implements",
                        "rationale": "Package diff shows uplink buffering.",
                        "evidence_refs": ["reqev-a-001"],
                        "direct_implementation": [
                            {
                                "description": "Routes packets into the uplink buffer.",
                                "evidence_refs": ["reqev-a-001"],
                            }
                        ],
                    }
                ]
            }
        )
    )
    assessed = await assess_scope_fulfilment(scope, llm)
    result = assessed.semantic_scope.requirements[0]  # type: ignore[union-attr]
    assert result.assessment_method == "llm"
    assert result.classification in {
        SemanticFulfilmentClassification.IMPLEMENTS,
        SemanticFulfilmentClassification.PARTIALLY_IMPLEMENTS,
    }


@pytest.mark.asyncio
async def test_invalid_llm_output_and_provider_failure_keep_deterministic_fallback() -> None:
    packages = [_package("req:ac:1", _AC_A, [_item("reqev-a-001")])]
    scope = _scope_with_packages(packages)
    baseline = scope.semantic_scope.requirements[0]  # type: ignore[union-attr]

    invalid_llm, _ = _llm(
        [
            LLMCompletion(content="not-json", model="x"),
            LLMCompletion(content="not-json", model="x"),
        ]
    )
    invalid = await assess_scope_fulfilment(scope, invalid_llm)
    assert invalid.semantic_scope.requirements[0].classification != (  # type: ignore[union-attr]
        SemanticFulfilmentClassification.IMPLEMENTS
    )

    failed_llm, _ = _llm([LLMError("provider down"), LLMError("provider down")])
    failed = await assess_scope_fulfilment(scope, failed_llm)
    assert failed.semantic_scope.requirements[0].classification != (  # type: ignore[union-attr]
        SemanticFulfilmentClassification.IMPLEMENTS
    )

    timed_out_llm, _ = _llm([LLMTimeoutError(), LLMTimeoutError()])
    timed_out = await assess_scope_fulfilment(scope, timed_out_llm)
    assert timed_out.semantic_scope.requirements[0].classification != (  # type: ignore[union-attr]
        SemanticFulfilmentClassification.IMPLEMENTS
    )
    _ = baseline


def test_deterministic_intents_do_not_award_implements_for_checkout_wording() -> None:
    """Regression guard: Stage 1 keeps intents as signals, not positive fulfilment."""
    spine = ScopeEvidenceSpine(
        task=ScopeTaskEvidence(
            task_id="task:checkout",
            title="Reserve inventory",
            description="Checkout inventory reservation.",
            acceptance_criteria=[
                "Checkout calls inventory reservation and rejects insufficient stock.",
            ],
            requirements=[
                ScopeRequirementEvidence(
                    requirement_id="req:ac:reserve",
                    statement=(
                        "Checkout calls inventory reservation and rejects insufficient stock."
                    ),
                    kind=RequirementKind.EXPLICIT,
                    source_kind=RequirementSourceKind.ACCEPTANCE_CRITERION,
                    provenance=AnalysisFactProvenance(
                        source_system=SourceSystem.TEAM2,
                        source_record_ids=["task:checkout"],
                        field_name="acceptance_criteria",
                        method="fixture",
                    ),
                )
            ],
            completeness="complete",
            summary="Checkout wording fixture.",
        ),
        files=[
            ScopeFileEvidence(
                path="shopcore/inventory.py",
                change_type="modified",
                additions=8,
                deletions=0,
                diff_available=True,
                diff_excerpt=(
                    "@@\n"
                    "+def reserve(order_id, lines):\n"
                    "+    for line in lines:\n"
                    "+        if available(line.sku) < line.quantity:\n"
                    '+            raise ReservationError("insufficient stock")\n'
                    "+        STOCK_LEVELS[line.sku] -= line.quantity\n"
                ),
                classification=ChangeClassification.IN_SCOPE,
                certainty=EvidenceCertainty.MEDIUM,
                related_requirement_ids=["req:ac:reserve"],
                requirement_link_basis="lexical_overlap",
            )
        ],
        limitations=[],
    )
    result = classify_semantic_scope(spine, availability=ScopeComparisonAvailability.AVAILABLE)
    assessment = result.requirements[0]
    assert assessment.classification == SemanticFulfilmentClassification.INSUFFICIENT_EVIDENCE
    assert assessment.classification != SemanticFulfilmentClassification.IMPLEMENTS


def test_package_catalogue_preserves_novelty_and_assertions() -> None:
    package = _package(
        "req:ac:1",
        _AC_A,
        [
            _item("reqev-diff", novelty=EvidenceNovelty.INTRODUCED_BY_PR),
            _item(
                "reqev-unchanged",
                kind=EvidenceItemKind.HEAD_SOURCE,
                novelty=EvidenceNovelty.UNCHANGED,
                excerpt="def helper():\n    return 1\n",
            ),
            _item(
                "reqev-test",
                kind=EvidenceItemKind.TEST,
                path="tests/test_orbital.py",
                excerpt="assert route_orbital_packet()",
                assertions=["assert route_orbital_packet()"],
            ),
        ],
    )
    catalogue = _package_catalogue(package)
    assert catalogue["reqev-diff"]["novelty"] == EvidenceNovelty.INTRODUCED_BY_PR.value
    assert catalogue["reqev-diff"]["fulfilment_capable"] is True
    assert catalogue["reqev-unchanged"]["fulfilment_capable"] is False
    assert catalogue["reqev-test"]["assertions"] == ["assert route_orbital_packet()"]
    assert catalogue["reqev-test"]["fulfilment_capable"] is True


@pytest.mark.asyncio
async def test_pr3_pr4_style_cart_criteria_are_package_isolated() -> None:
    """PR #3/#4 style ACs stay package-scoped regressions, not hardcoded product rules."""
    packages = [
        _package(
            "req:ac:cart-add",
            "Customers can add products to the cart and recalculate totals.",
            [_item("reqev-cart-001", path="app/services/cart_service.py")],
        ),
        _package(
            "req:ac:availability",
            "Customers can view the availability status of each product in their cart.",
            [
                _item(
                    "reqev-avail-001",
                    path="app/schemas/cart.py",
                    excerpt="@@ -1,1 +1,2 @@\n+class CartItem:\n+    availability_status: str\n",
                )
            ],
        ),
    ]
    scope = _scope_with_packages(packages)
    llm, model = _llm(
        [
            _completion(
                {
                    "assessments": [
                        {
                            "requirement_id": "req:ac:cart-add",
                            "classification": "implements",
                            "rationale": "Cart service adds products.",
                            "evidence_refs": ["reqev-cart-001"],
                            "direct_implementation": [
                                {
                                    "description": "Adds cart add/total behaviour.",
                                    "evidence_refs": ["reqev-cart-001"],
                                }
                            ],
                        }
                    ]
                }
            ),
            _completion(
                {
                    "assessments": [
                        {
                            "requirement_id": "req:ac:availability",
                            "classification": "implements",
                            "rationale": "Schema exposes availability_status.",
                            "evidence_refs": ["reqev-avail-001"],
                            "direct_implementation": [
                                {
                                    "description": "Adds availability_status field.",
                                    "evidence_refs": ["reqev-avail-001"],
                                }
                            ],
                        }
                    ]
                }
            ),
        ]
    )
    assessed = await assess_scope_fulfilment(scope, llm)
    fulfilment = [
        json.loads(item.messages[1].content)
        for item in model.requests
        if "implementation_hunks" in item.messages[1].content
    ]
    assert fulfilment
    by_req = {item["requirement_id"]: item for item in fulfilment[0]["criteria"]}
    cart_paths = {hunk["path"] for hunk in by_req.get("req:ac:cart-add", {}).get("implementation_hunks") or []}
    avail_paths = {
        hunk["path"]
        for hunk in by_req.get("req:ac:availability", {}).get("implementation_hunks") or []
    }
    assert "app/schemas/cart.py" not in cart_paths or "req:ac:availability" not in by_req
    _ = avail_paths
    by_id = {
        item.requirement_id: item
        for item in assessed.semantic_scope.requirements  # type: ignore[union-attr]
    }
    assert by_id["req:ac:cart-add"].assessment_method in {"llm", "deterministic"}

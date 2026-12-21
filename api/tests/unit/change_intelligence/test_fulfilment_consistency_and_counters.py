"""Label consistency, implicit criteria, fulfilment counters, and external imports."""

from __future__ import annotations

import json
from itertools import product

import pytest

from app.change_intelligence.analysis.fulfilment_judge import (
    FULFILMENT_RANK,
    apply_baseline_consistency,
    apply_card_evidence_consistency,
    apply_fulfilment_guards,
    apply_label_consistency,
    apply_pr_code_consistency,
    pr_context_hunks,
    validate_fulfilment_payload,
)
from app.change_intelligence.analysis.hunk_inventory import DiffHunk
from app.change_intelligence.analysis.hunk_scope_verdict import HunkAttribution
from app.change_intelligence.analysis.import_resolver import (
    RepositoryLayout,
    parse_dependency_manifest,
    resolve_imports,
)
from app.change_intelligence.analysis.module_index import build_module_index
from app.change_intelligence.analysis.scope_decision import (
    build_scope_decision,
    fulfilment_counters,
    fulfilment_status,
)
from app.change_intelligence.analysis.scope_validation_llm import _assess_hunk_fulfilment
from app.change_intelligence.schemas.analysis import EvidenceCertainty
from app.change_intelligence.schemas.impact import (
    ImportClassification,
    ImportDeclarationKind,
    ImportDependency,
)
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
from app.change_intelligence.services.poc_dashboard import _label_normalisation
from app.llm.models import LLMCompletion, LLMCompletionRequest
from app.llm.service import LLMService

_REQ1 = "req:ac:example:1"
_REQ2 = "req:ac:example:2"
_LINE = "+    if item.state in ACTIVE_STATES:"


class _ScriptedModel:
    model = "test-model"
    provider_name = "test"

    def __init__(self, replies: dict[str, dict]) -> None:
        self.replies = replies
        self.criteria_sent: list[dict] = []

    async def complete(self, request: LLMCompletionRequest) -> LLMCompletion:
        user = next(item.content for item in request.messages if item.role == "user")
        payload = json.loads(user)
        self.criteria_sent = payload["criteria"]
        rows = [
            {
                "requirement_id": item["requirement_id"],
                "rationale": "Judged from the shown hunks.",
                "missing_behaviour": [],
                "notes": [],
                "baseline_lines": [],
                **self.replies[item["requirement_id"]],
            }
            for item in payload["criteria"]
        ]
        return LLMCompletion(content=json.dumps({"criteria": rows}), model=self.model)

    def connection_report(self, **kwargs):
        raise AssertionError("connection_report is unused")


def _hunk() -> DiffHunk:
    return DiffHunk(
        hunk_id="src/service.py#1",
        path="src/service.py",
        header="@@ -1,2 +1,3 @@",
        old_start=1,
        new_start=1,
        added_lines=(_LINE,),
        removed_lines=(),
        changed_lines=(_LINE,),
        enclosing_symbol="check",
        symbol_limitation=None,
        path_kind="source",
        body_lines=(" def check(item):", _LINE, "     return 0"),
        head_source="def check(item):\n    if item.state in ACTIVE_STATES:\n    return 0\n",
    )


def _attribution(serves: tuple[str, ...]) -> HunkAttribution:
    return HunkAttribution(
        hunk_id="src/service.py#1",
        path="src/service.py",
        role="implements",
        serves_criteria=serves,
        what_it_does="Checks only active items.",
        evidence_lines=(_LINE,),
        path_kind="source",
        enclosing_symbol="check",
    )


def _assessment(requirement_id: str) -> RequirementSemanticAssessment:
    return RequirementSemanticAssessment(
        requirement_id=requirement_id,
        statement=f"Criterion {requirement_id}",
        source_kind="acceptance_criterion",
        classification=SemanticFulfilmentClassification.INSUFFICIENT_EVIDENCE,
        certainty=EvidenceCertainty.LOW,
        explanation="Not yet judged.",
    )


def _result(requirement_ids: list[str], serves: tuple[str, ...]) -> TaskScopeComparisonResult:
    semantic = SemanticScopeAnalysis(
        overall_classification=OverallSemanticScopeClassification.INSUFFICIENT_EVIDENCE,
        summary=SemanticScopeSummary(explanation="Pending fulfilment."),
        requirements=[_assessment(item) for item in requirement_ids],
        evaluated_requirement_count=len(requirement_ids),
        explanation="Pending fulfilment.",
        scope_decision=ScopeDecisionRecord(
            scope_verdict="in_scope",
            hunk_attributions=[
                {
                    "hunk_id": "src/service.py#1",
                    "path": "src/service.py",
                    "role": "implements",
                    "serves_criteria": list(serves),
                    "evidence_lines": [_LINE],
                    "path_kind": "source",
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
                title="Example task",
                acceptance_criteria=[f"Criterion {item}" for item in requirement_ids],
            )
        ),
        semantic_scope=semantic,
    )


# Fix 1: the label must match the judge's own findings.


def test_label_consistency_fires_only_on_missing_behaviour() -> None:
    label, _, change = apply_label_consistency(
        "delivered_by_pr", "Mostly done.", ["pending items are not checked"]
    )
    assert label == "partially_delivered"
    assert change is not None
    assert change["from_label"] == "delivered_by_pr"
    assert "pending items are not checked" in change["reason"]

    assert apply_label_consistency("delivered_by_pr", "Done.", [])[2] is None
    assert apply_label_consistency("partially_delivered", "Part.", ["x"])[2] is None
    assert apply_label_consistency("not_delivered", "None.", ["x"])[2] is None


def test_label_consistency_follows_the_judges_case_findings() -> None:
    def case(name: str, holds: bool) -> dict:
        return {"case": name, "holds_after_pr": holds, "how": ""}

    label, _, change = apply_label_consistency(
        "delivered_by_pr", "Done.", [], [case("first state", True), case("second state", False)]
    )
    assert label == "partially_delivered"
    assert "second state" in change["reason"]

    label, _, change = apply_label_consistency(
        "partially_delivered", "Part.", ["the whole behaviour"], [case("only case", False)]
    )
    assert label == "not_delivered"
    assert change["from_label"] == "partially_delivered"

    assert apply_label_consistency(
        "delivered_by_pr", "Done.", [], [case("a", True), case("b", True)]
    )[2] is None
    # Never upgrades: a negative label stays even when every case holds.
    assert apply_label_consistency("not_delivered", "No.", [], [case("a", True)])[2] is None


def test_payload_separates_missing_behaviour_from_notes() -> None:
    rows, error = validate_fulfilment_payload(
        {
            "criteria": [
                {
                    "requirement_id": _REQ1,
                    "label": "delivered_by_pr",
                    "rationale": "Done.",
                    "missing_behaviour": ["", "second branch"],
                    "notes": ["not covered by a test"],
                },
                {"requirement_id": _REQ2, "label": "not_delivered", "rationale": "No."},
            ]
        },
        {_REQ1, _REQ2},
    )
    assert error is None
    assert rows[_REQ1]["missing_behaviour"] == ["second branch"]
    assert rows[_REQ1]["notes"] == ["not covered by a test"]
    assert rows[_REQ2]["missing_behaviour"] == []
    assert rows[_REQ2]["notes"] == []


@pytest.mark.asyncio
async def test_delivered_with_missing_behaviour_is_normalised_and_traced() -> None:
    model = _ScriptedModel(
        {
            _REQ1: {
                "label": "delivered_by_pr",
                "missing_behaviour": ["one required state is not checked"],
                "notes": ["naming could be clearer"],
            }
        }
    )
    result = await _assess_hunk_fulfilment(
        _result([_REQ1], (_REQ1,)),
        {"hunks": [_hunk()], "attributions": [_attribution((_REQ1,))]},
        LLMService(model),
    )
    item = result.semantic_scope.requirements[0]
    assert item.classification == SemanticFulfilmentClassification.PARTIALLY_IMPLEMENTS
    assert item.missing_functionality == ["one required state is not checked"]
    assert item.fulfilment_notes == ["naming could be clearer"]
    overrides = [
        row
        for row in item.assessment_trace.overrides
        if row.component == "fulfilment_consistency"
    ]
    assert len(overrides) == 1
    assert overrides[0].from_label == "delivered_by_pr"
    assert overrides[0].to_label == "partially_delivered"
    assert _label_normalisation(item) == (
        "Normalised from Implemented: judge reported missing behaviour"
    )


@pytest.mark.asyncio
async def test_notes_alone_do_not_block_delivery() -> None:
    model = _ScriptedModel(
        {_REQ1: {"label": "delivered_by_pr", "notes": ["not covered by a test"]}}
    )
    result = await _assess_hunk_fulfilment(
        _result([_REQ1], (_REQ1,)),
        {"hunks": [_hunk()], "attributions": [_attribution((_REQ1,))]},
        LLMService(model),
    )
    item = result.semantic_scope.requirements[0]
    assert item.classification == SemanticFulfilmentClassification.IMPLEMENTS
    assert item.fulfilment_notes == ["not covered by a test"]
    assert _label_normalisation(item) is None
    assert not any(
        row.component == "fulfilment_consistency"
        for row in item.assessment_trace.overrides
    )


def test_already_on_base_requires_a_cited_baseline_line() -> None:
    excerpts = [{"path": "src/service.py", "excerpt": "def check(item):\n    raise Blocked()"}]
    kept = apply_baseline_consistency(
        "already_on_base",
        "Base raises.",
        ["    raise   Blocked()"],
        excerpts,
        criterion_has_own_implementation=True,
    )
    assert kept == ("already_on_base", "Base raises.", None)

    label, _, change = apply_baseline_consistency(
        "already_on_base",
        "Nothing blocked it before.",
        [],
        excerpts,
        criterion_has_own_implementation=False,
    )
    assert label == "not_delivered"
    assert change is not None and change["from_label"] == "already_on_base"
    assert "already-on-main not verified" in change["reason"]

    label, _, change = apply_baseline_consistency(
        "already_on_base",
        "Nothing blocked it before.",
        ["a line that was never supplied"],
        excerpts,
        criterion_has_own_implementation=True,
    )
    assert label == "delivered_by_pr"
    assert "its own attributed implementation hunk" in change["reason"]
    assert apply_baseline_consistency(
        "not_delivered", "No.", [], excerpts, criterion_has_own_implementation=True
    )[2] is None

    # A bare call shows that code runs, not what it does; an assertion call does.
    calls = [
        {
            "path": "tests/test_service.py",
            "excerpt": "reject(store, item.id)  # setup\nself.assertEqual(submit(store).state, 'open')",
        }
    ]
    assert apply_baseline_consistency(
        "already_on_base",
        "Base allows it.",
        ["reject(store, item.id)  # setup"],
        calls,
        criterion_has_own_implementation=False,
    )[0] == "not_delivered"
    assert apply_baseline_consistency(
        "already_on_base",
        "Base allows it.",
        ["self.assertEqual(submit(store).state, 'open')"],
        calls,
        criterion_has_own_implementation=False,
    )[0] == "already_on_base"

    # A declaration header names code but shows no behaviour.
    assert apply_baseline_consistency(
        "already_on_base",
        "Nothing blocked it before.",
        ["def check(item):", "def check("],
        excerpts,
        criterion_has_own_implementation=False,
    )[0] == "not_delivered"

    clipped = [{"excerpt": "    Raises:\n        BlockedError: If the item is inact"}]
    assert apply_baseline_consistency(
        "already_on_base",
        "Base raises.",
        ["BlockedError: If the item is inactive."],
        clipped,
        criterion_has_own_implementation=False,
    )[2] is None


@pytest.mark.asyncio
async def test_uncited_already_on_base_without_own_hunk_is_not_delivered() -> None:
    model = _ScriptedModel(
        {
            _REQ1: {"label": "delivered_by_pr"},
            _REQ2: {"label": "already_on_base", "baseline_lines": []},
        }
    )
    result = await _assess_hunk_fulfilment(
        _result([_REQ1, _REQ2], (_REQ1,)),
        {"hunks": [_hunk()], "attributions": [_attribution((_REQ1,))]},
        LLMService(model),
    )
    item = next(
        row for row in result.semantic_scope.requirements if row.requirement_id == _REQ2
    )
    assert item.classification == SemanticFulfilmentClassification.NOT_IMPLEMENTED
    assert item.fulfilment_notes == ["already-on-main not verified"]
    assert item.evidence == []
    overrides = [
        row
        for row in item.assessment_trace.overrides
        if row.component == "fulfilment_baseline_consistency"
    ]
    assert [(row.from_label, row.to_label) for row in overrides] == [
        ("already_on_base", "not_delivered")
    ]
    assert _label_normalisation(item) == (
        "Normalised from Already Implemented: judge cited no baseline code showing the behaviour"
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("judge_label", sorted(FULFILMENT_RANK))
async def test_criterion_without_own_hunks_is_never_unproven(judge_label) -> None:
    model = _ScriptedModel(
        {_REQ1: {"label": "delivered_by_pr"}, _REQ2: {"label": judge_label}}
    )
    result = await _assess_hunk_fulfilment(
        _result([_REQ1, _REQ2], (_REQ1,)),
        {"hunks": [_hunk()], "attributions": [_attribution((_REQ1,))]},
        LLMService(model),
    )
    item = next(
        row for row in result.semantic_scope.requirements if row.requirement_id == _REQ2
    )
    # Delivery may still hold implicitly through code attributed to another criterion.
    implicit = {
        "delivered_by_pr": SemanticFulfilmentClassification.IMPLEMENTS,
        "partially_delivered": SemanticFulfilmentClassification.PARTIALLY_IMPLEMENTS,
    }
    assert item.classification == implicit.get(
        judge_label, SemanticFulfilmentClassification.NOT_IMPLEMENTED
    )
    assert ("already-on-main not verified" in item.fulfilment_notes) == (
        judge_label == "already_on_base"
    )


def test_delivery_claim_without_own_hunks_or_card_lines_is_not_delivered() -> None:
    label, _, change = apply_card_evidence_consistency(
        "delivered_by_pr", "Holds.", has_card_evidence=False, has_own_hunks=False
    )
    assert label == "not_delivered"
    assert change["to_label"] == "not_delivered"
    assert apply_card_evidence_consistency(
        "delivered_by_pr", "Holds.", has_card_evidence=False, has_own_hunks=True
    )[0] == "unproven"


@pytest.mark.asyncio
async def test_uncited_already_on_base_with_own_hunk_is_delivered_and_traced() -> None:
    model = _ScriptedModel({_REQ1: {"label": "already_on_base", "baseline_lines": []}})
    result = await _assess_hunk_fulfilment(
        _result([_REQ1], (_REQ1,)),
        {"hunks": [_hunk()], "attributions": [_attribution((_REQ1,))]},
        LLMService(model),
    )
    item = result.semantic_scope.requirements[0]
    assert item.classification == SemanticFulfilmentClassification.IMPLEMENTS
    assert "not covered by a test" in item.fulfilment_notes
    assert any(_LINE in (row.excerpt or "") for row in item.evidence)
    override = next(
        row
        for row in item.assessment_trace.overrides
        if row.component == "fulfilment_baseline_consistency"
    )
    assert (override.from_label, override.to_label) == ("already_on_base", "delivered_by_pr")
    assert "its own attributed implementation hunk" in override.reason


def test_delivery_claim_without_any_pr_code_is_not_delivered() -> None:
    label, _, change = apply_pr_code_consistency(
        "delivered_by_pr", "Holds after the PR.", pr_changes_criterion_code=False
    )
    assert label == "not_delivered"
    assert change["from_label"] == "delivered_by_pr"
    assert apply_pr_code_consistency(
        "delivered_by_pr", "Done.", pr_changes_criterion_code=True
    )[2] is None
    assert apply_pr_code_consistency(
        "already_on_base", "Base.", pr_changes_criterion_code=False
    )[2] is None


_LABELS = tuple(FULFILMENT_RANK)


def _post_step_outcomes():
    """(step, label before, label after, documented exception) for every input combination."""
    excerpts = [{"excerpt": "    raise Blocked()"}]
    holds = {"case": "first", "holds_after_pr": True}
    fails = {"case": "second", "holds_after_pr": False}
    for label in _LABELS:
        for inspected, impl, test in product((True, False), repeat=3):
            evidence = {
                "evidence_inspected": inspected,
                "has_implementation": impl,
                "has_asserting_test": test,
            }
            yield "guard", label, apply_fulfilment_guards(evidence, label, "r")[0], False
        for missing in ([], ["x"]):
            for cases in ([], [holds], [fails], [holds, fails]):
                after = apply_label_consistency(label, "r", missing, cases)[0]
                yield "label_consistency", label, after, False
        for flag in (True, False):
            after = apply_pr_code_consistency(label, "r", pr_changes_criterion_code=flag)[0]
            yield "pr_code", label, after, False
            after = apply_card_evidence_consistency(label, "r", has_card_evidence=flag)[0]
            yield "card_evidence", label, after, False
            for lines in ([], ["raise Blocked()"]):
                after = apply_baseline_consistency(
                    label, "r", lines, excerpts, criterion_has_own_implementation=flag
                )[0]
                documented = (
                    label == "already_on_base" and after == "delivered_by_pr" and flag and not lines
                )
                yield "baseline", label, after, documented


def test_no_post_step_raises_a_label_except_the_documented_case() -> None:
    raised = {
        (step, before, after, documented)
        for step, before, after, documented in _post_step_outcomes()
        if FULFILMENT_RANK[after] > FULFILMENT_RANK[before]
    }
    assert raised == {("baseline", "already_on_base", "delivered_by_pr", True)}


@pytest.mark.asyncio
@pytest.mark.parametrize("judged", _LABELS)
@pytest.mark.parametrize("own_hunk", [True, False])
async def test_pipeline_never_raises_the_judged_label(judged: str, own_hunk: bool) -> None:
    # Without its own hunk the criterion is judged against another criterion's hunk.
    serves = (_REQ1,) if own_hunk else (_REQ2,)
    result = await _assess_hunk_fulfilment(
        _result([_REQ1], serves),
        {"hunks": [_hunk()], "attributions": [_attribution(serves)]},
        LLMService(_ScriptedModel({_REQ1: {"label": judged, "baseline_lines": []}})),
    )
    item = result.semantic_scope.requirements[0]
    final = fulfilment_status(item.classification)
    if judged == "already_on_base" and own_hunk:
        assert final == "delivered_by_pr"
    else:
        assert FULFILMENT_RANK[final] <= FULFILMENT_RANK[judged]


# Fix 4: implicit criteria are judged against the pull request's other hunks.


def test_pr_context_hunks_are_implementation_hunks_for_other_criteria() -> None:
    hunk = _hunk()
    assert pr_context_hunks(_REQ2, hunks=[hunk], attributions=[_attribution((_REQ1,))])
    assert pr_context_hunks(_REQ1, hunks=[hunk], attributions=[_attribution((_REQ1,))]) == []
    assert pr_context_hunks(_REQ2, hunks=[hunk], attributions=[_attribution(())]) == []


@pytest.mark.asyncio
async def test_implicit_criterion_is_judged_and_cites_context_hunk() -> None:
    model = _ScriptedModel(
        {
            _REQ1: {"label": "delivered_by_pr"},
            _REQ2: {"label": "delivered_by_pr", "notes": ["not covered by a test"]},
        }
    )
    result = await _assess_hunk_fulfilment(
        _result([_REQ1, _REQ2], (_REQ1,)),
        {"hunks": [_hunk()], "attributions": [_attribution((_REQ1,))]},
        LLMService(model),
    )
    sent = {row["requirement_id"]: row for row in model.criteria_sent}
    assert sent[_REQ2]["pr_context_hunks"]
    assert "pr_context_hunks" not in sent[_REQ1]
    implicit = next(
        item for item in result.semantic_scope.requirements if item.requirement_id == _REQ2
    )
    assert implicit.classification == SemanticFulfilmentClassification.IMPLEMENTS
    assert implicit.fulfilment_notes == ["not covered by a test"]
    assert any(_LINE in (row.excerpt or "") for row in implicit.evidence)


# Fix 2: every counter is a recount of the per-criterion labels.


def _row(requirement_id: str, classification: SemanticFulfilmentClassification):
    return RequirementSemanticAssessment(
        requirement_id=requirement_id,
        statement=f"Criterion {requirement_id}",
        source_kind="acceptance_criterion",
        classification=classification,
        certainty=EvidenceCertainty.MEDIUM,
        explanation="fixture",
        assessment_method="llm",
    )


_C = SemanticFulfilmentClassification


@pytest.mark.parametrize(
    ("verdict", "classifications", "kwargs"),
    [
        (
            "in_scope",
            [_C.IMPLEMENTS, _C.PARTIALLY_IMPLEMENTS, _C.NOT_IMPLEMENTED, _C.RELATED_SUPPORTING],
            {},
        ),
        (
            "partially_in_scope",
            [_C.IMPLEMENTS, _C.IMPLEMENTS, _C.IMPLEMENTS, _C.IMPLEMENTS],
            {"unrelated_changed_path": True},
        ),
        (
            "out_of_scope",
            [_C.NOT_IMPLEMENTED, _C.NOT_IMPLEMENTED, _C.UNRELATED, _C.NOT_IMPLEMENTED],
            {"all_changed_paths_inspected": True},
        ),
    ],
)
def test_counters_equal_recount_for_every_scope_verdict(verdict, classifications, kwargs) -> None:
    rows = [_row(f"req:ac:x:{index}", item) for index, item in enumerate(classifications)]
    decision = build_scope_decision(
        rows, evidence_inspected=True, evidence_complete=True, **kwargs
    )
    assert decision.scope_verdict == verdict
    labels = list(decision.fulfilment_summary.values())
    counters = fulfilment_counters(decision.fulfilment_summary)
    assert counters["total"] == len(rows)
    assert counters["implemented_in_pr"] == labels.count("delivered_by_pr")
    assert counters["partially"] == labels.count("partially_delivered")
    assert counters["already_implemented"] == labels.count("already_on_base")
    assert counters["not_completed"] == labels.count("not_delivered")
    assert counters["unproven"] == labels.count("unproven")
    assert counters["satisfied"] == (
        counters["implemented_in_pr"] + counters["already_implemented"]
    )
    assert sum(
        counters[key]
        for key in ("implemented_in_pr", "partially", "already_implemented", "not_completed", "unproven")
    ) == counters["total"]


# Fix 5: only imports that resolve inside the repository are internal.


def _import(module: str, from_file: str = "app/service.py") -> ImportDependency:
    return ImportDependency(
        from_file=from_file,
        imported_module=module,
        imported_names=[],
        declaration_kind=ImportDeclarationKind.ABSOLUTE_IMPORT,
        source_module_id=from_file.removesuffix(".py").replace("/", "."),
        revision="r",
    )


def test_import_absent_from_repository_is_external_not_an_internal_gap() -> None:
    tree = [
        "app/__init__.py",
        "app/service.py",
        "app/requests.py",
        "tests/test_service.py",
        "pytest.ini",
    ]
    index = build_module_index(["app/__init__.py", "app/service.py"], revision="r")
    resolved = resolve_imports(
        [
            _import("pytest", "tests/test_service.py"),
            _import("app.database"),
            _import("requests", "tests/test_service.py"),
        ],
        index=index,
        symbols=[],
        repository_paths=tree,
    )
    by_module = {item.imported_module: item for item in resolved}
    assert by_module["pytest"].classification == ImportClassification.EXTERNAL
    assert by_module["pytest"].resolution_method == "not_in_repository"
    # Inside a repository package but not in the analysed index: still an internal gap.
    assert by_module["app.database"].classification == ImportClassification.UNRESOLVED
    # A bare third-party name is not matched to a nested repository file.
    assert by_module["requests"].classification == ImportClassification.EXTERNAL


def test_without_complete_tree_missing_imports_stay_unresolved() -> None:
    index = build_module_index(["app/service.py"], revision="r")
    resolved = resolve_imports([_import("pytest")], index=index, symbols=[])
    assert resolved[0].classification == ImportClassification.UNRESOLVED


def test_layout_counts_source_files_and_directories_only() -> None:
    layout = RepositoryLayout.from_paths(["pytest.ini", "src/pkg/mod.py", "lib/util.ts"])
    assert not layout.contains("pytest")
    assert layout.contains("pkg.mod")
    assert layout.contains("util")


def test_dependency_manifests_are_parsed() -> None:
    pyproject = (
        '[project]\ndependencies = ["fastapi>=0.110", "pydantic[email]"]\n'
        '[project.optional-dependencies]\ndev = ["pytest>=8"]\n'
        '[tool.poetry.dependencies]\npython = "^3.12"\nhttpx = "*"\n'
    )
    assert parse_dependency_manifest("pyproject.toml", pyproject) == {
        "fastapi",
        "pydantic",
        "pytest",
        "httpx",
    }
    setup_cfg = (
        "[options]\ninstall_requires =\n    requests>=2\n    click\n"
        "[options.extras_require]\ntest = pytest-cov\n"
    )
    assert {"requests", "click", "pytest_cov"} <= parse_dependency_manifest("setup.cfg", setup_cfg)
    assert parse_dependency_manifest("requirements/dev.txt", "pytest==8\n") == {"pytest"}

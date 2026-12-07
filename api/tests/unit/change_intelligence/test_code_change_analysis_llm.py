"""Mocked Nemotron readings for Module 5 code-change analysis."""

from __future__ import annotations

import json

import pytest

from app.change_intelligence.providers import create_mock_providers
from app.change_intelligence.providers.mock import PHASE4_IN_SCOPE_PR, REPOSITORY_ID
from app.change_intelligence.schemas.analysis import (
    ChangeClassification,
    ChangeSummary,
    ChangeType,
    DiffCompleteness,
    EvidenceCertainty,
    EvidenceReference,
    FileChangeAnalysis,
    OverallAnalysis,
    OverallScopeClassification,
)
from app.change_intelligence.schemas.context import ChangedFileContext
from app.change_intelligence.services.code_change_analysis import CodeChangeAnalysisEngine
from app.change_intelligence.services.code_change_analysis_llm import enrich_code_change_analysis
from app.change_intelligence.services.context_assembly import ChangeIntelligenceService
from app.change_intelligence.services.task_understanding import TaskUnderstandingService
from app.change_intelligence.storage.mapping_review_store import (
    create_in_memory_mapping_review_store,
)
from app.llm.errors import LLMNotConfiguredError, LLMTimeoutError
from app.llm.models import LLMCompletion, LLMCompletionRequest
from app.llm.service import LLMService

_PATH = "api/app/change_intelligence/services/context_assembly.py"
_DIFF = (
    "+class ChangeIntelligenceService:\n"
    "+    async def get_context(self):\n"
    "+        return AnalysisContext(...)\n"
)
_QUOTE = "return AnalysisContext(...)"


class _ScriptedModel:
    def __init__(self, result: LLMCompletion | Exception) -> None:
        self.result = result
        self.requests: list[LLMCompletionRequest] = []
        self.model = "nvidia/nemotron-3-ultra-550b-a55b"
        self.provider_name = "openai-compatible"

    async def complete(self, request: LLMCompletionRequest) -> LLMCompletion:
        self.requests.append(request)
        if isinstance(self.result, Exception):
            raise self.result
        return self.result

    def connection_report(self, **kwargs: object) -> object:
        raise AssertionError(kwargs)


def _completion(payload: dict[str, object]) -> LLMCompletion:
    return LLMCompletion(
        content=json.dumps(payload),
        model="nvidia/nemotron-3-ultra-550b-a55b",
    )


def _service(result: LLMCompletion | Exception) -> tuple[LLMService, _ScriptedModel]:
    model = _ScriptedModel(result)
    return LLMService(model), model


def _files() -> tuple[ChangeSummary, list[FileChangeAnalysis], OverallAnalysis, list[ChangedFileContext]]:
    analysis = FileChangeAnalysis(
        path=_PATH,
        change_type=ChangeType.ADDED,
        additions=40,
        deletions=0,
        diff_available=True,
        classification=ChangeClassification.IN_SCOPE,
        explanation="Diff and path evidence overlap explicit task requirements.",
        related_requirement_ids=["req:description:task-1"],
        evidence=[
            EvidenceReference(kind="diff", reference=_PATH, detail="Provider-supplied patch content.")
        ],
        certainty=EvidenceCertainty.HIGH,
    )
    summary = ChangeSummary(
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
        contributor_logins=["phase4-author"],
        summary="1 changed file(s); diff completeness=complete; 1 commit(s).",
    )
    overall = OverallAnalysis(
        overall_scope_classification=OverallScopeClassification.IN_SCOPE,
        in_scope_paths=[_PATH],
        summary="All analyzed files were classified in-scope based on available evidence.",
        limitations=["Deterministic token/path/diff overlap analysis only."],
    )
    changed = [
        ChangedFileContext(path=_PATH, status="added", additions=40, deletions=0, diff=_DIFF)
    ]
    return summary, [analysis], overall, changed


@pytest.mark.asyncio
async def test_grounded_diff_finding_preserves_deterministic_classification() -> None:
    summary, files, overall, changed = _files()
    llm, model = _service(
        _completion(
            {
                "findings": [
                    {
                        "path": _PATH,
                        "kind": "changed_functionality",
                        "evidence": _QUOTE,
                        "explanation": f"The added service can {_QUOTE}",
                    },
                    {
                        "path": "billing/invoice.py",
                        "kind": "potential_issue",
                        "evidence": _QUOTE,
                        "explanation": f"This depends on billing and {_QUOTE}",
                    },
                ]
            }
        )
    )
    new_summary, new_files, new_overall = await enrich_code_change_analysis(
        summary, files, overall, changed, llm
    )

    assert new_summary == summary
    assert new_files[0].classification == files[0].classification
    assert new_files[0].explanation == files[0].explanation
    assert new_files[0].related_requirement_ids == files[0].related_requirement_ids
    assert new_files[0].certainty == files[0].certainty
    assert new_files[0].additions == 40
    assert new_overall.overall_scope_classification == overall.overall_scope_classification
    assert new_overall.summary == overall.summary
    assert new_overall.missing_evidence == []
    notes = [item for item in new_files[0].evidence if item.kind == "changed_functionality"]
    assert len(notes) == 1
    assert notes[0].reference == _PATH
    assert _QUOTE in (notes[0].detail or "")
    assert "billing" not in (notes[0].detail or "")
    assert any("not supported by a changed-file diff" in item for item in new_overall.limitations)
    assert model.requests[0].disable_thinking is True
    assert _PATH in model.requests[0].messages[1].content


@pytest.mark.asyncio
async def test_timeout_keeps_the_deterministic_analysis() -> None:
    summary, files, overall, changed = _files()
    llm, _model = _service(LLMTimeoutError())
    new_summary, new_files, new_overall = await enrich_code_change_analysis(
        summary, files, overall, changed, llm
    )
    assert new_summary == summary
    assert new_files == files
    assert new_overall.overall_scope_classification == overall.overall_scope_classification
    assert new_overall.missing_evidence == overall.missing_evidence
    assert new_overall.in_scope_paths == overall.in_scope_paths
    assert any("timed out" in item for item in new_overall.limitations)


@pytest.mark.asyncio
async def test_invalid_model_response_is_ignored() -> None:
    summary, files, overall, changed = _files()
    llm, _model = _service(LLMCompletion(content="not json", model="nvidia/nemotron-3-ultra-550b-a55b"))
    _, new_files, new_overall = await enrich_code_change_analysis(
        summary, files, overall, changed, llm
    )
    assert new_files == files
    assert any("not valid JSON" in item for item in new_overall.limitations)


@pytest.mark.asyncio
async def test_unconfigured_model_matches_the_deterministic_analysis() -> None:
    summary, files, overall, changed = _files()
    llm, model = _service(LLMNotConfiguredError())
    result = await enrich_code_change_analysis(summary, files, overall, changed, llm)
    assert result == (summary, files, overall)
    assert model.requests


@pytest.mark.asyncio
async def test_files_without_diffs_do_not_call_the_model() -> None:
    summary, files, overall, changed = _files()
    changed[0] = changed[0].model_copy(update={"diff": None})
    files[0] = files[0].model_copy(update={"diff_available": False})
    llm, model = _service(_completion({"findings": []}))
    result = await enrich_code_change_analysis(summary, files, overall, changed, llm)
    assert result == (summary, files, overall)
    assert model.requests == []


@pytest.mark.asyncio
async def test_explain_without_a_model_matches_module5_regression() -> None:
    providers = create_mock_providers()
    context = await ChangeIntelligenceService(
        providers, mapping_review_store=create_in_memory_mapping_review_store()
    ).get_context(REPOSITORY_ID, PHASE4_IN_SCOPE_PR)
    assert context.task is not None
    understanding = TaskUnderstandingService().understand_task(context.task)
    engine = CodeChangeAnalysisEngine()
    explained = await engine.explain(context=context, understanding=understanding)
    assert explained == engine.analyze(context=context, understanding=understanding)


@pytest.mark.asyncio
async def test_engine_appends_only_a_quote_from_the_changed_file() -> None:
    providers = create_mock_providers()
    context = await ChangeIntelligenceService(
        providers, mapping_review_store=create_in_memory_mapping_review_store()
    ).get_context(REPOSITORY_ID, PHASE4_IN_SCOPE_PR)
    assert context.task is not None
    understanding = TaskUnderstandingService().understand_task(context.task)
    llm, _model = _service(
        _completion(
            {
                "findings": [
                    {
                        "path": _PATH,
                        "kind": "behaviour_change",
                        "evidence": _QUOTE,
                        "explanation": f"get_context now does {_QUOTE}",
                    }
                ]
            }
        )
    )
    engine = CodeChangeAnalysisEngine(llm=llm)
    deterministic = engine.analyze(context=context, understanding=understanding)
    summary, files, overall = await engine.explain(context=context, understanding=understanding)
    assert summary == deterministic[0]
    assert overall == deterministic[2]
    assert [item.classification for item in files] == [
        item.classification for item in deterministic[1]
    ]
    assert [item.related_requirement_ids for item in files] == [
        item.related_requirement_ids for item in deterministic[1]
    ]
    matched = next(item for item in files if item.path == _PATH)
    assert any(
        item.kind == "behaviour_change" and item.reference == _PATH and _QUOTE in (item.detail or "")
        for item in matched.evidence
    )


_CHECKOUT_DIFFS = {
    "shopcore/checkout.py": (
        "@@ -1,2 +1,6 @@\n+from shopcore.inventory import reserve\n"
        "+from shopcore.missing_gateway import capture\n+\n def checkout(order_id):\n"
        "-    return order_id\n+    held = reserve(order_id)\n+    return held"
    ),
    "shopcore/inventory.py": (
        "@@ -1,2 +1,5 @@\n+from shopcore.orders import Order\n+\n def reserve(order_id):\n"
        "-    return order_id\n+    return Order(order_id)"
    ),
    "shopcore/orders.py": (
        "@@ -0,0 +1,4 @@\n+class Order:\n+    def __init__(self, order_id):\n"
        "+        self.order_id = order_id"
    ),
}

# Nemotron's reply before the prompt listed quotable lines: multi-line evidence
# with diff markers dropped, and explanations that paraphrase instead of quoting.
_LIVE_MULTI_LINE_REPLY = {
    "findings": [
        {
            "path": "shopcore/checkout.py",
            "kind": "changed_functionality",
            "evidence": "from shopcore.inventory import reserve\nfrom shopcore.missing_gateway import capture\n\ndef checkout(order_id):\n    held = reserve(order_id)\n    return held",
            "explanation": "checkout now imports reserve from inventory and capture from missing_gateway, calls reserve(order_id), and returns the held value instead of the original order_id.",
        },
        {
            "path": "shopcore/inventory.py",
            "kind": "changed_functionality",
            "evidence": "from shopcore.orders import Order\n\ndef reserve(order_id):\n    return Order(order_id)",
            "explanation": "reserve now imports Order from orders and returns an Order instance instead of the raw order_id.",
        },
        {
            "path": "shopcore/orders.py",
            "kind": "changed_functionality",
            "evidence": "class Order:\n    def __init__(self, order_id):\n        self.order_id = order_id",
            "explanation": "New Order class added with an __init__ storing order_id; reserve now returns this object.",
        },
    ]
}


def _checkout_inputs() -> tuple[ChangeSummary, list[FileChangeAnalysis], OverallAnalysis, list[ChangedFileContext]]:
    paths = list(_CHECKOUT_DIFFS)
    files = [
        FileChangeAnalysis(
            path=path,
            change_type=ChangeType.MODIFIED,
            additions=3,
            deletions=1,
            diff_available=True,
            classification=ChangeClassification.IN_SCOPE,
            explanation="Diff and path evidence overlap explicit task requirements.",
            evidence=[EvidenceReference(kind="diff", reference=path, detail="Provider-supplied patch content.")],
            certainty=EvidenceCertainty.HIGH,
        )
        for path in paths
    ]
    summary = ChangeSummary(
        total_files_changed=3,
        added_files=0,
        modified_files=3,
        removed_files=0,
        renamed_files=0,
        unknown_files=0,
        files_with_diff=3,
        files_without_diff=0,
        diff_completeness=DiffCompleteness.COMPLETE,
        commit_count=1,
        contributor_logins=["inventory-author"],
        summary="3 changed file(s); diff completeness=complete; 1 commit(s).",
    )
    overall = OverallAnalysis(
        overall_scope_classification=OverallScopeClassification.IN_SCOPE,
        in_scope_paths=paths,
        summary="All analyzed files were classified in-scope based on available evidence.",
        limitations=["Deterministic token/path/diff overlap analysis only."],
    )
    changed = [
        ChangedFileContext(path=path, status="modified", additions=3, deletions=1, diff=diff)
        for path, diff in _CHECKOUT_DIFFS.items()
    ]
    return summary, files, overall, changed


def _model_notes(files: list[FileChangeAnalysis]) -> list[EvidenceReference]:
    return [
        evidence
        for item in files
        for evidence in item.evidence
        if evidence.kind in {"changed_functionality", "behaviour_change", "potential_issue"}
    ]


@pytest.mark.asyncio
async def test_prompt_asks_for_one_verbatim_line_from_listed_changed_lines() -> None:
    summary, files, overall, changed = _checkout_inputs()
    llm, model = _service(_completion({"findings": []}))
    await enrich_code_change_analysis(summary, files, overall, changed, llm)

    system = model.requests[0].messages[0].content
    assert system.startswith("You read pull-request diffs")
    for rule in (
        "exactly one entry of that same file's changed_lines",
        "a single line, no line breaks, no + or - marker, no ellipsis",
        "explanation contains the evidence string verbatim",
        "Discuss only that file and that line",
        "do not write the words task or depend",
    ):
        assert rule in system

    payload = json.loads(model.requests[0].messages[1].content)
    by_path = {item["path"]: item for item in payload["files"]}
    assert by_path["shopcore/checkout.py"]["changed_lines"] == [
        "from shopcore.inventory import reserve",
        "from shopcore.missing_gateway import capture",
        "return order_id",
        "held = reserve(order_id)",
        "return held",
    ]
    assert by_path["shopcore/orders.py"]["changed_lines"] == [
        "class Order:",
        "def __init__(self, order_id):",
        "self.order_id = order_id",
    ]
    for path, item in by_path.items():
        assert item["diff"] == _CHECKOUT_DIFFS[path]
        for line in item["changed_lines"]:
            assert "\n" not in line and not line.startswith(("+", "-"))
            assert " ".join(line.split()) in " ".join(_CHECKOUT_DIFFS[path].split())


@pytest.mark.asyncio
async def test_single_line_quotes_in_the_corrected_format_are_accepted() -> None:
    summary, files, overall, changed = _checkout_inputs()
    findings = [
        ("shopcore/checkout.py", "behaviour_change", "held = reserve(order_id)",
         "held = reserve(order_id) makes checkout reserve the order before returning."),
        ("shopcore/checkout.py", "potential_issue", "from shopcore.missing_gateway import capture",
         "from shopcore.missing_gateway import capture imports capture, which is unused in checkout."),
        ("shopcore/inventory.py", "changed_functionality", "return Order(order_id)",
         "return Order(order_id) makes reserve return an Order instead of the raw id."),
        ("shopcore/orders.py", "changed_functionality", "self.order_id = order_id",
         "self.order_id = order_id stores the id on each new Order."),
    ]
    llm, _model = _service(
        _completion(
            {
                "findings": [
                    {"path": path, "kind": kind, "evidence": quote, "explanation": explanation}
                    for path, kind, quote, explanation in findings
                ]
            }
        )
    )
    new_summary, new_files, new_overall = await enrich_code_change_analysis(
        summary, files, overall, changed, llm
    )

    notes = _model_notes(new_files)
    assert [(item.reference, item.kind, item.detail) for item in notes] == [
        (path, kind, explanation) for path, kind, _quote, explanation in findings
    ]
    assert new_overall == overall
    assert new_summary == summary
    assert [item.classification for item in new_files] == [item.classification for item in files]


@pytest.mark.asyncio
async def test_validator_still_rejects_the_live_multi_line_reply() -> None:
    summary, files, overall, changed = _checkout_inputs()
    llm, _model = _service(_completion(_LIVE_MULTI_LINE_REPLY))
    _summary, new_files, new_overall = await enrich_code_change_analysis(
        summary, files, overall, changed, llm
    )
    assert _model_notes(new_files) == []
    assert new_files == files
    assert new_overall.limitations[-1] == (
        "Language model findings were omitted because they were not supported by a changed-file diff."
    )


@pytest.mark.parametrize(
    ("path", "evidence", "explanation"),
    [
        # Quote is a real line but the explanation paraphrases it.
        ("shopcore/inventory.py", "return Order(order_id)", "reserve now returns an Order instance."),
        # Mentions a file that is not in this diff.
        ("shopcore/inventory.py", "return Order(order_id)",
         "return Order(order_id) is defined in shopcore/orders.py."),
        # Introduces dependency language the diff does not support.
        ("shopcore/inventory.py", "return Order(order_id)",
         "return Order(order_id) adds a dependency on the order model."),
        # Ellipsis instead of a verbatim line.
        ("shopcore/checkout.py", "held = reserve(...)", "held = reserve(...) reserves the order."),
        # Real line quoted against the wrong file.
        ("shopcore/orders.py", "held = reserve(order_id)", "held = reserve(order_id) reserves the order."),
    ],
)
@pytest.mark.asyncio
async def test_validator_still_rejects_ungrounded_single_line_findings(
    path: str, evidence: str, explanation: str
) -> None:
    summary, files, overall, changed = _checkout_inputs()
    llm, _model = _service(
        _completion(
            {
                "findings": [
                    {"path": path, "kind": "changed_functionality", "evidence": evidence, "explanation": explanation}
                ]
            }
        )
    )
    _summary, new_files, new_overall = await enrich_code_change_analysis(
        summary, files, overall, changed, llm
    )
    assert _model_notes(new_files) == []
    assert "not supported by a changed-file diff" in new_overall.limitations[-1]

"""Attribution chunking: file-aware packing under a budget, retry and split on failure."""

from __future__ import annotations

import json

import pytest

from app.change_intelligence.analysis.hunk_inventory import parse_file_hunks
from app.change_intelligence.analysis.scope_attribution_judge import (
    _file_groups,
    attribute_hunks,
    chunk_hunks,
    split_chunk,
    validate_attribution_entries,
    validate_attribution_payload,
)
from app.change_intelligence.analysis.scope_judge_settings import ScopeJudgeSettings
from app.llm.models import LLMCompletion, LLMCompletionRequest
from app.llm.service import LLMService

_AC = "req:ac:example:1"
_PATCH = """@@ -1,2 +1,3 @@
 def compute():
+    return 1
     return 0
"""


def _hunks(*paths: str):
    rows = []
    for path in paths:
        rows.extend(parse_file_hunks(path, _PATCH))
    return rows


def _settings(chunk_max_chars: int = 24000) -> ScopeJudgeSettings:
    return ScopeJudgeSettings(
        model="gpt-4.1",
        fallback_model="",
        temperature=0.0,
        max_tokens=1000,
        timeout_seconds=5.0,
        prompt_max_chars=96000,
        hunk_context_lines=2,
        self_consistency_runs=1,
        fulfilment_temperature=0.0,
        fulfilment_max_tokens=1000,
        fulfilment_timeout_seconds=5.0,
        fulfilment_prompt_max_chars=20000,
        chunk_max_chars=chunk_max_chars,
    )


def test_test_files_follow_their_implementation_file() -> None:
    groups = _file_groups(_hunks("tests/test_alpha.py", "pkg/beta.py", "pkg/alpha.py", "README.md"))
    assert [[hunk.path for hunk in group] for group in groups] == [
        ["pkg/beta.py"],
        ["pkg/alpha.py", "tests/test_alpha.py"],
        ["README.md"],
    ]


def test_chunks_respect_the_budget_and_never_split_a_hunk() -> None:
    hunks = _hunks(*(f"pkg/mod_{index}.py" for index in range(6)))
    kwargs = dict(title="T", description=None, criteria=[(_AC, "Returns one.")], allowed_paths=None)
    single = chunk_hunks(hunks, prompt_max_chars=96000, **kwargs)
    assert [len(chunk) for chunk in single] == [6]
    tight = chunk_hunks(hunks, prompt_max_chars=1800, **kwargs)
    assert len(tight) > 1
    assert [hunk.hunk_id for chunk in tight for hunk in chunk] == [hunk.hunk_id for hunk in hunks]


def test_split_cuts_at_the_file_boundary_nearest_the_middle() -> None:
    chunk = _hunks("a.py", "b.py", "c.py", "d.py")
    left, right = split_chunk(chunk)
    assert [hunk.path for hunk in left] == ["a.py", "b.py"]
    assert [hunk.path for hunk in right] == ["c.py", "d.py"]


class _PickyJudge:
    """Paraphrases the evidence line of one hunk; answers every other hunk correctly."""

    model = "gpt-4.1"
    provider_name = "test"

    def __init__(self, bad_hunk: str) -> None:
        self.bad_hunk = bad_hunk
        self.chunks: list[list[str]] = []

    async def complete(self, request: LLMCompletionRequest) -> LLMCompletion:
        user = next(item.content for item in request.messages if item.role == "user")
        payload = json.loads(user.split("\nThe previous reply was rejected")[0])
        ids = [row["hunk_id"] for row in payload["hunks"]]
        self.chunks.append(ids)
        reply = {
            "hunks": [
                {
                    "hunk_id": hunk_id,
                    "role": "implements",
                    "serves_criteria": [_AC],
                    "what_it_does": "Returns one.",
                    "evidence_lines": ["return one" if hunk_id == self.bad_hunk else "+    return 1"],
                    "evidence_by_criterion": [],
                }
                for hunk_id in ids
            ]
        }
        return LLMCompletion(content=json.dumps(reply), model=self.model)

    def connection_report(self, **kwargs):
        raise AssertionError("unused")


@pytest.mark.asyncio
async def test_valid_hunks_are_kept_and_only_the_invalid_hunk_is_retried() -> None:
    hunks = _hunks("pkg/a.py", "pkg/b.py", "pkg/c.py", "pkg/d.py")
    judge = _PickyJudge(bad_hunk="pkg/c.py#1")
    result = await attribute_hunks(
        LLMService(judge),
        hunks,
        title="Compute",
        description=None,
        criteria=[(_AC, "The service returns one.")],
        settings=_settings(),
    )
    by_id = {item.hunk_id: item for item in result["attributions"]}
    assert [hunk_id for hunk_id, item in by_id.items() if not item.judged] == ["pkg/c.py#1"]
    assert all(by_id[hunk_id].judged for hunk_id in ("pkg/a.py#1", "pkg/b.py#1", "pkg/d.py#1"))
    # The whole chunk once; afterwards only the invalid hunk is asked again.
    assert judge.chunks == [[hunk.hunk_id for hunk in hunks]] + [["pkg/c.py#1"]] * 3
    assert [call["outcome"] for call in result["calls"]] == ["partially_judged", "rejected"]
    assert {row["hunk_id"] for row in result["rejections"]} == {"pkg/c.py#1"}
    assert "pkg/c.py#1" in result["limitations"][0]


class _FlakyJudge(_PickyJudge):
    """Paraphrases one hunk's evidence on the first call only."""

    async def complete(self, request: LLMCompletionRequest) -> LLMCompletion:
        completion = await super().complete(request)
        self.bad_hunk = None
        return completion


@pytest.mark.asyncio
async def test_retried_hunk_is_merged_with_the_hunks_kept_from_the_first_reply() -> None:
    hunks = _hunks("pkg/a.py", "pkg/b.py", "pkg/c.py")
    judge = _FlakyJudge(bad_hunk="pkg/b.py#1")
    result = await attribute_hunks(
        LLMService(judge),
        hunks,
        title="Compute",
        description=None,
        criteria=[(_AC, "The service returns one.")],
        settings=_settings(),
    )
    assert judge.chunks == [["pkg/a.py#1", "pkg/b.py#1", "pkg/c.py#1"], ["pkg/b.py#1"]]
    assert [item.hunk_id for item in result["attributions"]] == [hunk.hunk_id for hunk in hunks]
    assert all(item.judged for item in result["attributions"])
    assert [call["outcome"] for call in result["calls"]] == ["judged"]


def _entry(hunk_id: str, evidence: str = "+    return 1") -> dict:
    return {
        "hunk_id": hunk_id,
        "role": "implements",
        "serves_criteria": [_AC],
        "what_it_does": "Returns one.",
        "evidence_lines": [evidence],
        "evidence_by_criterion": [],
    }


def test_entry_validation_keeps_every_valid_hunk() -> None:
    hunks = _hunks("pkg/a.py", "pkg/b.py", "pkg/c.py", "pkg/d.py")
    reply = {
        "hunks": [
            _entry("pkg/a.py#1"),
            _entry("pkg/b.py#1", evidence="return one"),
            _entry("pkg/c.py#1"),
            _entry("pkg/c.py#1"),
            _entry("pkg/z.py#1"),
        ]
    }
    valid, rejections = validate_attribution_entries(reply, hunks, {_AC})
    assert list(valid) == ["pkg/a.py#1"]
    assert [(row.rule, row.hunk_id) for row in rejections] == [
        ("evidence_not_verbatim", "pkg/b.py#1"),
        ("duplicate_hunk_id", "pkg/c.py#1"),
        ("unknown_hunk_id", "pkg/z.py#1"),
        ("omitted_hunk_ids", "pkg/d.py#1"),
    ]
    assert validate_attribution_payload(reply, hunks, {_AC})[1].rule == "evidence_not_verbatim"
    whole, error = validate_attribution_payload(
        {"hunks": [_entry(hunk.hunk_id) for hunk in hunks]}, hunks, {_AC}
    )
    assert error is None and [item.hunk_id for item in whole] == [h.hunk_id for h in hunks]


def test_a_clipped_quote_is_completed_from_its_single_source_line() -> None:
    patch = """@@ -1,1 +1,3 @@
 # Notes
+are past their first-response deadline with no response, assigns each to the
+lead of the team
"""
    hunks = parse_file_hunks("README.md", patch)
    reply = {
        "hunks": [
            {
                "hunk_id": "README.md#1",
                "role": "supports",
                "serves_criteria": [_AC],
                "what_it_does": "Documents the behaviour.",
                "evidence_lines": ["+are past their first-response deadline with no response"],
                "evidence_by_criterion": [
                    {"criterion_id": _AC, "evidence_lines": ["past their first-response deadline"]}
                ],
            }
        ]
    }
    attributions, error = validate_attribution_payload(reply, hunks, {_AC})
    assert error is None
    full = "+are past their first-response deadline with no response, assigns each to the"
    assert attributions[0].evidence_lines == (full,)
    assert attributions[0].evidence_by_criterion == ((_AC, (full,)),)

    # Short or invented text is still rejected.
    reply["hunks"][0]["evidence_lines"] = ["+lead of"]
    assert validate_attribution_payload(reply, hunks, {_AC})[1].rule == "evidence_not_verbatim"
    reply["hunks"][0]["evidence_lines"] = ["+are past their deadline and are reassigned to a lead"]
    assert validate_attribution_payload(reply, hunks, {_AC})[1].rule == "evidence_not_verbatim"


@pytest.mark.asyncio
async def test_retry_prompt_asks_for_every_hunk_id() -> None:
    prompts: list[str] = []

    class _Recorder(_PickyJudge):
        async def complete(self, request):
            prompts.append(next(item.content for item in request.messages if item.role == "user"))
            return await super().complete(request)

    await attribute_hunks(
        LLMService(_Recorder(bad_hunk="pkg/a.py#1")),
        _hunks("pkg/a.py", "pkg/b.py"),
        title="Compute",
        description=None,
        criteria=[(_AC, "The service returns one.")],
        settings=_settings(),
    )
    assert "one entry for every hunk id (pkg/a.py#1)" in prompts[1]
    assert "pkg/b.py#1" not in prompts[1]

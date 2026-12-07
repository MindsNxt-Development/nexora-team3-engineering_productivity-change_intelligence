"""Grounded language-model relevance notes for deterministic Module 9 recommendations.

Recommendation ids, selection, score, priority, ordering, confidence, and
evidence stay exactly as the prioritizer produced them; this module never
returns a modified recommendation result. A model sentence is kept only when it
names an existing recommended test, one of its changed paths, and quotes one of
its static-analysis evidence lines.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.change_intelligence.schemas.test_prioritization import (
    PrioritizedTestRecommendation,
    TestPrioritizationResult,
)
from app.llm.errors import LLMError, LLMNotConfiguredError, LLMTimeoutError
from app.llm.models import LLMCompletionRequest, LLMMessage
from app.llm.service import LLMService

_MAX_RECOMMENDATIONS = 8
_MAX_EVIDENCE_LINES = 8
_MIN_EVIDENCE = 8

_SYSTEM_PROMPT = (
    "You explain why an existing recommended test is relevant to a code change. "
    "Return one JSON object and no other text. "
    "Each input recommendation has an id, the test, the changed_paths and changed_symbols "
    "it relates to, its relationship_types, and evidence_lines from static analysis. "
    "Rules for every explanation: "
    "(1) recommendation_id is one input id, copied exactly; give at most one explanation per "
    "id and never invent a test or recommendation. "
    "(2) changed_path is one entry of that recommendation's changed_paths. "
    "(3) evidence_excerpt is copied character for character from one entry of that "
    "recommendation's evidence_lines, on a single line. "
    "(4) explanation names the test exactly as given in test, names changed_path, and "
    "contains evidence_excerpt verbatim, in one or two sentences on why the test is relevant "
    "to that change. Never paraphrase the excerpt: an import line such as "
    "from a.b import c must appear in the explanation as from a.b import c, not as "
    "imports c from a.b. "
    "(5) Use only the supplied data: do not name other files, tests, or modules, do not write "
    "the words task or depend in any form, and do not state or change priority, score, or "
    "confidence. "
    "(6) Do not claim the test was run, passed, failed, covers code, verifies behaviour, or "
    "will catch or detect a defect; static evidence only shows a relationship. "
    'Shape: {"explanations": [{"recommendation_id": string, "changed_path": string, '
    '"evidence_excerpt": string, "explanation": string}]}. '
    'Example, for test "test_cart_total" with changed_paths ["app/cart.py"] and evidence_lines '
    '["cart_total(items)"], and test "tests/test_cart.py" with changed_paths ["app/cart.py"] '
    'and evidence_lines ["from app.cart import cart_total"]: {"explanations": ['
    '{"recommendation_id": "testrec:1", "changed_path": "app/cart.py", '
    '"evidence_excerpt": "cart_total(items)", '
    '"explanation": "test_cart_total calls cart_total(items), so it is relevant to the '
    'change in app/cart.py."}, '
    '{"recommendation_id": "testrec:2", "changed_path": "app/cart.py", '
    '"evidence_excerpt": "from app.cart import cart_total", '
    '"explanation": "tests/test_cart.py contains from app.cart import cart_total, so it is '
    'relevant to the change in app/cart.py."}]}'
)

_OUTCOME_CLAIM = re.compile(
    r"\b(pass(?:es|ed|ing)?|fail(?:s|ed|ing|ure)?|cover(?:s|ed|age)?|guarantee\w*|"
    r"prove[sn]?|proof|detect\w*|catch(?:es)?|ran|executed?|execution|"
    r"verif(?:y|ies|ied))\b",
    re.IGNORECASE,
)
_PRIORITY = re.compile(r"\bP[0-3]\b")
_TEST_IDENTIFIER = re.compile(r"\btest_[A-Za-z0-9_]+")
_PATH_LIKE = re.compile(r"[A-Za-z0-9_./-]+\.[A-Za-z0-9]+")

TIMEOUT_NOTE = "Language model test explanation was not applied because the request timed out."
FAILED_NOTE = "Language model test explanation was not applied because the request failed."
INVALID_NOTE = "Language model test explanation was not applied because the response was not valid JSON."
REJECTED_NOTE = (
    "Language model test explanations were omitted because they were not supported by the "
    "recommendation evidence."
)
PARTLY_REJECTED_NOTE = (
    "Some language model test explanations were omitted because they were not supported by "
    "the recommendation evidence."
)


@dataclass(frozen=True, slots=True)
class TestRelevanceExplanation:
    __test__ = False

    recommendation_id: str
    test: str
    changed_path: str
    explanation: str


@dataclass(frozen=True, slots=True)
class TestRecommendationExplanations:
    __test__ = False

    sent: int = 0
    explanations: tuple[TestRelevanceExplanation, ...] = ()
    limitations: tuple[str, ...] = ()
    rejected: int = 0


class _Explanation(BaseModel):
    model_config = ConfigDict(extra="ignore")

    recommendation_id: str = Field(min_length=1)
    changed_path: str = Field(min_length=1)
    evidence_excerpt: str = Field(min_length=_MIN_EVIDENCE, max_length=300)
    explanation: str = Field(min_length=1, max_length=500)


async def explain_test_recommendations(
    result: TestPrioritizationResult | None,
    llm: LLMService | None,
) -> TestRecommendationExplanations:
    """Explain existing recommendations; never adds, removes, or reorders them."""
    inputs = _inputs(result)
    if llm is None or not inputs:
        return TestRecommendationExplanations()
    sent = len(inputs)
    try:
        completion = await llm.complete(
            LLMCompletionRequest(
                messages=(
                    LLMMessage(role="system", content=_SYSTEM_PROMPT),
                    LLMMessage(role="user", content=_user_prompt(inputs)),
                ),
                temperature=0,
                max_tokens=700,
                disable_thinking=True,
            )
        )
    except LLMNotConfiguredError:
        return TestRecommendationExplanations(sent=sent)
    except LLMTimeoutError:
        return TestRecommendationExplanations(sent=sent, limitations=(TIMEOUT_NOTE,))
    except LLMError:
        return TestRecommendationExplanations(sent=sent, limitations=(FAILED_NOTE,))

    payload = _json_object(completion.content)
    if payload is None:
        return TestRecommendationExplanations(sent=sent, limitations=(INVALID_NOTE,), rejected=1)
    accepted, rejected = _accepted(payload.get("explanations"), inputs)
    limitations: tuple[str, ...] = ()
    if rejected:
        limitations = (PARTLY_REJECTED_NOTE if accepted else REJECTED_NOTE,)
    return TestRecommendationExplanations(
        sent=sent,
        explanations=tuple(accepted),
        limitations=limitations,
        rejected=rejected,
    )


def _inputs(result: TestPrioritizationResult | None) -> dict[str, dict[str, Any]]:
    if result is None:
        return {}
    found: dict[str, dict[str, Any]] = {}
    for item in result.recommendations[:_MAX_RECOMMENDATIONS]:
        lines = _evidence_lines(item)
        if not item.changed_paths or not lines:
            continue
        found[item.recommendation_id] = {
            "recommendation_id": item.recommendation_id,
            "test": _test_label(item),
            "test_file_path": item.test_file_path,
            "changed_paths": list(item.changed_paths),
            "changed_symbols": list(item.changed_symbols),
            "relationship_types": [value.value for value in item.relationship_types],
            "evidence_lines": lines,
            "priority": item.priority.value,
        }
    return found


def _test_label(item: PrioritizedTestRecommendation) -> str:
    return item.test_qualname or item.test_name or item.test_file_path


def _evidence_lines(item: PrioritizedTestRecommendation) -> list[str]:
    lines: list[str] = []
    for evidence in item.evidence:
        for text in (evidence.summary, evidence.explanation):
            if not text:
                continue
            for raw in text.splitlines():
                line = raw.strip()
                if len(line) >= _MIN_EVIDENCE and line not in lines:
                    lines.append(line)
    return lines[:_MAX_EVIDENCE_LINES]


def _user_prompt(inputs: dict[str, dict[str, Any]]) -> str:
    recommendations = [
        {key: value for key, value in item.items() if key != "priority"}
        for item in inputs.values()
    ]
    return json.dumps({"recommendations": recommendations}, ensure_ascii=True)


def _accepted(
    raw: Any, inputs: dict[str, dict[str, Any]]
) -> tuple[list[TestRelevanceExplanation], int]:
    if not isinstance(raw, list):
        return [], 1 if raw not in (None, []) else 0
    accepted: list[TestRelevanceExplanation] = []
    rejected = 0
    seen: set[str] = set()
    for item in raw:
        try:
            parsed = _Explanation.model_validate(item)
        except ValidationError:
            rejected += 1
            continue
        recommendation_id = parsed.recommendation_id.strip()
        changed_path = parsed.changed_path.strip()
        excerpt = " ".join(parsed.evidence_excerpt.split())
        explanation = " ".join(parsed.explanation.split())
        source = inputs.get(recommendation_id)
        if (
            source is None
            or recommendation_id in seen
            or changed_path not in source["changed_paths"]
            or not any(_contained(excerpt, line) for line in source["evidence_lines"])
            or source["test"] not in explanation
            or changed_path not in explanation
            or not _contained(excerpt, explanation)
            or _unsupported(explanation, excerpt, source)
        ):
            rejected += 1
            continue
        seen.add(recommendation_id)
        accepted.append(
            TestRelevanceExplanation(
                recommendation_id=recommendation_id,
                test=source["test"],
                changed_path=changed_path,
                explanation=explanation,
            )
        )
    return accepted, rejected


def _unsupported(text: str, excerpt: str, source: dict[str, Any]) -> bool:
    allowed = "\n".join(
        [
            source["test"],
            source["test_file_path"],
            *source["changed_paths"],
            *source["changed_symbols"],
            *source["relationship_types"],
            *source["evidence_lines"],
        ]
    ).casefold()
    lowered = text.casefold()
    for word in ("depend", "task"):
        if word in lowered and word not in allowed:
            return True
    for fragment in _PATH_LIKE.findall(text):
        if fragment.casefold() not in allowed:
            return True
    for name in _TEST_IDENTIFIER.findall(text):
        if name.casefold() not in allowed:
            return True
    if any(value != source["priority"] for value in _PRIORITY.findall(text)):
        return True
    prose = _remove(text, [excerpt, source["test"]])
    return _OUTCOME_CLAIM.search(prose) is not None


def _remove(text: str, quotes: list[str]) -> str:
    collapsed = " ".join(text.split())
    for quote in quotes:
        collapsed = re.sub(re.escape(" ".join(quote.split())), " ", collapsed, flags=re.IGNORECASE)
    return collapsed


def _contained(excerpt: str, source: str) -> bool:
    return " ".join(excerpt.casefold().split()) in " ".join(source.casefold().split())


def _json_object(content: str) -> dict[str, Any] | None:
    text = content.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        value = json.loads(text[start : end + 1])
    except json.JSONDecodeError:
        return None
    if not isinstance(value, dict):
        return None
    return value

"""Grounded language-model notes for an existing Module 5 code-change analysis.

Classification, scope, requirement coverage, and diff counts stay on the
deterministic result. A model finding is kept only when its excerpt appears in
the diff of a file that actually changed.
"""

from __future__ import annotations

import json
import re
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.change_intelligence.schemas.analysis import (
    ChangeSummary,
    EvidenceReference,
    FileChangeAnalysis,
    OverallAnalysis,
)
from app.change_intelligence.schemas.context import ChangedFileContext
from app.llm.errors import LLMError, LLMNotConfiguredError, LLMTimeoutError
from app.llm.models import LLMCompletionRequest, LLMMessage
from app.llm.service import LLMService

_KINDS = {"changed_functionality", "behaviour_change", "potential_issue"}
_MAX_FINDINGS = 6
_MAX_PER_FILE = 2
_MAX_DIFF_CHARS = 6000
_MAX_FILES = 8
_MAX_LINES_PER_FILE = 40
_MIN_QUOTE = 8

_SYSTEM_PROMPT = (
    "You read pull-request diffs. Return one JSON object and no other text. "
    "Each input file has a path, its diff, and changed_lines: the changed lines of that "
    "diff with the leading + or - marker removed. "
    "Rules for every finding: "
    "(1) path is one input path, copied exactly. "
    "(2) evidence is exactly one entry of that same file's changed_lines, copied character "
    "for character: a single line, no line breaks, no + or - marker, no ellipsis, nothing "
    "added, removed, or reworded. "
    "(3) explanation contains the evidence string verbatim, followed by one sentence on "
    "what that line does in that file. "
    "(4) Discuss only that file and that line. Do not name any other file, path, or "
    "module unless it appears in the evidence line, and do not write the words task or "
    "depend in any form. "
    "(5) kind is changed_functionality, behaviour_change, or potential_issue. "
    "At most 2 findings per file and 6 in total, each with different evidence. "
    'Shape: {"findings": [{"path": string, "kind": string, "evidence": string, '
    '"explanation": string}]}. '
    'Example, for path app/cart.py whose changed_lines include "total = price * qty": '
    '{"findings": [{"path": "app/cart.py", "kind": "changed_functionality", '
    '"evidence": "total = price * qty", '
    '"explanation": "total = price * qty now computes the total from price and quantity."}]}'
)


class _ModelFinding(BaseModel):
    model_config = ConfigDict(extra="ignore")

    path: str = Field(min_length=1)
    kind: str
    evidence: str = Field(min_length=_MIN_QUOTE, max_length=400)
    explanation: str = Field(min_length=_MIN_QUOTE, max_length=500)


async def enrich_code_change_analysis(
    summary: ChangeSummary,
    file_analyses: list[FileChangeAnalysis],
    overall: OverallAnalysis,
    changed_files: list[ChangedFileContext],
    llm: LLMService,
) -> tuple[ChangeSummary, list[FileChangeAnalysis], OverallAnalysis]:
    diffs = {
        item.path: item.diff.strip()
        for item in changed_files
        if item.diff and item.diff.strip()
    }
    if not diffs:
        return summary, file_analyses, overall
    try:
        completion = await llm.complete(
            LLMCompletionRequest(
                messages=(
                    LLMMessage(role="system", content=_SYSTEM_PROMPT),
                    LLMMessage(role="user", content=_user_prompt(diffs)),
                ),
                temperature=0,
                max_tokens=800,
                disable_thinking=True,
            )
        )
    except LLMNotConfiguredError:
        return summary, file_analyses, overall
    except LLMTimeoutError:
        return summary, file_analyses, _note(
            overall,
            "Language model code reading was not applied because the request timed out.",
        )
    except LLMError:
        return summary, file_analyses, _note(
            overall,
            "Language model code reading was not applied because the request failed.",
        )

    payload = _json_object(completion.content)
    if payload is None:
        return summary, file_analyses, _note(
            overall,
            "Language model code reading was not applied because the response was not valid JSON.",
        )
    accepted, rejected = _accepted_findings(payload.get("findings"), diffs)
    if not accepted:
        if rejected:
            return summary, file_analyses, _note(
                overall,
                "Language model findings were omitted because they were not supported by a changed-file diff.",
            )
        return summary, file_analyses, overall
    return summary, _with_evidence(file_analyses, accepted), (
        _note(
            overall,
            "Some language model findings were omitted because they were not supported by a changed-file diff.",
        )
        if rejected
        else overall
    )


def _user_prompt(diffs: dict[str, str]) -> str:
    files = []
    for path, diff in list(diffs.items())[:_MAX_FILES]:
        excerpt = diff[:_MAX_DIFF_CHARS]
        files.append({"path": path, "diff": excerpt, "changed_lines": _changed_lines(excerpt)})
    return json.dumps({"files": files}, ensure_ascii=True)


def _changed_lines(diff: str) -> list[str]:
    """Quotable lines: each one is a verbatim substring of ``diff``."""
    lines: list[str] = []
    for raw in diff.splitlines():
        if raw[:1] not in {"+", "-"} or raw.startswith(("+++", "---")):
            continue
        line = raw[1:].strip()
        if len(line) >= _MIN_QUOTE and line not in lines:
            lines.append(line)
        if len(lines) >= _MAX_LINES_PER_FILE:
            break
    return lines


def _accepted_findings(
    raw_findings: Any, diffs: dict[str, str]
) -> tuple[list[tuple[str, EvidenceReference]], int]:
    if not isinstance(raw_findings, list):
        return [], 1 if raw_findings not in (None, []) else 0
    accepted: list[tuple[str, EvidenceReference]] = []
    per_file: dict[str, int] = {}
    rejected = 0
    seen: set[tuple[str, str]] = set()
    for raw in raw_findings:
        if len(accepted) >= _MAX_FINDINGS:
            rejected += 1
            continue
        try:
            finding = _ModelFinding.model_validate(raw)
        except ValidationError:
            rejected += 1
            continue
        path = finding.path.strip()
        quote = " ".join(finding.evidence.split())
        kind = finding.kind.strip()
        diff = diffs.get(path, "")
        explanation = " ".join(finding.explanation.split())
        key = (path, quote.casefold())
        if (
            path not in diffs
            or kind not in _KINDS
            or len(quote) < _MIN_QUOTE
            or key in seen
            or per_file.get(path, 0) >= _MAX_PER_FILE
            or not _contained(quote, diff)
            or not _contained(quote, explanation)
            or _unsupported(explanation, path, diff)
            or _unsupported(quote, path, diff)
        ):
            rejected += 1
            continue
        seen.add(key)
        per_file[path] = per_file.get(path, 0) + 1
        accepted.append(
            (
                path,
                EvidenceReference(
                    kind=kind,
                    reference=path,
                    detail=explanation,
                ),
            )
        )
    return accepted, rejected


def _with_evidence(
    file_analyses: list[FileChangeAnalysis],
    accepted: list[tuple[str, EvidenceReference]],
) -> list[FileChangeAnalysis]:
    grouped: dict[str, list[EvidenceReference]] = {}
    for path, evidence in accepted:
        grouped.setdefault(path, []).append(evidence)
    updated: list[FileChangeAnalysis] = []
    for item in file_analyses:
        extra = grouped.get(item.path)
        if not extra:
            updated.append(item)
            continue
        updated.append(item.model_copy(update={"evidence": [*item.evidence, *extra]}))
    return updated


def _contained(excerpt: str, source: str) -> bool:
    return " ".join(excerpt.casefold().split()) in " ".join(source.casefold().split())


def _unsupported(text: str, path: str, diff: str) -> bool:
    lowered_diff = diff.casefold()
    lowered_text = text.casefold()
    for word in ("task", "depend"):
        if word in lowered_text and word not in lowered_diff:
            return True
    for fragment in re.findall(r"[A-Za-z0-9_./-]+\.[A-Za-z0-9]+", text):
        lowered = fragment.casefold()
        if lowered == path.casefold() or lowered in path.casefold():
            continue
        if lowered not in lowered_diff:
            return True
    return False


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


def _note(overall: OverallAnalysis, message: str) -> OverallAnalysis:
    if message in overall.limitations:
        return overall
    return overall.model_copy(update={"limitations": [*overall.limitations, message]})

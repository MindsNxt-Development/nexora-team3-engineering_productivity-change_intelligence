"""Deterministic scope verdict from judged hunk attributions.

Fulfilment labels never enter this roll-up.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from itertools import product

import re

from app.change_intelligence.analysis.hunk_inventory import DiffHunk, path_kind


_CONTRIBUTING_ROLES = {"implements", "supports"}
_JUDGED_ROLES = {"implements", "supports", "test", "unrelated"}


@dataclass(frozen=True)
class HunkAttribution:
    hunk_id: str
    path: str
    role: str
    serves_criteria: tuple[str, ...]
    what_it_does: str
    evidence_lines: tuple[str, ...]
    path_kind: str
    enclosing_symbol: str | None = None
    judged: bool = True
    evidence_by_criterion: tuple[tuple[str, tuple[str, ...]], ...] = ()


@dataclass
class HunkScopeVerdict:
    scope_verdict: str
    confidence: str
    limitations: list[str] = field(default_factory=list)
    file_labels: dict[str, str] = field(default_factory=dict)
    outside_allowed_paths: list[str] = field(default_factory=list)


def path_is_allowed(path: str, allowed_paths: list[str] | None) -> bool:
    if not allowed_paths:
        return True
    normalized = path.replace("\\", "/").lstrip("./")
    for raw in allowed_paths:
        allowed = (raw or "").replace("\\", "/").strip().lstrip("./")
        if not allowed:
            continue
        if allowed.endswith("/"):
            if normalized == allowed[:-1] or normalized.startswith(allowed):
                return True
            continue
        if normalized == allowed or normalized.startswith(allowed.rstrip("/") + "/"):
            return True
    return False


def is_test_file_path(path: str, path_kind_value: str | None = None) -> bool:
    """True when generic path conventions classify the file as a test file."""
    return (path_kind_value or "") == "test" or path_kind(path) == "test"


def is_test_hunk(item: HunkAttribution) -> bool:
    """A test-file hunk stays a test hunk even if the judge labels its role otherwise."""
    return item.role == "test" or is_test_file_path(item.path, item.path_kind)


def file_labels_from_hunks(attributions: list[HunkAttribution]) -> dict[str, str]:
    grouped: dict[str, list[HunkAttribution]] = {}
    for item in attributions:
        grouped.setdefault(item.path, []).append(item)
    labels: dict[str, str] = {}
    for path, rows in grouped.items():
        if any(not item.judged or item.role == "insufficient_evidence" for item in rows):
            labels[path] = "insufficient_evidence"
            continue
        contributing = any(
            not is_test_hunk(item)
            and item.role in _CONTRIBUTING_ROLES
            and item.serves_criteria
            for item in rows
        )
        unrelated = any(
            not is_test_hunk(item) and item.role == "unrelated" for item in rows
        )
        tests = any(is_test_hunk(item) for item in rows)
        if contributing and unrelated:
            labels[path] = "partially_in_scope"
        elif contributing:
            labels[path] = "in_scope"
        elif unrelated:
            labels[path] = "out_of_scope"
        elif tests:
            labels[path] = "test"
        else:
            labels[path] = "out_of_scope"
    return labels


def _contributing(attributions: list[HunkAttribution]) -> list[HunkAttribution]:
    return [
        item
        for item in attributions
        if not is_test_hunk(item) and item.role in _CONTRIBUTING_ROLES and item.serves_criteria
    ]


def _truth_table_verdict(attributions: list[HunkAttribution]) -> str:
    contributing = _contributing(attributions)
    unrelated = [
        item for item in attributions if not is_test_hunk(item) and item.role == "unrelated"
    ]
    if contributing and unrelated:
        return "partially_in_scope"
    if contributing:
        return "in_scope"
    return "out_of_scope"


_MAX_SPLIT_VOTE_COMBINATIONS = 256


def _split_vote_can_change_verdict(
    attributions: list[HunkAttribution], variations: list[dict], verdict: str
) -> bool:
    """A hunk without a majority matters only if one of its votes changes the verdict."""
    split = {
        str(item["hunk_id"]): [
            (str(vote.get("role") or ""), tuple(vote.get("serves_criteria") or ()))
            for vote in item.get("votes") or []
        ]
        for item in variations
        if not item.get("majority")
    }
    if not split:
        return False
    if any(not options for options in split.values()):
        return True
    combinations = 1
    for options in split.values():
        combinations *= len(options)
    if combinations > _MAX_SPLIT_VOTE_COMBINATIONS:
        return True
    ids = list(split)
    for choice in product(*(split[hunk_id] for hunk_id in ids)):
        chosen = dict(zip(ids, choice))
        trial = [
            replace(item, role=chosen[item.hunk_id][0], serves_criteria=chosen[item.hunk_id][1])
            if item.hunk_id in chosen
            else item
            for item in attributions
        ]
        if _truth_table_verdict(trial) != verdict:
            return True
    return False


def scope_verdict_from_hunks(
    attributions: list[HunkAttribution],
    *,
    allowed_paths: list[str] | None = None,
    disagreement: bool = False,
    context_omitted: bool = False,
    variations: list[dict] | None = None,
) -> HunkScopeVerdict:
    """Apply the hunk truth table.

    - in_scope: at least one non-test hunk implements or supports a criterion,
      and no non-test hunk is unrelated.
    - partially_in_scope: at least one contributing non-test hunk and at least
      one unrelated non-test hunk.
    - out_of_scope: no non-test hunk contributes to any criterion.
    - insufficient_evidence: a hunk could not be judged.
    """
    limitations: list[str] = []
    if not attributions:
        return HunkScopeVerdict(
            scope_verdict="insufficient_evidence",
            confidence="low",
            limitations=["No changed hunks were available to judge."],
            file_labels={},
        )
    unjudged = [
        item
        for item in attributions
        if not item.judged or item.role not in _JUDGED_ROLES
    ]
    if unjudged:
        return HunkScopeVerdict(
            scope_verdict="insufficient_evidence",
            confidence="low",
            limitations=["One or more hunks could not be judged."],
            file_labels=file_labels_from_hunks(attributions),
        )

    verdict = _truth_table_verdict(attributions)
    contributing = _contributing(attributions)

    outside: list[str] = []
    if allowed_paths:
        for item in contributing:
            if not path_is_allowed(item.path, allowed_paths) and item.path not in outside:
                outside.append(item.path)
        if outside:
            limitations.append("change outside allowed paths")

    test_serves = any(
        is_test_hunk(item) and item.serves_criteria for item in attributions
    )
    if contributing and not test_serves:
        limitations.append("No tests added for in-scope changes")

    variations = list(variations or [])
    if _split_vote_can_change_verdict(attributions, variations, verdict):
        confidence = "low"
    elif outside or disagreement or variations or context_omitted:
        confidence = "medium" if verdict != "insufficient_evidence" else "low"
    else:
        confidence = "high"
    if variations:
        limitations.append(
            "Hunk attribution varied across runs — needs review: "
            + ", ".join(str(item["hunk_id"]) for item in variations)
        )
    elif disagreement:
        limitations.append("Hunk attribution varied across runs — needs review.")

    return HunkScopeVerdict(
        scope_verdict=verdict,
        confidence=confidence,
        limitations=limitations,
        file_labels=file_labels_from_hunks(attributions),
        outside_allowed_paths=outside,
    )


def normalize_contribution_labels(
    attributions: list[HunkAttribution],
) -> tuple[list[HunkAttribution], list[dict[str, str]]]:
    """Keep test-file hunks as tests. Non-test implements/supports need a criterion.

    Empty serves_criteria on a non-test hunk is normalised to unrelated and
    recorded. The change is not silent. Test-file hunks are never rewritten to
    unrelated.
    """
    normalised: list[HunkAttribution] = []
    notes: list[dict[str, str]] = []
    for item in attributions:
        if item.judged and is_test_file_path(item.path, item.path_kind):
            if item.role != "test":
                notes.append(
                    {
                        "hunk_id": item.hunk_id,
                        "from_role": item.role,
                        "to_role": "test",
                        "reason": "hunks in test files keep role test",
                    }
                )
                normalised.append(replace(item, role="test"))
            else:
                normalised.append(item)
            continue
        if (
            item.judged
            and item.role in _CONTRIBUTING_ROLES
            and not item.serves_criteria
        ):
            notes.append(
                {
                    "hunk_id": item.hunk_id,
                    "from_role": item.role,
                    "to_role": "unrelated",
                    "reason": (
                        "role implements or supports requires at least one "
                        "served criterion"
                    ),
                }
            )
            normalised.append(replace(item, role="unrelated"))
            continue
        normalised.append(item)
    return normalised, notes


_ADDED_DEF = re.compile(r"^\+\s*(?:async\s+)?def\s+")
_WRITE = re.compile(
    r"\.\w+\s*(?:\+|-|\*|/)?=|\[[^\]]+\]\s*=|\.(?:add|append|update|pop|extend|remove|clear|discard)\("
)


def hunk_only_reads(hunk: DiffHunk | None) -> bool:
    """True when the hunk only adds a function that reads values and returns them."""
    if hunk is None:
        return False
    definitions = [line for line in hunk.added_lines if _ADDED_DEF.match(line)]
    if len(definitions) != 1:
        return False
    return not any(_WRITE.search(line[1:]) for line in hunk.changed_lines if line[:1] in "+-")


def veto_read_only_display(
    attributions: list[HunkAttribution],
    hunks: list[DiffHunk],
) -> tuple[list[HunkAttribution], list[dict[str, str]]]:
    """A read-only display does not serve a criterion another hunk already implements."""
    by_id = {hunk.hunk_id: hunk for hunk in hunks}
    writers = {
        criterion
        for item in attributions
        if item.role == "implements" and not hunk_only_reads(by_id.get(item.hunk_id))
        for criterion in item.serves_criteria
    }
    updated: list[HunkAttribution] = []
    notes: list[dict[str, str]] = []
    for item in attributions:
        served = set(item.serves_criteria)
        if (
            item.role in _CONTRIBUTING_ROLES
            and served
            and served <= writers
            and hunk_only_reads(by_id.get(item.hunk_id))
        ):
            notes.append(
                {
                    "hunk_id": item.hunk_id,
                    "from_role": item.role,
                    "to_role": "unrelated",
                    "reason": (
                        "hunk only reads, reports or displays data produced by "
                        "the task's behaviour"
                    ),
                }
            )
            updated.append(replace(item, role="unrelated", serves_criteria=()))
            continue
        updated.append(item)
    return updated, notes


def attributed_criteria(attributions: list[HunkAttribution]) -> set[str]:
    served: set[str] = set()
    for item in attributions:
        if item.role in _CONTRIBUTING_ROLES or is_test_hunk(item):
            served.update(item.serves_criteria)
    return served

"""Offline replay of captured live scope-attribution replies.

Captures are produced only by ``scripts/capture_scope_cases.py``.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.change_intelligence.analysis.hunk_inventory import DiffHunk
from app.change_intelligence.analysis.hunk_scope_verdict import (
    normalize_contribution_labels,
    scope_verdict_from_hunks,
)
from app.change_intelligence.analysis.scope_attribution_judge import (
    _parse_json_object,
    validate_attribution_payload,
)

CAPTURE_ROOT = Path(__file__).resolve().parents[2] / "fixtures" / "scope_cases"

EXPECTED = {
    1: "in_scope",
    2: "out_of_scope",
    3: "partially_in_scope",
    4: "out_of_scope",
}

EXPECTED_FULFILMENT = {
    1: ("delivered_by_pr", "delivered_by_pr", "delivered_by_pr", "already_on_base"),
    2: ("not_delivered", "not_delivered", "not_delivered", "already_on_base"),
    3: ("delivered_by_pr", "delivered_by_pr", "delivered_by_pr", "already_on_base"),
    4: ("not_delivered", "not_delivered", "not_delivered", "already_on_base"),
}


def _load(number: int) -> dict:
    path = CAPTURE_ROOT / f"pr{number}.json"
    if not path.exists():
        pytest.skip("live scope captures have not been recorded yet")
    return json.loads(path.read_text(encoding="utf-8"))


def _hunks_from_prompt(prompt: dict) -> list[DiffHunk]:
    hunks: list[DiffHunk] = []
    for hunk in prompt["hunks"]:
        changed = tuple(hunk.get("changed_lines") or [])
        hunks.append(
            DiffHunk(
                hunk_id=hunk["hunk_id"],
                path=hunk["path"],
                header=hunk.get("header") or "",
                old_start=1,
                new_start=1,
                added_lines=tuple(line for line in changed if line.startswith("+")),
                removed_lines=tuple(line for line in changed if line.startswith("-")),
                changed_lines=changed,
                enclosing_symbol=hunk.get("enclosing_symbol"),
                symbol_limitation=hunk.get("symbol_limitation"),
                path_kind=hunk.get("path_kind") or "source",
                surrounding_context=tuple(hunk.get("surrounding_head_context") or []),
            )
        )
    return hunks


@pytest.mark.parametrize("number", [1, 2, 3, 4])
def test_captured_hunk_attribution_matches_acceptance_verdict(number: int) -> None:
    record = _load(number)
    task = json.loads((CAPTURE_ROOT / "task.json").read_text(encoding="utf-8"))
    decision = record["scope_decision"]
    assert decision["scope_verdict"] == EXPECTED[number]
    task_id = task["task_id"]
    summary = decision["fulfilment_summary"]
    assert [
        summary[f"req:ac:{task_id}:{index}"]
        for index in range(1, 5)
    ] == list(EXPECTED_FULFILMENT[number])
    attribution_calls = [
        call
        for call in record.get("calls") or []
        if "acceptance_criteria" in (call.get("user") or "")
        and '"hunks"' in (call.get("user") or "")
    ]
    assert attribution_calls, "capture must include the hunk attribution reply"
    prompt = json.loads(attribution_calls[0]["user"])
    criteria = {item["id"] for item in prompt["task"]["acceptance_criteria"]}
    judged_hunks = _hunks_from_prompt(prompt)
    reply = _parse_json_object(attribution_calls[0]["reply"])
    attributions, error = validate_attribution_payload(reply, judged_hunks, criteria)
    assert error is None, error
    assert attributions is not None
    attributions, _notes = normalize_contribution_labels(attributions)
    verdict = scope_verdict_from_hunks(
        attributions,
        allowed_paths=task.get("allowed_paths") or None,
    )
    assert verdict.scope_verdict == EXPECTED[number]
    if number == 1:
        assert "No tests added for in-scope changes" in verdict.limitations
    if number == 3:
        unrelated = [
            item
            for item in attributions
            if item.role == "unrelated" and "notification" in item.path
        ]
        assert unrelated
        served = {
            criterion
            for item in attributions
            if item.path.endswith(("loans.py", "test_loans.py"))
            for criterion in item.serves_criteria
        }
        task_id = task["task_id"]
        assert {
            f"req:ac:{task_id}:1",
            f"req:ac:{task_id}:2",
            f"req:ac:{task_id}:3",
        } <= served
    if number == 4:
        source_hunks = [
            item
            for item in attributions
            if item.path.endswith("loans.py") and item.role != "test"
        ]
        assert source_hunks
        assert all(not item.serves_criteria for item in source_hunks)


def _linking_capture(name: str) -> dict:
    path = CAPTURE_ROOT / name
    if not path.exists():
        pytest.skip(f"automatic linking capture {name} has not been recorded yet")
    return json.loads(path.read_text(encoding="utf-8"))


def test_capture_without_task_id_uses_provider_map() -> None:
    record = _linking_capture("pr1-provider-link.json")
    assert record["pull_request"] == 1
    assert record["task_id"] == "team2:task:enforce-member-borrowing-limits"
    assert record["linking_method"] == "team2_provider"
    assert record["scope_decision"]["scope_verdict"] == "in_scope"


def test_capture_without_task_id_uses_pull_request_task_line() -> None:
    record = _linking_capture("pr3-metadata-link.json")
    assert record["pull_request"] == 3
    assert record["task_id"] == "team2:task:enforce-member-borrowing-limits"
    assert record["linking_method"] == "pull_request_metadata"
    assert record["scope_decision"]["scope_verdict"] == "partially_in_scope"

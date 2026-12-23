"""Offline replay of cached scope attributions. No LLM calls.

The regression test and ``scripts/update_scope_replay_expectations.py`` share
this module so a rewritten expectation is exactly what the test compares.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from app.change_intelligence.analysis.cross_task_criteria import (
    build_dependency_index,
    refine_cross_task_criteria,
)
from app.change_intelligence.analysis.cross_task_impact import (
    line_locations_from_sources,
    publish_cross_task_impacts,
)
from app.change_intelligence.analysis.hunk_inventory import parse_file_hunks
from app.change_intelligence.analysis.hunk_scope_verdict import (
    HunkAttribution,
    promote_used_helpers,
    scope_verdict_from_hunks,
)
from app.change_intelligence.analysis.scope_decision import apply_scope_fulfilment_consistency

FIXTURE_ROOT = Path(__file__).resolve().parents[2] / "fixtures" / "scope_replay"
INPUTS_PATH = FIXTURE_ROOT / "inputs.json"
EXPECTATIONS_PATH = FIXTURE_ROOT / "expectations.json"

_FINDING_KEYS = (
    "task_id",
    "impact_type",
    "delivery",
    "severity",
    "reason",
    "missing",
    "evidence",
)


def load_inputs() -> list[dict[str, Any]]:
    payload = json.loads(INPUTS_PATH.read_text(encoding="utf-8"))
    return list(payload["cases"])


def load_expectations() -> dict[str, Any]:
    return json.loads(EXPECTATIONS_PATH.read_text(encoding="utf-8"))


def _by_criterion(row: dict[str, Any]) -> tuple[tuple[str, tuple[str, ...]], ...]:
    raw = row.get("evidence_by_criterion") or {}
    if isinstance(raw, dict):
        return tuple(
            (str(criterion), tuple(str(line) for line in lines or ()))
            for criterion, lines in raw.items()
        )
    found: list[tuple[str, tuple[str, ...]]] = []
    for pair in raw:
        if isinstance(pair, (list, tuple)) and len(pair) == 2:
            found.append((str(pair[0]), tuple(str(line) for line in pair[1])))
    return tuple(found)


def _attribution(row: dict[str, Any], hunk: Any) -> HunkAttribution:
    evidence = tuple(str(item) for item in (row.get("evidence_lines") or ()))
    return HunkAttribution(
        hunk_id=hunk.hunk_id,
        path=str(row.get("path") or hunk.path),
        role=str(row.get("role") or ""),
        serves_criteria=tuple(str(item) for item in (row.get("serves_criteria") or ())),
        what_it_does=str(row.get("what_it_does") or "changed lines"),
        evidence_lines=evidence or tuple(hunk.added_lines),
        path_kind=str(row.get("path_kind") or hunk.path_kind),
        enclosing_symbol=hunk.enclosing_symbol or row.get("enclosing_symbol"),
        evidence_by_criterion=_by_criterion(row),
    )


def _match_row(hunk: Any, cached_rows: list[dict[str, Any]]) -> dict[str, Any] | None:
    for row in cached_rows:
        if str(row.get("hunk_id") or "") == hunk.hunk_id:
            return row
    changed = set(hunk.changed_lines)
    candidates = []
    for row in cached_rows:
        if str(row.get("path") or "") != hunk.path:
            continue
        evidence = {str(line) for line in (row.get("evidence_lines") or [])}
        if changed & evidence:
            candidates.append(row)
    if len(candidates) == 1:
        return candidates[0]
    same_path = [row for row in cached_rows if str(row.get("path") or "") == hunk.path]
    if len(same_path) == 1:
        return same_path[0]
    return None


def cross_task_findings(impacts: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    findings = []
    for row in impacts or []:
        if str(row.get("impact_type") or "no_impact") == "no_impact":
            continue
        findings.append(
            {
                key: row.get(key)
                for key in _FINDING_KEYS
                if key != "missing" or str(row.get("impact_type") or "") == "implements_other_task"
            }
        )
    findings.sort(key=lambda item: (str(item.get("task_id") or ""), str(item.get("impact_type") or "")))
    return findings


def _base_from_patch(head: str | None, patch: str | None) -> str | None:
    """Undo a unified patch against the head source."""
    if head is None:
        return None
    if not patch:
        return head
    head_lines = head.splitlines()
    base: list[str] = []
    cursor = 0
    in_hunk = False
    for raw in patch.splitlines():
        if raw.startswith("@@"):
            match = re.match(r"@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@", raw)
            if not match:
                return None
            new_start = int(match.group(1))
            target = max(new_start - 1, 0)
            base.extend(head_lines[cursor:target])
            cursor = target
            in_hunk = True
            continue
        if not in_hunk:
            continue
        if raw.startswith("\\"):
            continue
        if raw.startswith("+"):
            cursor += 1
            continue
        if raw.startswith("-"):
            base.append(raw[1:])
            continue
        if raw.startswith(" ") or raw == "":
            if cursor < len(head_lines):
                base.append(head_lines[cursor])
                cursor += 1
            continue
        break
    base.extend(head_lines[cursor:])
    text = "\n".join(base)
    if head.endswith("\n") and text:
        text += "\n"
    return text


def _replay_locations(case: dict[str, Any]) -> dict[str, dict[str, Any]]:
    sources: list[tuple[str, str | None, str | None]] = []
    for item in case.get("files") or []:
        head = item.get("head_source")
        patch = item.get("patch")
        if head is None:
            continue
        sources.append((str(item["path"]), _base_from_patch(str(head), patch), str(head)))
    return line_locations_from_sources(sources)


def replay_case(case: dict[str, Any]) -> dict[str, Any]:
    """Re-run the deterministic scope steps on one cached case."""
    hunks = []
    for item in case["files"]:
        hunks.extend(
            parse_file_hunks(
                item["path"],
                item.get("patch"),
                head_source=item.get("head_source"),
            )
        )
    cached_rows = list(case["hunk_attributions"])
    rows: list[HunkAttribution] = []
    unmatched: list[str] = []
    consumed: set[int] = set()
    for hunk in hunks:
        matched = _match_row(hunk, cached_rows)
        if matched is None:
            unmatched.append(hunk.hunk_id)
            continue
        consumed.add(id(matched))
        rows.append(_attribution(matched, hunk))
    if unmatched:
        raise AssertionError(f"{case['id']}: cached attribution missing for {unmatched}")
    impacts = list(case.get("cross_task_impacts") or [])
    context = dict(case.get("criterion_context") or {})
    if context:
        sources = {
            str(path): str(source or "")
            for path, source in dict(context.get("sources") or {}).items()
        }
        patches = {str(item["path"]): str(item.get("patch") or "") for item in case["files"]}
        tasks = {
            str(task_id): [str(criterion) for criterion in criteria]
            for task_id, criteria in dict(context.get("tasks") or {}).items()
        }
        index = build_dependency_index(sources, patches)
        impacts = refine_cross_task_criteria([dict(item) for item in impacts], tasks, index)
    updated, _notes = promote_used_helpers(rows, hunks, cross_task_impacts=impacts)
    verdict = scope_verdict_from_hunks(updated).scope_verdict
    fulfilment = dict(case.get("fulfilment_labels") or {})
    verdict, _override = apply_scope_fulfilment_consistency(verdict, fulfilment)
    roles = {item.hunk_id: item.role for item in updated}
    for row in cached_rows:
        hunk_id = str(row.get("hunk_id") or "")
        if id(row) not in consumed and hunk_id and hunk_id not in roles:
            roles[hunk_id] = str(row.get("role") or "")
    return {
        "scope_verdict": verdict,
        "hunk_roles": dict(sorted(roles.items())),
        "fulfilment_labels": dict(sorted(fulfilment.items())),
        "cross_task_findings": cross_task_findings(
            publish_cross_task_impacts(impacts, _replay_locations(case))
        ),
    }


def replay_all() -> dict[str, Any]:
    return {case["id"]: replay_case(case) for case in load_inputs()}

"""Cross-task impact: deterministic rules, links, and vetoes."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.change_intelligence.analysis.cross_task_cases import case_covered, criterion_cases
from app.change_intelligence.analysis.cross_task_cases import extra_listed_values
from app.change_intelligence.analysis.cross_task_conflict import (
    PullPatch,
    merge_file_conflict,
    patch_conflicts,
    ranges_touch,
    semantic_conflicts,
)
from app.change_intelligence.analysis.cross_task_facts import (
    behaviour_facts,
    bodies_match_after_rename,
    pair_renames,
)
from app.change_intelligence.analysis.cross_task_impact import (
    CodeMap,
    _apply_rules,
    _overlaps,
    assess_cross_task_impact,
    clear_cross_task_cache,
)
from app.change_intelligence.analysis.cross_task_status import normalise_status, status_sets
from app.change_intelligence.providers.task_links import (
    parse_pull_request_refs,
    repository_id_from_text,
    task_ids_from_pull_request_text,
)
from app.change_intelligence.schemas.context import TaskContext


def _task(**overrides: object) -> TaskContext:
    values = {
        "task_id": "team2:task:export-items",
        "project_id": "monday:board:1",
        "title": "Export items",
        "status": "To Do",
        "description": "Export the item list.",
        "acceptance_criteria": ["Export writes a header row."],
        "repository_ids": ["github:repository:acme/app"],
    }
    values.update(overrides)
    return TaskContext(**values)  # type: ignore[arg-type]


def test_status_normalisation_uses_configured_vocabularies() -> None:
    done, progress = status_sets("Done,Completed,Closed", "Working on it,In Progress,In Review")
    assert normalise_status("completed", done=done, in_progress=progress) == "done"
    assert normalise_status("In Review", done=done, in_progress=progress) == "in_progress"
    assert normalise_status("To Do", done=done, in_progress=progress) == "to_do"
    assert normalise_status("Blocked", done=done, in_progress=progress) == "to_do"


def test_pull_request_link_parsing() -> None:
    text = (
        "Linked pull requests (Acme/App)\n"
        "PR #4\n"
        "https://github.com/acme/app/pull/7\n"
        "acme/app#9"
    )
    assert parse_pull_request_refs(text) == ["acme/app#7", "acme/app#9", "acme/app#4"]
    assert repository_id_from_text("Acme/App") == "github:repository:acme/app"
    assert task_ids_from_pull_request_text("Title\nTask: team2:task:export-items\n") == [
        "team2:task:export-items"
    ]


def test_rename_pairing_requires_equal_body_after_substitution() -> None:
    old = "def sla_deadline(item):\n    return item.opened + HOURS\n"
    new = "def compute_sla_deadline(item):\n    return item.opened + HOURS\n"
    assert bodies_match_after_rename(old, new)
    assert not bodies_match_after_rename(old, new + "    return None\n")
    pairs = pair_renames(
        [("mod.py", "sla_deadline", old)],
        [("mod.py", "compute_sla_deadline", new)],
    )
    assert len(pairs) == 1
    assert pairs[0].old_name == "sla_deadline"
    assert pairs[0].new_name == "compute_sla_deadline"


def test_behaviour_facts_detect_new_call_raise_and_normalisation() -> None:
    base = "def create_item(tags):\n    return tags\n"
    head = (
        "def create_item(tags):\n"
        "    cleaned = [tag.lower() for tag in tags]\n"
        "    if len(cleaned) > 10:\n"
        "        raise InvalidItemError('too many')\n"
        "    return cleaned\n"
    )
    facts = behaviour_facts("items.py", "create_item", base, head)
    assert "lower" in facts.new_normalisation or any(call.endswith("lower") for call in facts.new_calls)
    assert "InvalidItemError" in facts.new_raises
    assert facts.return_changed


def test_shortlist_uses_overlap_and_ignores_unrelated_files() -> None:
    reach = {
        "files": {"export.py"},
        "symbols": [{"path": "export.py", "name": "export_items", "kind": "added"}],
        "renames": [],
        "callers": [],
        "side_hunks": [{"path": "export.py", "role": "unrelated"}],
    }
    mapped = CodeMap(files={"export.py"}, symbols={"export_items"}, inferred=True)
    other = CodeMap(files={"survey.py"}, symbols={"send_survey"}, inferred=True)
    task = _task()
    assert _overlaps(reach, mapped, task)
    assert not _overlaps(reach, other, _task(task_id="team2:task:survey", title="Send survey", acceptance_criteria=["Send a survey."], description="Survey."))


def test_veto_lowers_finding_without_verbatim_evidence_or_criterion() -> None:
    task = _task()
    reach = {
        "changed_lines": ["def export_items():"],
        "files": {"export.py"},
        "symbols": [],
        "renames": [],
        "callers": [],
        "side_hunks": [],
    }
    missing_line = _apply_rules(
        task,
        {
            "impact_type": "implements_other_task",
            "affected_criteria": ["Export writes a header row."],
            "evidence_lines": ["not a changed line"],
            "reason": "adds export",
        },
        status="to_do",
        repository="acme/app",
        reach=reach,
        code=CodeMap(),
        links=[],
    )
    assert missing_line["impact_type"] == "no_impact"

    missing_criterion = _apply_rules(
        task,
        {
            "impact_type": "behaviour_change",
            "affected_criteria": ["some other sentence"],
            "evidence_lines": ["def export_items():"],
            "criterion_expects": "header",
            "pr_does_differently": "no header",
            "reason": "changes export",
        },
        status="to_do",
        repository="acme/app",
        reach=reach,
        code=CodeMap(),
        links=[],
    )
    assert missing_criterion["impact_type"] == "possibly_impacted"

    kept = _apply_rules(
        task,
        {
            "impact_type": "implements_other_task",
            "criteria": [
                {
                    "criterion": "Export writes a header row.",
                    "evidence_lines": ["def export_items():"],
                    "how_affected": "The new function writes the export.",
                    "cases": [],
                }
            ],
            "reason": "adds the export",
        },
        status="to_do",
        repository="acme/app",
        reach=reach,
        code=CodeMap(),
        links=[],
    )
    assert kept["impact_type"] == "implements_other_task"
    assert kept["evidence"] == ["def export_items():"]

    added_only = _apply_rules(
        task,
        {
            "impact_type": "possibly_impacted",
            "affected_criteria": ["Export writes a header row."],
            "evidence_lines": ["from lib import helper"],
            "reason": "new code calls helper",
        },
        status="to_do",
        repository="acme/app",
        reach={
            "changed_lines": ["from lib import helper"],
            "added_lines": ["from lib import helper"],
            "files": {"new.py"},
            "symbols": [{"name": "run", "kind": "added"}],
            "renames": [],
            "callers": [],
            "side_hunks": [],
        },
        code=CodeMap(),
        links=[],
    )
    assert added_only["impact_type"] == "no_impact"


def test_regression_and_conflict_rules() -> None:
    task = _task(status="Done")
    reach = {
        "changed_lines": ["def export_items():"],
        "files": {"export.py"},
        "symbols": [{"name": "export_items"}],
        "renames": [],
        "callers": [],
        "side_hunks": [],
    }
    regression = _apply_rules(
        task,
        {
            "impact_type": "no_impact",
            "criteria": [
                {
                    "criterion": "Export writes a header row.",
                    "evidence_lines": ["def export_items():"],
                    "how_affected": "The delivered export function changed.",
                    "cases": [],
                }
            ],
            "reason": "",
        },
        status="done",
        repository="acme/app",
        reach=reach,
        code=CodeMap(delivered_files={"export.py"}, delivered_symbols={"export_items"}),
        links=[{"repository": "acme/app", "number": 3, "state": "merged"}],
    )
    assert regression["impact_type"] == "regression_risk"

    conflict = _apply_rules(
        _task(status="Working on it"),
        {
            "impact_type": "no_impact",
            "criteria": [],
            "reason": "",
        },
        status="in_progress",
        repository="acme/app",
        reach=reach,
        code=CodeMap(open_files={"export.py"}, open_symbols={"export.py"}),
        links=[{"repository": "acme/app", "number": 8, "state": "open"}],
        conflicts=[],
    )
    assert conflict["impact_type"] == "no_impact"

    real = _apply_rules(
        _task(status="Working on it"),
        {"impact_type": "no_impact", "criteria": [], "reason": ""},
        status="in_progress",
        repository="acme/app",
        reach=reach,
        code=CodeMap(open_files={"export.py"}),
        links=[{"repository": "acme/app", "number": 8, "state": "open"}],
        conflicts=[
            __import__(
                "app.change_intelligence.analysis.cross_task_conflict",
                fromlist=["ConflictFact"],
            ).ConflictFact(
                kind="same_symbol",
                path="export.py",
                detail="Both pull requests edit export_items.",
                evidence=("export_items",),
            )
        ],
    )
    assert real["impact_type"] == "conflict_risk"


def test_criterion_without_its_own_evidence_is_dropped() -> None:
    task = _task(
        acceptance_criteria=[
            "Lists items.",
            "Uses the existing calculation.",
        ]
    )
    row = _apply_rules(
        task,
        {
            "impact_type": "possibly_impacted",
            "criteria": [
                {
                    "criterion": "Lists items.",
                    "evidence_lines": [],
                    "how_affected": "mentions the same area",
                    "cases": [],
                },
                {
                    "criterion": "Uses the existing calculation.",
                    "evidence_lines": ["def export_items():"],
                    "how_affected": "The calculation this criterion requires was renamed.",
                    "cases": [],
                },
            ],
            "reason": "rename",
        },
        status="to_do",
        repository="acme/app",
        reach={
            "changed_lines": ["def export_items():"],
            "added_lines": [],
            "files": {"export.py"},
            "symbols": [{"name": "export_items", "kind": "modified"}],
            "renames": [],
            "callers": [],
            "side_hunks": [],
        },
        code=CodeMap(),
        links=[],
    )
    assert row["affected_criteria"] == ["Uses the existing calculation."]


def test_listed_cases_make_delivery_partial_when_a_name_differs() -> None:
    criterion = "Header row: id, title, team, assignee."
    assert criterion_cases(criterion) == ["id", "title", "team", "assignee"]
    lines = ['    "id",', '    "title",', '    "team_id",', '    "assignee_id",', '    "created_at",', '    "tags",']
    assert case_covered("id", lines)
    assert not case_covered("team", lines)
    assert not case_covered("team", ['def make(store, clock, org, priority, team=None):'])
    assert "team_id" in extra_listed_values(["id", "title", "team", "assignee", "created_at"], lines)
    assert "tags" in extra_listed_values(["id", "title", "team", "assignee", "created_at"], lines)
    task = _task(acceptance_criteria=[criterion])
    row = _apply_rules(
        task,
        {
            "impact_type": "implements_other_task",
            "criteria": [
                {
                    "criterion": criterion,
                    "evidence_lines": ['    "team_id",'],
                    "how_affected": "The header uses different names.",
                    "cases": [],
                }
            ],
            "reason": "adds the export",
        },
        status="to_do",
        repository="acme/app",
        reach={
            "changed_lines": lines,
            "added_lines": lines,
            "files": {"export.py"},
            "symbols": [{"name": "export_items", "kind": "added"}],
            "renames": [],
            "callers": [],
            "side_hunks": [],
        },
        code=CodeMap(),
        links=[],
    )
    assert row["impact_type"] == "implements_other_task"
    assert row["delivery"] == "partially"
    assert "Largely" in row["reason"] or row["criteria"][0]["delivery"] == "partially"


def test_distant_hunks_in_one_file_are_not_a_conflict() -> None:
    left = PullPatch("reports.py", "@@ -10,2 +10,3 @@\n def first():\n+    return 1\n")
    right = PullPatch("reports.py", "@@ -80,2 +90,3 @@\n def last():\n+    return 2\n")
    assert patch_conflicts([left], [right]) == []
    near = PullPatch("reports.py", "@@ -12,2 +13,3 @@\n def first():\n+    return 3\n")
    assert ranges_touch([(10, 11)], [(12, 13)])
    assert patch_conflicts([left], [near])
    facts = semantic_conflicts(
        removed_or_renamed={"old_name"},
        other_text="value = old_name(item)",
        other_removed_or_renamed=set(),
        current_text="",
        path="mod.py",
    )
    assert facts and facts[0].kind == "semantic"
    base = "def first():\n    return 1\n\ndef last():\n    return 2\n"
    left = "def first():\n    return 1\n\ndef middle():\n    return 3\n\ndef last():\n    return 2\n"
    right = base + "\ndef tail():\n    return 4\n"
    assert merge_file_conflict(base, left, right) is False
    clash_left = "def first():\n    return 8\n\ndef last():\n    return 2\n"
    clash_right = "def first():\n    return 9\n\ndef last():\n    return 2\n"
    assert merge_file_conflict(base, clash_left, clash_right) is True


def test_modified_symbol_facts_raise_behaviour_change_when_criteria_match() -> None:
    task = _task(
        task_id="team2:task:import-items",
        title="Import items",
        description="Imported labels stay exactly as written.",
        acceptance_criteria=["Every label is kept exactly as written."],
    )
    row = _apply_rules(
        task,
        {
            "impact_type": "possibly_impacted",
            "affected_criteria": [],
            "evidence_lines": [],
            "reason": "validation was added",
        },
        status="to_do",
        repository="acme/app",
        reach={
            "changed_lines": ["    tags = validate_labels(tags)"],
            "added_lines": [],
            "files": {"items.py"},
            "symbols": [{"name": "create_item", "kind": "modified", "path": "items.py"}],
            "renames": [],
            "facts": ["create_item adds calls: validate_labels"],
            "fact_records": [
                {
                    "path": "items.py",
                    "symbol": "create_item",
                    "lines": ["create_item adds calls: validate_labels"],
                    "calls": ["validate_labels"],
                }
            ],
            "side_hunks": [],
        },
        code=CodeMap(files={"items.py"}, symbols={"create_item"}, inferred=False),
        links=[],
    )
    assert row["impact_type"] == "behaviour_change"
    assert row["affected_criteria"] == ["Every label is kept exactly as written."]
    assert row["evidence"] == ["    tags = validate_labels(tags)"]


@pytest.mark.asyncio
async def test_duplicate_task_id_and_other_repository_are_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    clear_cross_task_cache()
    monkeypatch.setenv("CROSS_TASK_IMPACT_ENABLED", "true")
    from app.core.config import get_settings

    get_settings.cache_clear()

    class _Snap:
        async def list_paths(self, request):  # noqa: ANN001
            return SimpleNamespace(paths=[])

        async def get_snapshot(self, request):  # noqa: ANN001
            return SimpleNamespace(files=[])

    tasks = [
        _task(task_id="team2:task:primary", title="Primary", repository_ids=["github:repository:acme/app"]),
        _task(task_id="team2:task:dup", title="One"),
        _task(task_id="team2:task:dup", title="Two"),
        _task(
            task_id="team2:task:elsewhere",
            title="Elsewhere",
            repository_ids=["github:repository:acme/other"],
        ),
    ]
    summary = SimpleNamespace(file_changes=[], symbol_changes=[])
    result = await assess_cross_task_impact(
        repository_id="github:repository:acme/app",
        repository_full_name="acme/app",
        pull_request_number=1,
        base_revision="a",
        head_revision="b",
        primary_task_id="team2:task:primary",
        tasks=tasks,
        change_summary=summary,
        findings=[],
        hunk_attributions=[],
        snapshot=_Snap(),
        github=None,
        llm=None,
        base_content={},
        head_content={},
    )
    assert any("appears 2 times" in note for note in result["cross_task_notes"])
    by_id = {row["task_id"]: row for row in result["cross_task_impacts"]}
    assert "team2:task:dup" not in by_id
    assert by_id["team2:task:elsewhere"]["impact_type"] == "no_impact"
    assert by_id["team2:task:elsewhere"]["reason"] == "different repository"
    get_settings.cache_clear()

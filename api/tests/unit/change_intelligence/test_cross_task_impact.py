"""Cross-task impact: deterministic rules, links, and vetoes."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.change_intelligence.analysis.cross_task_cases import case_covered, criterion_cases
from app.change_intelligence.analysis.cross_task_cases import extra_listed_values
from app.change_intelligence.analysis.cross_task_conflict import (
    ConflictFact,
    PullPatch,
    conflict_severity,
    merge_file_conflict,
    patch_conflicts,
    ranges_touch,
    semantic_conflicts,
)
from app.change_intelligence.analysis.cross_task_impact import (
    _relabel_hunks_that_implement_another_task,
    _type_change_impact,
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
from app.change_intelligence.schemas.semantic_scope import ScopeDecisionRecord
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
    assert any("every loaded board" in note for note in result["cross_task_notes"])
    get_settings.cache_clear()


def test_body_edits_in_the_same_function_are_a_same_symbol_conflict() -> None:
    left = PullPatch(
        "requests.py",
        "@@ -10,3 +10,5 @@ def submit_request(store, request):\n"
        "     store.save(request)\n"
        "+    if request.flag:\n"
        "+        return None\n",
    )
    right = PullPatch(
        "requests.py",
        "@@ -10,3 +10,5 @@ def submit_request(store, request):\n"
        "     store.save(request)\n"
        "+    if request.other:\n"
        "+        return None\n",
    )
    facts = patch_conflicts([left], [right])
    same = [fact for fact in facts if fact.kind == "same_symbol"]
    assert any("submit_request" in fact.detail for fact in same)
    assert any("submit_request" in fact.evidence for fact in same)
    assert conflict_severity(same) == "low"


def test_class_field_edits_are_not_the_same_function() -> None:
    left = PullPatch(
        "models.py",
        "@@ -4,3 +4,4 @@ class LeaveRequest:\n"
        "-    working_days: int\n"
        "+    working_days: float\n"
        "+    half_day: str | None = None\n",
    )
    right = PullPatch(
        "models.py",
        "@@ -6,2 +6,3 @@ class LeaveRequest:\n"
        "     status: str\n"
        "+    certificate_ref: str | None = None\n",
    )
    facts = [fact for fact in patch_conflicts([left], [right]) if fact.kind == "same_symbol"]
    assert facts == []


def test_inserting_a_new_function_does_not_edit_the_function_above_it() -> None:
    inserted = PullPatch(
        "reports.py",
        "@@ -4,2 +4,5 @@ def first():\n"
        "     return 1\n"
        "+\n"
        "+def second():\n"
        "+    return 2\n",
    )
    other = PullPatch(
        "reports.py",
        "@@ -4,2 +4,3 @@ def first():\n"
        "     return 1\n"
        "+    return 3\n",
    )
    facts = [fact for fact in patch_conflicts([inserted], [other]) if fact.kind == "same_symbol"]
    assert facts == []


def test_conflict_severity_is_high_for_textual_and_semantic_facts() -> None:
    textual = ConflictFact("textual", "a.py", "merge conflict", ("x",))
    semantic = ConflictFact("semantic", "a.py", "name still used", ("old",))
    same = ConflictFact("same_symbol", "a.py", "Both pull requests edit submit_request.", ("submit_request",))
    assert conflict_severity([textual]) == "high"
    assert conflict_severity([semantic]) == "high"
    assert conflict_severity([same]) == "low"
    assert conflict_severity([same, textual]) == "high"


def test_annotation_comma_is_not_a_type_change() -> None:
    task = _task(
        task_id="team3:task:statement",
        acceptance_criteria=["The statement shows used days."],
        description="Show the balance statement.",
    )
    unchanged = _type_change_impact(
        task,
        {
            "changed_lines": ["    store: LeaveStore,", "    store: LeaveStore"],
            "removed_lines": [],
            "added_lines_changed": ["    store: LeaveStore,", "    store: LeaveStore"],
            "files": {"models.py"},
        },
        CodeMap(files={"models.py"}),
    )
    changed = _type_change_impact(
        task,
        {
            "changed_lines": ["    working_days: int", "    working_days: float"],
            "removed_lines": ["    working_days: int"],
            "added_lines_changed": ["    working_days: float"],
            "files": {"models.py"},
        },
        CodeMap(files={"models.py"}),
    )
    assert unchanged is None
    assert changed is not None
    assert "working_days" in changed["reason"]


def test_cited_line_matches_changed_line_despite_indent() -> None:
    from app.change_intelligence.analysis.cross_task_impact import _canonical_changed_line

    allowed = {'        "available": entitlement + carried - used,'}
    assert (
        _canonical_changed_line('"available": entitlement + carried - used,', allowed)
        == '        "available": entitlement + carried - used,'
    )


def test_missing_behaviour_makes_other_task_delivery_partial() -> None:
    criteria = [
        "The statement shows entitlement, used, pending and available.",
        "Carried-forward days are listed separately.",
        "Approved annual requests are listed.",
        "Available equals entitlement plus carried-forward minus used minus pending.",
    ]
    task = _task(acceptance_criteria=criteria)
    lines = [
        "def balance_statement(store, employee_id):",
        "    return entitlement, used, available",
    ]
    row = _apply_rules(
        task,
        {
            "impact_type": "implements_other_task",
            "reason": "Fully implemented, but pending days are missing.",
            "criteria": [
                {
                    "criterion": criteria[0],
                    "evidence_lines": [lines[1]],
                    "how_affected": "The statement is shown, and pending days are missing.",
                    "missing_behaviour": ["pending days"],
                    "cases": [],
                },
                {
                    "criterion": criteria[1],
                    "evidence_lines": [lines[1]],
                    "how_affected": "Carried-forward days are listed separately.",
                    "cases": [],
                },
                {
                    "criterion": criteria[2],
                    "evidence_lines": [lines[1]],
                    "how_affected": "Approved annual requests are listed.",
                    "cases": [],
                },
                {
                    "criterion": criteria[3],
                    "evidence_lines": [lines[1]],
                    "how_affected": "Available is computed, and pending days are missing.",
                    "missing_behaviour": ["pending days"],
                    "cases": [],
                },
            ],
        },
        status="to_do",
        repository="acme/app",
        reach={
            "changed_lines": lines,
            "added_lines": lines,
            "files": {"balances.py"},
            "symbols": [{"name": "balance_statement", "kind": "added"}],
            "renames": [],
            "callers": [],
            "side_hunks": [],
        },
        code=CodeMap(),
        links=[],
    )
    assert row["impact_type"] == "implements_other_task"
    assert row["delivery"] == "partially"
    by_criterion = {item["criterion"]: item for item in row["criteria"]}
    assert by_criterion[criteria[0]]["delivery"] == "partially"
    assert "pending days" in by_criterion[criteria[0]]["missing_parts"]
    assert by_criterion[criteria[1]]["delivery"] == "fully"
    assert by_criterion[criteria[2]]["delivery"] == "fully"
    assert by_criterion[criteria[3]]["delivery"] == "partially"


def test_summary_missing_phrase_does_not_uncover_a_covered_criterion() -> None:
    criteria = [
        "The statement shows the employee's entitlement, used days, pending days and available days.",
        "Carried-forward days are shown separately from the base entitlement.",
        "The statement lists each approved annual leave request with its dates and number of days.",
        "Available days equal entitlement plus carried-forward days minus used days minus pending days.",
    ]
    task = _task(acceptance_criteria=criteria)
    lines = [
        '        "entitlement": entitlement,',
        '        "carried_forward": carried,',
        '        "used": used,',
        '        "approved_requests": [',
        '        "available": entitlement + carried - used,',
    ]
    row = _apply_rules(
        task,
        {
            "impact_type": "implements_other_task",
            "reason": (
                "The PR delivers most of the leave balance statement functionality, "
                "but omits pending days from the statement and available days calculation, "
                "making the implementation partial for two criteria."
            ),
            "criteria": [
                {
                    "criterion": criteria[0],
                    "evidence_lines": [lines[0], lines[2], lines[4]],
                    "how_affected": "Pending days are not shown in the statement.",
                    "missing_behaviour": ["pending days"],
                    "cases": [
                        {"case": "Shows pending days", "covered": False, "evidence_line": ""},
                    ],
                },
                {
                    "criterion": criteria[1],
                    "evidence_lines": [lines[1]],
                    "how_affected": "Carried-forward days are shown separately.",
                    "missing_behaviour": [],
                    "cases": [],
                },
                {
                    "criterion": criteria[2],
                    "evidence_lines": [lines[3]],
                    "how_affected": "Approved annual leave requests are listed with dates and days.",
                    "missing_behaviour": [],
                    "cases": [],
                },
                {
                    "criterion": criteria[3],
                    "evidence_lines": [lines[4]],
                    "how_affected": "Pending days are not subtracted from available days.",
                    "missing_behaviour": ["pending days"],
                    "cases": [],
                },
            ],
        },
        status="to_do",
        repository="acme/app",
        reach={
            "changed_lines": lines,
            "added_lines": lines,
            "files": {"balances.py"},
            "symbols": [{"name": "balance_statement", "kind": "added"}],
            "renames": [],
            "callers": [],
            "side_hunks": [],
        },
        code=CodeMap(),
        links=[],
    )
    by_criterion = {item["criterion"]: item for item in row["criteria"]}
    assert row["delivery"] == "partially"
    assert by_criterion[criteria[0]]["delivery"] == "partially"
    assert by_criterion[criteria[1]]["delivery"] == "fully"
    assert by_criterion[criteria[2]]["delivery"] == "fully"
    assert by_criterion[criteria[3]]["delivery"] == "partially"


def test_supports_hunk_that_implements_another_task_lowers_scope() -> None:
    decision = ScopeDecisionRecord(
        scope_verdict="in_scope",
        hunk_attributions=[
            {
                "hunk_id": "balances.py#1",
                "path": "balances.py",
                "role": "implements",
                "serves_criteria": ["Carry unused days forward."],
                "evidence_lines": ["def carry_forward(store):"],
                "path_kind": "source",
                "enclosing_symbol": "carry_forward",
            },
            {
                "hunk_id": "balances.py#2",
                "path": "balances.py",
                "role": "supports",
                "serves_criteria": ["Carry unused days forward."],
                "evidence_lines": ["def balance_statement(store):"],
                "path_kind": "source",
                "enclosing_symbol": "balance_statement",
            },
        ],
        cross_task_impacts=[
            {
                "task_id": "team3:task:statement",
                "impact_type": "implements_other_task",
                "evidence": ["def balance_statement(store):"],
                "criteria": [],
            }
        ],
    )
    updated, lowered = _relabel_hunks_that_implement_another_task(
        decision, scope=SimpleNamespace(evidence_spine=None), allowed_paths=None
    )
    assert lowered
    assert updated.scope_verdict == "partially_in_scope"
    roles = {item["hunk_id"]: item["role"] for item in updated.hunk_attributions}
    assert roles["balances.py#2"] == "unrelated"
    assert roles["balances.py#1"] == "implements"
    assert updated.attribution_normalisations[-1]["reason"] == "hunk implements another task"


def test_implements_hunk_is_not_relabelled_when_it_also_serves_another_task() -> None:
    decision = ScopeDecisionRecord(
        scope_verdict="in_scope",
        hunk_attributions=[
            {
                "hunk_id": "balances.py#1",
                "path": "balances.py",
                "role": "implements",
                "serves_criteria": ["Carry unused days forward."],
                "evidence_lines": ["def carry_forward(store):"],
                "path_kind": "source",
            }
        ],
        cross_task_impacts=[
            {
                "impact_type": "implements_other_task",
                "evidence": ["def carry_forward(store):"],
            }
        ],
    )
    updated, lowered = _relabel_hunks_that_implement_another_task(
        decision, scope=SimpleNamespace(evidence_spine=None), allowed_paths=None
    )
    assert not lowered
    assert updated.scope_verdict == "in_scope"
    assert updated.hunk_attributions[0]["role"] == "implements"


_BALANCE_SOURCES = {
    "leave/models.py": """class LeaveRequest:
    working_days: float
    half_day: str | None = None
    start_date: date
""",
    "leave/balances.py": """
class AnnualBalance:
    entitlement: int
    used: float
    pending: float

    @property
    def available(self) -> float:
        return self.entitlement - self.used - self.pending


def annual_balance(store, employee_id):
    used = 0
    pending = 0
    for request in store.requests_for_employee(employee_id):
        if request.status is RequestStatus.APPROVED:
            used += request.working_days
        elif request.status is RequestStatus.PENDING:
            pending += request.working_days
    return AnnualBalance(entitlement=employee.annual_entitlement, used=used, pending=pending)
""",
    "leave/half_day.py": """
def submit_half_day_request(store, employee_id):
    request = LeaveRequest(working_days=0.5, half_day="am")
    return store.add_request(request)
""",
    "leave/store.py": """
class LeaveStore:
    def add_request(self, request):
        self._requests[request.id] = request
        return request

    def requests_for_employee(self, employee_id):
        return list(self._requests.values())
""",
}
_BALANCE_PATCHES = {
    "leave/models.py": "@@ -2,1 +2,2 @@\n-    working_days: int\n+    working_days: float\n+    half_day: str | None = None\n",
    "leave/half_day.py": '@@ -0,0 +1,3 @@\n+def submit_half_day_request(store, employee_id):\n+    request = LeaveRequest(working_days=0.5, half_day="am")\n+    return store.add_request(request)\n',
}
_STATEMENT = [
    "The statement shows the employee's entitlement, used days, pending days and available days.",
    "Carried-forward days are shown separately from the base entitlement.",
    "The statement lists each approved annual leave request with its dates and number of days.",
    "Available days equal entitlement plus carried-forward days minus used days minus pending days.",
]


def _balance_index():
    from app.change_intelligence.analysis.cross_task_criteria import (
        build_dependency_index,
    )

    return build_dependency_index(_BALANCE_SOURCES, _BALANCE_PATCHES)


def test_criterion_values_derived_from_changed_field_are_kept() -> None:
    from app.change_intelligence.analysis.cross_task_criteria import (
        refine_cross_task_criteria,
    )

    index = _balance_index()
    assert index.depends("working_days")
    assert index.depends("used")
    assert not index.depends("entitlement")
    rows = refine_cross_task_criteria(
        [
            {
                "task_id": "team3:task:leave-balance-statement",
                "impact_type": "possibly_impacted",
                "affected_criteria": [_STATEMENT[0], _STATEMENT[1]],
                "evidence": ["    working_days: float"],
                "criteria": [],
                "reason": "The pull request changes the type of working_days, which this task reads.",
            }
        ],
        {"team3:task:leave-balance-statement": _STATEMENT},
        index,
    )
    assert rows[0]["affected_criteria"] == [_STATEMENT[0], _STATEMENT[2], _STATEMENT[3]]
    for item in rows[0]["criteria"]:
        assert item["affected_value"]
        assert item["derived_from"] == "working_days"
        assert (
            item["affected_value"].casefold() in item["criterion"].casefold()
            or item["affected_value"] in item["criterion"]
        )


def test_judge_value_independent_of_changed_symbols_is_dropped() -> None:
    from app.change_intelligence.analysis.cross_task_criteria import (
        refine_cross_task_criteria,
    )

    index = _balance_index()
    rows = refine_cross_task_criteria(
        [
            {
                "task_id": "team3:task:leave-balance-statement",
                "impact_type": "possibly_impacted",
                "affected_criteria": [_STATEMENT[1]],
                "evidence": ["    working_days: float"],
                "criteria": [
                    {
                        "criterion": _STATEMENT[1],
                        "affected_value": "Carried-forward days",
                        "derived_from": "working_days",
                    }
                ],
            }
        ],
        {"team3:task:leave-balance-statement": _STATEMENT},
        index,
    )
    assert _STATEMENT[1] not in rows[0]["affected_criteria"]


def test_cross_task_judge_returns_task_level_output() -> None:
    import json

    from app.change_intelligence.analysis.cross_task_impact import _SYSTEM, _parse_reply

    assert "Judge each task as a whole" in _SYSTEM
    assert "affected_value" not in _SYSTEM
    assert "List a criterion only when" not in _SYSTEM
    assert "evidence_lines must be copied verbatim" in _SYSTEM
    task = _task(
        task_id="team3:task:leave-balance-statement", acceptance_criteria=_STATEMENT
    )
    parsed = _parse_reply(
        json.dumps(
            {
                "tasks": [
                    {
                        "task_id": task.task_id,
                        "impact_type": "possibly_impacted",
                        "evidence_lines": ["    working_days: float"],
                        "reason": "The statement reads working_days.",
                        "delivery": "",
                        "missing": "",
                    }
                ]
            }
        ),
        [task],
    )
    row = parsed[task.task_id]
    assert row["task_level"] is True
    assert row["evidence_lines"] == ["    working_days: float"]
    assert row["criteria"] == []

    reach = {
        "changed_lines": ["    working_days: float"],
        "files": {"leave/models.py"},
        "symbols": [{"name": "working_days", "kind": "modified"}],
        "renames": [],
        "callers": [],
        "side_hunks": [],
        "facts": [],
    }
    kept = _apply_rules(
        task,
        row,
        status="to_do",
        repository="acme/app",
        reach=reach,
        code=CodeMap(),
        links=[],
    )
    assert kept["impact_type"] == "possibly_impacted"
    assert kept["evidence"] == ["    working_days: float"]

    vetoed = _apply_rules(
        task,
        {**row, "evidence_lines": ["not a changed line"]},
        status="to_do",
        repository="acme/app",
        reach=reach,
        code=CodeMap(),
        links=[],
    )
    assert vetoed["impact_type"] == "no_impact"


def test_published_cross_task_record_is_task_level() -> None:
    from app.change_intelligence.analysis.cross_task_impact import (
        line_locations_from_sources,
        publish_cross_task_impacts,
    )

    base = "class LeaveRequest:\n    working_days: int\n"
    head = "class LeaveRequest:\n    working_days: float\n"
    locations = line_locations_from_sources([("leave/models.py", base, head)])
    published = publish_cross_task_impacts(
        [
            {
                "task_id": "team3:task:leave-balance-statement",
                "title": "Leave Balance Statement",
                "status": "To Do",
                "repository": "acme/leave",
                "impact_type": "possibly_impacted",
                "affected_criteria": ["The statement shows used days."],
                "criteria": [{"criterion": "The statement shows used days."}],
                "evidence": ["    working_days: float"],
                "reason": "The statement reads working_days.",
                "confidence": "medium",
                "delivery": None,
                "severity": None,
            },
            {
                "task_id": "team3:task:overlap",
                "title": "Overlap",
                "status": "In Progress",
                "repository": "acme/leave",
                "impact_type": "conflict_risk",
                "affected_criteria": ["Overlap is rejected."],
                "evidence": ["    working_days: float"],
                "reason": "Both pull requests edit working_days.",
                "confidence": "high",
                "delivery": None,
                "severity": "low",
            },
            {
                "task_id": "team3:task:statement",
                "title": "Statement",
                "status": "To Do",
                "repository": "acme/leave",
                "impact_type": "implements_other_task",
                "affected_criteria": ["The statement shows pending days."],
                "criteria": [
                    {
                        "criterion": "The statement shows pending days.",
                        "delivery": "partially",
                        "missing_parts": ["pending days"],
                        "cases": [{"case": "pending days", "covered": False}],
                    }
                ],
                "evidence": ["    working_days: float"],
                "reason": "Partially implemented: The statement shows pending days.: pending days. The PR builds the statement.",
                "task_reason": "The PR builds the statement.",
                "confidence": "medium",
                "delivery": "partially",
                "severity": None,
            },
        ],
        locations,
    )
    for row in published:
        assert "affected_criteria" not in row
        assert "criteria" not in row
        assert row["evidence"] == [
            {
                "file": "leave/models.py",
                "symbol": "working_days",
                "line": "    working_days: float",
                "line_number": 2,
            }
        ]
    assert published[0]["reason"] == "The statement reads working_days."
    assert published[0]["severity"] is None
    assert published[1]["severity"] == "low"
    assert published[2]["delivery"] == "partially"
    assert published[2]["missing"] == "pending days not included"
    assert published[2]["reason"] == "The PR builds the statement."

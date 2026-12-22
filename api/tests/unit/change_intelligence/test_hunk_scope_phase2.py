"""Phase 2 hunk inventory, attribution validation, and scope verdict tests.

Parser cases use small inline diffs. They do not load pull-request fixtures.
"""

from __future__ import annotations

from app.change_intelligence.analysis.hunk_inventory import parse_file_hunks, path_kind
from app.change_intelligence.analysis.hunk_scope_verdict import (
    HunkAttribution,
    path_is_allowed,
    scope_verdict_from_hunks,
)
from app.change_intelligence.analysis.scope_attribution_judge import (
    validate_attribution_payload,
)
from app.change_intelligence.analysis.scope_judge_settings import load_scope_judge_settings


PYTHON_PATCH = """@@ -10,6 +10,9 @@ def reserve_item(member, item):
     if item is None:
         raise ValueError("missing")
+    if member.active_count >= 3:
+        raise ValueError("limit")
     member.active_count += 1
     return member
"""

PYTHON_SOURCE = "\n".join(
    [""] * 9
    + [
        "def reserve_item(member, item):",
        "    if item is None:",
        '        raise ValueError("missing")',
        "    if member.active_count >= 3:",
        '        raise ValueError("limit")',
        "    member.active_count += 1",
        "    return member",
    ]
)

TYPESCRIPT_PATCH = """@@ -1,4 +1,6 @@
 export function formatTitle(value: string): string {
+  if (!value) {
+    return "";
+  }
   return value.trim();
 }
"""

CONFIG_PATCH = """@@ -1,3 +1,4 @@
 name = "service"
+timeout = 30
 retries = 2
"""


def test_python_hunk_uses_ast_enclosing_function() -> None:
    hunks = parse_file_hunks("src/service.py", PYTHON_PATCH, head_source=PYTHON_SOURCE)
    assert len(hunks) == 1
    hunk = hunks[0]
    assert hunk.hunk_id == "src/service.py#1"
    assert hunk.enclosing_symbol == "reserve_item"
    assert hunk.added_lines == (
        "+    if member.active_count >= 3:",
        '+        raise ValueError("limit")',
    )
    assert hunk.path_kind == "source"


def test_read_only_display_does_not_serve_a_criterion_another_hunk_implements() -> None:
    from app.change_intelligence.analysis.hunk_inventory import parse_file_hunks
    from app.change_intelligence.analysis.hunk_scope_verdict import (
        HunkAttribution,
        veto_read_only_display,
    )

    patch = (
        "@@ -1,1 +1,8 @@\n"
        " VALUE = 1\n"
        "+def write_total(item):\n"
        "+    item.total += 1\n"
        "+    return item.total\n"
        "+def show_total(item):\n"
        "+    return item.total\n"
    )
    hunks = parse_file_hunks("src/service.py", patch)
    rows = [
        HunkAttribution(
            hunk_id=hunks[0].hunk_id,
            path=hunks[0].path,
            role="implements",
            serves_criteria=("AC1",),
            what_it_does="updates the total",
            evidence_lines=hunks[0].added_lines,
            path_kind="source",
        ),
        HunkAttribution(
            hunk_id=hunks[1].hunk_id,
            path=hunks[1].path,
            role="implements",
            serves_criteria=("AC1",),
            what_it_does="returns the total",
            evidence_lines=hunks[1].added_lines,
            path_kind="source",
        ),
    ]
    updated, notes = veto_read_only_display(rows, hunks)
    assert updated[0].role == "implements"
    assert updated[1].role == "unrelated"
    assert notes[0]["reason"].startswith("hunk only reads")


def test_feature_function_with_private_helpers_is_in_scope() -> None:
    from app.change_intelligence.analysis.hunk_scope_verdict import (
        promote_used_helpers,
        veto_read_only_display,
    )

    source = (
        "LIMIT = 3\n"
        "def _cap(value):\n"
        "    return min(value, LIMIT)\n"
        "def apply_limit(value):\n"
        "    return _cap(value)\n"
    )
    patch = (
        "@@ -0,0 +1,5 @@\n"
        "+LIMIT = 3\n"
        "+def _cap(value):\n"
        "+    return min(value, LIMIT)\n"
        "+def apply_limit(value):\n"
        "+    return _cap(value)\n"
    )
    hunks = parse_file_hunks("src/limits.py", patch, head_source=source)
    rows = [
        HunkAttribution(
            hunk_id=hunks[0].hunk_id,
            path=hunks[0].path,
            role="unrelated",
            serves_criteria=(),
            what_it_does="defines the private cap helper",
            evidence_lines=hunks[0].added_lines,
            path_kind="source",
            enclosing_symbol=hunks[0].enclosing_symbol,
        ),
        HunkAttribution(
            hunk_id=hunks[1].hunk_id,
            path=hunks[1].path,
            role="implements",
            serves_criteria=("AC1",),
            what_it_does="applies the limit",
            evidence_lines=hunks[1].added_lines,
            path_kind="source",
            enclosing_symbol=hunks[1].enclosing_symbol,
        ),
    ]
    rows, _ = veto_read_only_display(rows, hunks)
    rows, notes = promote_used_helpers(rows, hunks)
    assert rows[0].role == "supports"
    assert rows[0].serves_criteria == ("AC1",)
    assert notes[0]["reason"] == "used by apply_limit"
    assert rows[1].role == "implements"
    assert scope_verdict_from_hunks(rows).scope_verdict == "in_scope"


def _helper_row(
    hunk,
    role: str,
    *,
    criteria: tuple[str, ...] = (),
    evidence_by_criterion: tuple[tuple[str, tuple[str, ...]], ...] = (),
) -> HunkAttribution:
    return HunkAttribution(
        hunk_id=hunk.hunk_id,
        path=hunk.path,
        role=role,
        serves_criteria=criteria,
        what_it_does="changed lines",
        evidence_lines=hunk.added_lines,
        path_kind=hunk.path_kind,
        enclosing_symbol=hunk.enclosing_symbol,
        evidence_by_criterion=evidence_by_criterion,
    )


def test_used_by_rule_never_changes_implements() -> None:
    from app.change_intelligence.analysis.hunk_scope_verdict import promote_used_helpers

    source = (
        "def _count(items):\n"
        "    return len(items)\n"
        "def borrow(items):\n"
        "    return _count(items)\n"
    )
    patch = (
        "@@ -0,0 +1,4 @@\n"
        "+def _count(items):\n"
        "+    return len(items)\n"
        "+def borrow(items):\n"
        "+    return _count(items)\n"
    )
    hunks = parse_file_hunks("src/loans.py", patch, head_source=source)
    rows = [
        _helper_row(hunks[0], "implements", criteria=("AC1",)),
        _helper_row(hunks[1], "implements", criteria=("AC1",)),
    ]
    updated, notes = promote_used_helpers(rows, hunks)
    assert [item.role for item in updated] == ["implements", "implements"]
    assert notes == []


def test_leave_pr6_notification_and_import_stay_unrelated() -> None:
    from app.change_intelligence.analysis.hunk_inventory import inventory_changed_files
    from app.change_intelligence.analysis.hunk_scope_verdict import promote_used_helpers

    notifications = (
        "def manager_submission_message(request):\n"
        "    return request.id\n"
    )
    requests = (
        "from leave.notifications import manager_submission_message\n"
        "\n"
        "def submit_request(request, certificate_ref):\n"
        "    certificate = (certificate_ref or '').strip() or None\n"
        "    if not certificate:\n"
        "        raise ValueError('certificate')\n"
        "    request.certificate_ref = certificate\n"
        "    request.manager_message = manager_submission_message(request)\n"
        "    return request\n"
    )
    hunks = inventory_changed_files(
        [
            (
                "leave/notifications.py",
                "@@ -0,0 +1,2 @@\n"
                "+def manager_submission_message(request):\n"
                "+    return request.id\n",
            ),
            (
                "leave/requests.py",
                "@@ -1,2 +1,3 @@\n"
                "+from leave.notifications import manager_submission_message\n"
                " \n"
                " def submit_request(request, certificate_ref):\n"
                "@@ -3,4 +4,6 @@ def submit_request(request, certificate_ref):\n"
                "     certificate = (certificate_ref or '').strip() or None\n"
                "+    if not certificate:\n"
                "+        raise ValueError('certificate')\n"
                "     request.certificate_ref = certificate\n"
                "     request.manager_message = manager_submission_message(request)\n",
            ),
        ],
        head_sources={
            "leave/notifications.py": notifications,
            "leave/requests.py": requests,
        },
    )
    by_path = {}
    for hunk in hunks:
        by_path.setdefault(hunk.path, []).append(hunk)
    notice = by_path["leave/notifications.py"][0]
    imported = next(hunk for hunk in by_path["leave/requests.py"] if any("import manager_submission_message" in line for line in hunk.added_lines))
    submit = next(hunk for hunk in by_path["leave/requests.py"] if any("raise ValueError" in line for line in hunk.added_lines))
    rows = [
        _helper_row(notice, "unrelated"),
        _helper_row(imported, "unrelated"),
        _helper_row(
            submit,
            "implements",
            criteria=("AC1",),
            evidence_by_criterion=(
                ("AC1", ("+    if not certificate:", "+        raise ValueError('certificate')")),
            ),
        ),
    ]
    impacts = [
        {
            "impact_type": "implements_other_task",
            "evidence": ["    request.manager_message = manager_submission_message(request)"],
            "criteria": [
                {
                    "evidence_lines": [
                        "    request.manager_message = manager_submission_message(request)"
                    ]
                }
            ],
        }
    ]
    updated, notes = promote_used_helpers(rows, hunks, cross_task_impacts=impacts)
    roles = {item.hunk_id: item.role for item in updated}
    assert roles[notice.hunk_id] == "unrelated"
    assert roles[imported.hunk_id] == "unrelated"
    assert roles[submit.hunk_id] == "implements"
    assert notes == []
    assert scope_verdict_from_hunks(updated).scope_verdict == "partially_in_scope"


def test_ticketing_pr4_import_does_not_make_export_a_helper() -> None:
    from app.change_intelligence.analysis.hunk_inventory import inventory_changed_files
    from app.change_intelligence.analysis.hunk_scope_verdict import (
        defined_symbols,
        promote_used_helpers,
    )

    escalation = (
        "from ticketing.models import Ticket\n"
        "\n"
        "def escalate_overdue_tickets(store):\n"
        "    ticket = store.get()\n"
        "    ticket.escalated_at = 1\n"
        "    return ticket\n"
    )
    export = (
        "from ticketing.models import Ticket\n"
        "\n"
        "def _format_time(ticket: Ticket) -> str:\n"
        "    return str(ticket.escalated_at)\n"
    )
    hunks = inventory_changed_files(
        [
            (
                "ticketing/escalation.py",
                "@@ -0,0 +1,6 @@\n"
                "+from ticketing.models import Ticket\n"
                "+\n"
                "+def escalate_overdue_tickets(store):\n"
                "+    ticket = store.get()\n"
                "+    ticket.escalated_at = 1\n"
                "+    return ticket\n",
            ),
            (
                "ticketing/export.py",
                "@@ -0,0 +1,4 @@\n"
                "+from ticketing.models import Ticket\n"
                "+\n"
                "+def _format_time(ticket: Ticket) -> str:\n"
                "+    return str(ticket.escalated_at)\n",
            ),
        ],
        head_sources={
            "ticketing/escalation.py": escalation,
            "ticketing/export.py": export,
        },
    )
    export_hunk = next(hunk for hunk in hunks if hunk.path == "ticketing/export.py")
    escalate = next(hunk for hunk in hunks if hunk.path == "ticketing/escalation.py")
    assert "Ticket" not in defined_symbols(export_hunk)
    rows = [
        _helper_row(escalate, "implements", criteria=("AC1",)),
        _helper_row(export_hunk, "unrelated"),
    ]
    updated, notes = promote_used_helpers(rows, hunks)
    assert updated[1].role == "unrelated"
    assert notes == []


def test_leave_pr1_constant_hunk_does_not_overlap_the_next_function() -> None:
    from app.change_intelligence.analysis.hunk_scope_verdict import defined_symbols, helper_users

    source = (
        "BLOCKING_STATUSES = ('pending', 'approved')\n"
        "\n"
        "def submit_request(store):\n"
        "    return find_overlapping_request(store)\n"
        "\n"
        "def find_overlapping_request(store):\n"
        "    return BLOCKING_STATUSES\n"
        "\n"
        "def approve(store):\n"
        "    return submit_request(store)\n"
    )
    patch = (
        "@@ -1,8 +1,11 @@\n"
        "+BLOCKING_STATUSES = ('pending', 'approved')\n"
        "+\n"
        " def submit_request(store):\n"
        "     return find_overlapping_request(store)\n"
        "@@ -7,3 +10,4 @@ def find_overlapping_request(store):\n"
        "     return BLOCKING_STATUSES\n"
        " \n"
        " def approve(store):\n"
        "+    return submit_request(store)\n"
    )
    hunks = parse_file_hunks("leave/requests.py", patch, head_source=source)
    constant = hunks[0]
    caller = hunks[1]
    assert "submit_request" in "\n".join(constant.body_lines)
    assert defined_symbols(constant) == {"BLOCKING_STATUSES"}
    rows = [
        _helper_row(constant, "unrelated"),
        _helper_row(caller, "implements", criteria=("AC1",)),
    ]
    users = helper_users(rows, hunks)
    assert constant.hunk_id not in users


def test_adjacent_added_functions_are_separate_hunks() -> None:
    patch = (
        "@@ -1,1 +1,5 @@\n"
        " VALUE = 1\n"
        "+def first():\n"
        "+    return 1\n"
        "+def second():\n"
        "+    return 2\n"
    )
    hunks = parse_file_hunks("src/service.py", patch)
    assert [hunk.enclosing_symbol for hunk in hunks] == ["first", "second"]
    assert hunks[0].hunk_id == "src/service.py#1"
    assert hunks[1].hunk_id == "src/service.py#2"
    assert any("def second" in line for line in hunks[1].added_lines)
    assert not any("def second" in line for line in hunks[0].added_lines)


def test_typescript_hunk_uses_nearest_definition() -> None:
    source = """export function formatTitle(value: string): string {
  if (!value) {
    return "";
  }
  return value.trim();
}
"""
    hunks = parse_file_hunks("web/format.ts", TYPESCRIPT_PATCH, head_source=source)
    assert len(hunks) == 1
    assert hunks[0].enclosing_symbol == "formatTitle"
    assert hunks[0].path_kind == "source"


def test_config_hunk_has_no_required_symbol() -> None:
    hunks = parse_file_hunks("settings/app.toml", CONFIG_PATCH, head_source="name = \"service\"\ntimeout = 30\nretries = 2\n")
    assert len(hunks) == 1
    assert hunks[0].path_kind == "config"
    assert hunks[0].changed_lines == ("+timeout = 30",)


def test_generic_path_kinds() -> None:
    assert path_kind("tests/test_service.py") == "test"
    assert path_kind("web/format.test.ts") == "test"
    assert path_kind("docs/guide.md") == "docs"
    assert path_kind("config/app.yaml") == "config"


def _hunk():
    return parse_file_hunks("src/service.py", PYTHON_PATCH, head_source=PYTHON_SOURCE)[0]


def test_attribution_validation_accepts_verbatim_lines() -> None:
    hunk = _hunk()
    payload = {
        "hunks": [
            {
                "hunk_id": hunk.hunk_id,
                "what_it_does": "Rejects a request when the active count is already at the limit.",
                "role": "implements",
                "serves_criteria": ["req:ac:example:1"],
                "evidence_lines": ["+    if member.active_count >= 3:"],
            }
        ]
    }
    attributions, error = validate_attribution_payload(
        payload, [hunk], {"req:ac:example:1"}
    )
    assert error is None
    assert attributions is not None
    assert attributions[0].role == "implements"
    assert attributions[0].evidence_by_criterion == (
        ("req:ac:example:1", ("+    if member.active_count >= 3:",)),
    )


def test_attribution_validation_rejects_invented_criterion_evidence() -> None:
    hunk = _hunk()
    invented, error = validate_attribution_payload(
        {
            "hunks": [
                {
                    "hunk_id": hunk.hunk_id,
                    "what_it_does": "Changes a limit check.",
                    "role": "implements",
                    "serves_criteria": ["req:ac:example:1"],
                    "evidence_lines": ["+    if member.active_count >= 3:"],
                    "evidence_by_criterion": [
                        {
                            "criterion_id": "req:ac:example:1",
                            "evidence_lines": ["+    invented line"],
                        }
                    ],
                }
            ]
        },
        [hunk],
        {"req:ac:example:1"},
    )
    assert invented is None
    assert error is not None


def test_attribution_validation_rejects_unknown_criterion_and_invented_lines() -> None:
    hunk = _hunk()
    unknown, unknown_error = validate_attribution_payload(
        {
            "hunks": [
                {
                    "hunk_id": hunk.hunk_id,
                    "what_it_does": "Changes a limit check.",
                    "role": "implements",
                    "serves_criteria": ["req:ac:missing:9"],
                    "evidence_lines": ["+    if member.active_count >= 3:"],
                }
            ]
        },
        [hunk],
        {"req:ac:example:1"},
    )
    assert unknown is None
    assert unknown_error is not None
    invented, invented_error = validate_attribution_payload(
        {
            "hunks": [
                {
                    "hunk_id": hunk.hunk_id,
                    "what_it_does": "Changes a limit check.",
                    "role": "implements",
                    "serves_criteria": ["req:ac:example:1"],
                    "evidence_lines": ["+    invented line"],
                }
            ]
        },
        [hunk],
        {"req:ac:example:1"},
    )
    assert invented is None
    assert invented_error is not None


def _attr(
    hunk_id: str,
    role: str,
    serves: tuple[str, ...] = (),
    *,
    path: str = "src/service.py",
    path_kind_value: str = "source",
    judged: bool = True,
) -> HunkAttribution:
    return HunkAttribution(
        hunk_id=hunk_id,
        path=path,
        role=role,
        serves_criteria=serves,
        what_it_does="Changed lines.",
        evidence_lines=("+x",),
        path_kind=path_kind_value,
        judged=judged,
    )


def test_scope_verdict_truth_table() -> None:
    in_scope = scope_verdict_from_hunks(
        [_attr("a#1", "implements", ("ac1",))]
    )
    assert in_scope.scope_verdict == "in_scope"
    partial = scope_verdict_from_hunks(
        [
            _attr("a#1", "implements", ("ac1",)),
            _attr("b#1", "unrelated", path="src/other.py"),
        ]
    )
    assert partial.scope_verdict == "partially_in_scope"
    out = scope_verdict_from_hunks(
        [
            _attr("a#1", "unrelated"),
            _attr("t#1", "test", ("ac1",), path="tests/test_service.py", path_kind_value="test"),
        ]
    )
    assert out.scope_verdict == "out_of_scope"
    tests_only = scope_verdict_from_hunks(
        [
            _attr(
                "t#1",
                "supports",
                ("ac1",),
                path="tests/test_service.py",
                path_kind_value="test",
            )
        ]
    )
    assert tests_only.scope_verdict == "out_of_scope"
    missing = scope_verdict_from_hunks(
        [_attr("a#1", "insufficient_evidence", judged=False)]
    )
    assert missing.scope_verdict == "insufficient_evidence"


def test_allowed_paths_flag_lowers_confidence_without_flipping_verdict() -> None:
    verdict = scope_verdict_from_hunks(
        [_attr("a#1", "implements", ("ac1",), path="src/outside.py")],
        allowed_paths=["src/service.py"],
    )
    assert verdict.scope_verdict == "in_scope"
    assert "change outside allowed paths" in verdict.limitations
    assert verdict.confidence == "medium"
    assert path_is_allowed("src/service.py", ["src/"])
    assert not path_is_allowed("src/outside.py", ["src/service.py"])


def test_missing_tests_limitation_when_no_test_hunk_serves_a_criterion() -> None:
    verdict = scope_verdict_from_hunks([_attr("a#1", "supports", ("ac1",))])
    assert "No tests added for in-scope changes" in verdict.limitations


def test_scope_judge_model_comes_from_configuration(monkeypatch) -> None:
    monkeypatch.setenv("CI_SCOPE_JUDGE_MODEL", "configured-judge-model")
    monkeypatch.setenv("CI_SCOPE_JUDGE_TEMPERATURE", "0")
    settings = load_scope_judge_settings()
    assert settings.model == "configured-judge-model"
    assert settings.temperature == 0.0


def test_scope_judge_falls_back_to_provider_settings_model(monkeypatch) -> None:
    monkeypatch.delenv("CI_SCOPE_JUDGE_MODEL", raising=False)
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_MODEL", "settings-openai-model")
    settings = load_scope_judge_settings()
    assert settings.model == "settings-openai-model"

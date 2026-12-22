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

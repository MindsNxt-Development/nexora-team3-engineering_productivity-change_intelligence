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

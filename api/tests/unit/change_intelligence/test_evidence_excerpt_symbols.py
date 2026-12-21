"""Evidence-card symbols come from the head line of each excerpt."""

from __future__ import annotations

import difflib
import json
from pathlib import Path

from app.change_intelligence.analysis.fulfilment_judge import criterion_evidence
from app.change_intelligence.analysis.hunk_inventory import (
    MODULE_LEVEL,
    card_symbol,
    parse_file_hunks,
)
from app.change_intelligence.analysis.hunk_scope_verdict import HunkAttribution
from app.change_intelligence.analysis.scope_attribution_judge import (
    validate_attribution_payload,
)
from app.change_intelligence.analysis.scope_attribution_judge import _parse_json_object

CAPTURE = Path(__file__).resolve().parents[2] / "fixtures" / "scope_cases" / "pr3-metadata-link.json"
HEAD_ROOT = Path(__file__).resolve().parents[2] / "fixtures" / "scope_cases" / "heads" / "pr3"
BASE_ROOT = Path(__file__).resolve().parents[2] / "fixtures" / "library_scope" / "base"

TASK = "team2:task:enforce-member-borrowing-limits"


def _patch(path: str) -> str:
    base = (BASE_ROOT / path).read_text(encoding="utf-8").splitlines()
    head = (HEAD_ROOT / path).read_text(encoding="utf-8").splitlines()
    return "\n".join(difflib.unified_diff(base, head, lineterm="", n=3))


def _hunks():
    hunks = []
    for path in ("app/loans.py", "app/notifications.py", "tests/test_loans.py"):
        hunks.extend(
            parse_file_hunks(
                path,
                _patch(path),
                head_source=(HEAD_ROOT / path).read_text(encoding="utf-8"),
            )
        )
    return hunks


def _attributions(hunks):
    record = json.loads(CAPTURE.read_text(encoding="utf-8"))
    prompt = json.loads(record["scope_decision"]["attribution_prompt"])
    criteria = {item["id"] for item in prompt["task"]["acceptance_criteria"]}
    reply = _parse_json_object(record["scope_decision"]["attribution_raw_reply"])
    attributions, error = validate_attribution_payload(reply, hunks, criteria)
    assert error is None, error
    assert attributions is not None
    return attributions


def _cards(requirement_id: str):
    hunks = _hunks()
    evidence = criterion_evidence(
        requirement_id,
        hunks=hunks,
        attributions=_attributions(hunks),
        baseline_excerpts=[],
    )
    return [*evidence["implementation_hunks"], *evidence["test_hunks"]]


def test_pr3_limit_check_constant_and_tests_use_excerpt_symbols() -> None:
    cards = _cards(f"req:ac:{TASK}:1")
    limit_cards = [
        card
        for card in cards
        if any("active_loan_count(conn, member_id) >= MEMBER_ACTIVE_LOAN_LIMIT" in line for line in card["evidence_lines"])
    ]
    assert limit_cards
    assert all(card["enclosing_symbol"] == "borrow_book" for card in limit_cards)

    constant_cards = [
        card
        for card in cards
        if card["evidence_lines"] == ["+MEMBER_ACTIVE_LOAN_LIMIT = 3"]
    ]
    assert constant_cards
    assert all(card["enclosing_symbol"] == MODULE_LEVEL for card in constant_cards)

    expected_tests = {
        f"req:ac:{TASK}:1": "test_member_can_hold_up_to_the_loan_limit",
        f"req:ac:{TASK}:2": "test_borrow_beyond_the_loan_limit_is_rejected",
        f"req:ac:{TASK}:3": "test_returning_a_book_restores_borrowing_capacity",
    }
    for requirement_id, test_name in expected_tests.items():
        test_cards = [
            card
            for card in _cards(requirement_id)
            if card["path"] == "tests/test_loans.py"
            and any(line.startswith(f"+def {test_name}(") for line in card["evidence_lines"])
        ]
        assert test_cards, requirement_id
        assert all(card["enclosing_symbol"] == test_name for card in test_cards)
        assert all(card["enclosing_symbol"] != "_seed_books" for card in test_cards)
        test_symbols = {
            card["enclosing_symbol"]
            for card in _cards(requirement_id)
            if card["path"] == "tests/test_loans.py"
        }
        assert test_symbols == {test_name}


def test_pr3_card_lines_drop_import_and_docstring_when_logic_exists() -> None:
    cards = _cards(f"req:ac:{TASK}:1")
    lines = [line for card in cards for line in card["evidence_lines"]]
    assert any("MEMBER_ACTIVE_LOAN_LIMIT" in line and "if " in line for line in lines)
    assert "+    MEMBER_ACTIVE_LOAN_LIMIT," not in lines
    assert not any('"""Return the number of loans' in line for line in lines)


def test_typescript_excerpt_uses_regex_fallback_and_stops_at_block() -> None:
    source = """export function formatTitle(value: string): string {
  if (!value) {
    return "";
  }
  return value.trim();
}

export const limit = 3;
"""
    patch = """@@ -1,4 +1,6 @@
 export function formatTitle(value: string): string {
+  if (!value) {
+    return "";
+  }
   return value.trim();
 }
@@ -6,2 +8,3 @@
 
+export const limit = 3;
"""
    hunks = parse_file_hunks("web/format.ts", patch, head_source=source)
    assert card_symbol("web/format.ts", source, 2) == "formatTitle"
    assert card_symbol("web/format.ts", source, 8) == MODULE_LEVEL
    assert hunks[0].enclosing_symbol == "formatTitle"
    # The @@ trailer must not be used when the head line is outside a function.
    trailer_patch = """@@ -7,1 +7,2 @@ export function formatTitle(value: string): string {
 
+export const limit = 3;
"""
    trailer_hunks = parse_file_hunks("web/format.ts", trailer_patch, head_source=source)
    assert trailer_hunks[0].enclosing_symbol is None

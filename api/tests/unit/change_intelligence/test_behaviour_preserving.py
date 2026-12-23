"""Hunks that only move or rename existing code are not contribution."""

from __future__ import annotations

from app.change_intelligence.analysis.behaviour_preserving import (
    behaviour_preserving_hunks,
    declared_renames,
    veto_behaviour_preserving,
)
from app.change_intelligence.analysis.hunk_inventory import inventory_changed_files
from app.change_intelligence.analysis.hunk_scope_verdict import (
    HunkAttribution,
    scope_verdict_from_hunks,
)

_AC = "req:ac:example:1"

_NEW_MODULE = """@@ -0,0 +1,8 @@
+\"\"\"Limits per level.\"\"\"
+
+from pkg.models import Level
+
+LIMITS: dict[Level, int] = {
+    Level.FIRST: 1,
+    Level.SECOND: 4,
+}
"""

_OLD_MODULE = """@@ -1,14 +1,8 @@
-from pkg.models import Level
+from pkg.config.limits import LIMITS
-
-LIMITS: dict[Level, int] = {
-    Level.FIRST: 1,
-    Level.SECOND: {second},
-}
-def limit_for(item: Item) -> int:
+def resolve_limit(item: Item) -> int:
     return LIMITS[item.level]
-def over_limit(item: Item, used: int) -> bool:
+def exceeds_limit(item: Item, used: int) -> bool:
-    return used > limit_for(item)
+    return used > resolve_limit(item)
"""

_CALLER = """@@ -3,3 +3,3 @@
-from pkg.limits import over_limit
+from pkg.limits import exceeds_limit
-    return [item for item in items if over_limit(item, used)]
+    return [item for item in items if exceeds_limit(item, used)]
"""

_TEST = """@@ -1,2 +1,2 @@
-from pkg.limits import over_limit
+from pkg.limits import exceeds_limit
"""


def _hunks(second: str = "4", caller: str = _CALLER):
    return inventory_changed_files(
        [
            ("pkg/config/limits.py", _NEW_MODULE),
            ("pkg/limits.py", _OLD_MODULE.replace("{second}", second)),
            ("pkg/reports.py", caller),
            ("tests/test_limits.py", _TEST),
        ]
    )


def test_declared_renames_pair_same_signature_definitions_in_one_file() -> None:
    assert declared_renames(_hunks()) == {
        "limit_for": "resolve_limit",
        "over_limit": "exceeds_limit",
    }


def test_moves_and_renames_are_behaviour_preserving() -> None:
    assert behaviour_preserving_hunks(_hunks()) == {
        "pkg/config/limits.py#1",
        "pkg/limits.py#1",
        "pkg/limits.py#2",
        "pkg/reports.py#1",
    }


def test_a_changed_value_is_not_behaviour_preserving() -> None:
    preserving = behaviour_preserving_hunks(_hunks(second="8"))
    assert "pkg/config/limits.py#1" not in preserving
    assert "pkg/limits.py#1" not in preserving


def test_new_logic_is_not_behaviour_preserving() -> None:
    caller = _CALLER + "+    if used > 0 and not item.closed:\n+        notify(item)\n"
    assert "pkg/reports.py#1" not in behaviour_preserving_hunks(_hunks(caller=caller))


def _row(hunk_id: str, role: str, serves: tuple[str, ...]) -> HunkAttribution:
    return HunkAttribution(
        hunk_id=hunk_id,
        path=hunk_id.split("#")[0],
        role=role,
        serves_criteria=serves,
        what_it_does="",
        evidence_lines=(),
        path_kind="test" if hunk_id.startswith("tests/") else "source",
    )


def test_veto_makes_a_pure_refactor_out_of_scope_and_records_it() -> None:
    hunks = _hunks()
    attributions = [
        _row("pkg/config/limits.py#1", "supports", (_AC,)),
        _row("pkg/limits.py#1", "implements", (_AC,)),
        _row("pkg/limits.py#2", "implements", (_AC,)),
        _row("pkg/reports.py#1", "unrelated", ()),
        _row("tests/test_limits.py#1", "test", (_AC,)),
    ]
    rows, notes = veto_behaviour_preserving(attributions, behaviour_preserving_hunks(hunks))
    assert [(row.role, row.serves_criteria) for row in rows[:4]] == [("unrelated", ())] * 4
    assert rows[4].role == "test"
    assert [note["hunk_id"] for note in notes] == [
        "pkg/config/limits.py#1",
        "pkg/limits.py#1",
        "pkg/limits.py#2",
    ]
    assert all("behaviour-preserving" in note["reason"] for note in notes)
    assert scope_verdict_from_hunks(rows).scope_verdict == "out_of_scope"


def test_import_only_hunk_is_behaviour_preserving() -> None:
    hunks = inventory_changed_files(
        [
            (
                "pkg/use.py",
                "@@ -1,2 +1,2 @@\n-from pkg.old import value\n+from pkg.new import value\n x = 1\n",
            )
        ]
    )
    assert behaviour_preserving_hunks(hunks) == {"pkg/use.py#1"}


def test_call_site_update_is_behaviour_preserving() -> None:
    hunks = inventory_changed_files(
        [
            (
                "pkg/use.py",
                "@@ -1,3 +1,3 @@\n def run(a, b):\n-    return call(a, b)\n+    return call(a=a, b=b)\n",
            )
        ]
    )
    assert "pkg/use.py#1" in behaviour_preserving_hunks(hunks)

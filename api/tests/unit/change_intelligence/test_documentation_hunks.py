"""A docs hunk describing only code introduced for the task serves that code's criteria."""

from __future__ import annotations

from app.change_intelligence.analysis.documentation_hunks import inherit_documentation_roles
from app.change_intelligence.analysis.hunk_inventory import inventory_changed_files
from app.change_intelligence.analysis.hunk_scope_verdict import (
    HunkAttribution,
    scope_verdict_from_hunks,
)

_AC = "req:ac:example:1"

_FEATURE = """@@ -0,0 +1,3 @@
+def process_pending(store):
+    for item in store.pending():
+        item.close()
"""
_OTHER = """@@ -0,0 +1,2 @@
+def export_rows(store):
+    return list(store.rows())
"""


def _readme(*rows: str) -> str:
    body = "\n".join(f"+{row}" for row in rows)
    return f"@@ -10,2 +10,{2 + len(rows)} @@\n | `pkg/store.py` | Storage |\n{body}\n"


def _run(readme: str, other_role: str = "unrelated"):
    hunks = inventory_changed_files(
        [
            ("pkg/processing.py", _FEATURE),
            ("pkg/export.py", _OTHER),
            ("README.md", readme),
        ]
    )
    kinds = {hunk.hunk_id: hunk.path_kind for hunk in hunks}
    attributions = [
        HunkAttribution(
            hunk_id=hunk_id,
            path=hunk_id.split("#")[0],
            role=role,
            serves_criteria=serves,
            what_it_does="",
            evidence_lines=(),
            path_kind=kinds[hunk_id],
        )
        for hunk_id, role, serves in [
            ("pkg/processing.py#1", "implements", (_AC,)),
            ("pkg/export.py#1", other_role, () if other_role == "unrelated" else (_AC,)),
            ("README.md#1", "unrelated", ()),
        ]
    ]
    return inherit_documentation_roles(attributions, hunks)


def test_docs_for_the_feature_serve_its_criteria() -> None:
    rows, notes = _run(_readme("| `pkg/processing.py` | Closes pending items |"), "implements")
    assert (rows[2].role, rows[2].serves_criteria) == ("supports", (_AC,))
    assert [note["hunk_id"] for note in notes] == ["README.md#1"]
    assert scope_verdict_from_hunks(rows).scope_verdict == "in_scope"


def test_docs_that_also_describe_unrelated_code_stay_unrelated() -> None:
    rows, notes = _run(
        _readme("`process_pending(store)` closes pending items.", "`export_rows` lists rows.")
    )
    assert rows[2].role == "unrelated" and not notes


def test_docs_naming_no_introduced_code_stay_unrelated() -> None:
    rows, notes = _run(_readme("General notes on running the service."), "implements")
    assert rows[2].role == "unrelated" and not notes

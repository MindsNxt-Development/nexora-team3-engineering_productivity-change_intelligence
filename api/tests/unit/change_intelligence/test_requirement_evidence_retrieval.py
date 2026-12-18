"""Phase 8.2 Phase-2 — requirement-driven evidence retrieval."""

from __future__ import annotations

from app.change_intelligence.analysis.repository_intelligence import (
    build_repository_intelligence,
)
from app.change_intelligence.analysis.requirement_evidence_retrieval import (
    RetrievalLimits,
    build_requirement_evidence_packages,
    extract_assertions,
    retrieval_terms,
)
from app.change_intelligence.analysis.scope_evidence import build_scope_evidence_spine
from app.change_intelligence.schemas.analysis import (
    AnalysisFactProvenance,
    ChangeClassification,
    EvidenceCertainty,
    RequirementKind,
    RequirementSourceKind,
)
from app.change_intelligence.schemas.context import SourceSystem
from app.change_intelligence.schemas.impact import (
    ImpactEffectKind,
    ImpactRelationshipKind,
)
from app.change_intelligence.schemas.repository_impact import SymbolRevisionChangeKind
from app.change_intelligence.schemas.repository_snapshot import InventoryCompleteness
from app.change_intelligence.schemas.requirement_evidence import (
    EvidenceItemKind,
    EvidenceNovelty,
    EvidenceSelectionReason,
)
from app.change_intelligence.schemas.scope_evidence import (
    ScopeDependencyEvidence,
    ScopeFileEvidence,
    ScopeRequirementEvidence,
    ScopeSymbolEvidence,
    ScopeTaskEvidence,
)


def _req(
    requirement_id: str,
    statement: str,
    *,
    source: RequirementSourceKind = RequirementSourceKind.ACCEPTANCE_CRITERION,
) -> ScopeRequirementEvidence:
    return ScopeRequirementEvidence(
        requirement_id=requirement_id,
        statement=statement,
        kind=RequirementKind.EXPLICIT,
        source_kind=source,
        provenance=AnalysisFactProvenance(
            source_system=SourceSystem.TEAM2,
            source_record_ids=["task:retrieval"],
            field_name=source.value,
            method="retrieval_fixture",
        ),
        related_task_ids=["task:retrieval"],
    )


def _file(path: str, excerpt: str | None, *, change_type: str = "modified") -> ScopeFileEvidence:
    return ScopeFileEvidence(
        path=path,
        change_type=change_type,
        additions=5,
        deletions=1,
        diff_available=excerpt is not None,
        diff_truncated=False,
        diff_excerpt=excerpt,
        classification=ChangeClassification.UNCERTAIN,
        certainty=EvidenceCertainty.LOW,
    )


def _task(requirements: list[ScopeRequirementEvidence]) -> ScopeTaskEvidence:
    return ScopeTaskEvidence(
        task_id="task:retrieval",
        title="Generic feature work",
        description=requirements[0].statement if requirements else None,
        acceptance_criteria=[
            item.statement
            for item in requirements
            if item.source_kind == RequirementSourceKind.ACCEPTANCE_CRITERION
        ],
        requirements=requirements,
        completeness="complete",
        summary="Retrieval fixture task.",
    )


def _symbol(
    *,
    stable_key: str,
    name: str,
    path: str,
    change_kind: SymbolRevisionChangeKind,
) -> ScopeSymbolEvidence:
    return ScopeSymbolEvidence(
        stable_key=stable_key,
        change_kind=change_kind,
        file_path=path,
        name=name,
        kind="function",
        qualname=name,
        explanation=f"{change_kind.value} function {name}",
    )


def test_python_baseline_and_modified_implementation() -> None:
    requirements = [
        _req(
            "ac:throttle",
            "Reconnect attempts must apply exponential backoff with jitter.",
        )
    ]
    files = [
        _file(
            "worker/reconnect.py",
            (
                "@@\n"
                "+def reconnect(attempt):\n"
                "+    delay = backoff(attempt) + jitter()\n"
                "+    sleep(delay)\n"
            ),
        )
    ]
    base = {
        "worker/reconnect.py": (
            "def reconnect(attempt):\n"
            "    sleep(1)\n"
        )
    }
    head = {
        "worker/reconnect.py": (
            "def reconnect(attempt):\n"
            "    delay = backoff(attempt) + jitter()\n"
            "    sleep(delay)\n"
        )
    }
    packages = build_requirement_evidence_packages(
        task=_task(requirements),
        files=files,
        symbols=[
            _symbol(
                stable_key="sym:reconnect",
                name="reconnect",
                path="worker/reconnect.py",
                change_kind=SymbolRevisionChangeKind.MODIFIED,
            )
        ],
        dependencies=[],
        base_content=base,
        head_content=head,
        repository_intelligence=build_repository_intelligence(
            ["worker/reconnect.py", "pyproject.toml"],
            inventory_completeness=InventoryCompleteness.COMPLETE,
        ),
    )
    assert len(packages) == 1
    package = packages[0]
    kinds = {item.kind for item in package.items}
    assert EvidenceItemKind.DIFF in kinds
    assert EvidenceItemKind.BASELINE_SOURCE in kinds
    assert EvidenceItemKind.HEAD_SOURCE in kinds
    baseline = next(item for item in package.items if item.kind == EvidenceItemKind.BASELINE_SOURCE)
    head_item = next(item for item in package.items if item.kind == EvidenceItemKind.HEAD_SOURCE)
    assert baseline.novelty in {
        EvidenceNovelty.PRE_EXISTING,
        EvidenceNovelty.UNCHANGED,
    }
    assert head_item.novelty == EvidenceNovelty.INTRODUCED_BY_PR
    assert any(item.kind == EvidenceItemKind.CHANGED_SYMBOL for item in package.items)


def test_typescript_only_repository_diff_text_retrieval() -> None:
    requirements = [
        _req("ac:cache", "Cache invalidation must purge stale entries after writes.")
    ]
    files = [
        _file(
            "src/cache.ts",
            (
                "@@\n"
                "+export function invalidate(key: string) {\n"
                "+  store.delete(key);\n"
                "+}\n"
            ),
        )
    ]
    head = {
        "src/cache.ts": "export function invalidate(key: string) { store.delete(key); }\n",
        "src/cache.test.ts": (
            "test('purge', () => {\n"
            "  expect(invalidate('a')).toBeUndefined();\n"
            "});\n"
        ),
    }
    intel = build_repository_intelligence(
        ["src/cache.ts", "src/cache.test.ts", "package.json", "tsconfig.json"],
        inventory_completeness=InventoryCompleteness.COMPLETE,
    )
    packages = build_requirement_evidence_packages(
        task=_task(requirements),
        files=files,
        symbols=[],
        dependencies=[],
        base_content={},
        head_content=head,
        repository_intelligence=intel,
    )
    package = packages[0]
    assert any(item.language == "typescript" for item in package.items)
    assert any(
        item.language_capability == "diff_text_only" for item in package.items if item.language
    )
    assert any("diff_text_only" in note for note in package.limitations)
    assert any(
        item.selection_reason
        in {
            EvidenceSelectionReason.LANGUAGE_DIFF_TEXT,
            EvidenceSelectionReason.CHANGED_DIFF_MATCH,
        }
        for item in package.items
        if item.kind == EvidenceItemKind.DIFF
    )


def test_python_go_polyglot_retrieval_capabilities() -> None:
    requirements = [
        _req("ac:widget", "Widget engine must emit telemetry events on failure.")
    ]
    files = [
        _file(
            "python/telemetry.py",
            "@@\n+def emit_telemetry(event):\n+    publish(event)\n",
        ),
        _file(
            "cmd/engine/main.go",
            "@@\n+func EmitTelemetry(event string) {}\n",
        ),
    ]
    packages = build_requirement_evidence_packages(
        task=_task(requirements),
        files=files,
        symbols=[],
        dependencies=[],
        base_content={},
        head_content={
            "python/telemetry.py": "def emit_telemetry(event):\n    publish(event)\n",
            "cmd/engine/main.go": "func EmitTelemetry(event string) {}\n",
        },
        repository_intelligence=build_repository_intelligence(
            [
                "python/telemetry.py",
                "cmd/engine/main.go",
                "go.mod",
                "pyproject.toml",
            ],
            inventory_completeness=InventoryCompleteness.COMPLETE,
        ),
    )
    package = packages[0]
    languages = {item.language for item in package.items if item.language}
    assert "python" in languages
    assert "go" in languages
    assert any("go" in note and "diff_text_only" in note for note in package.limitations)


def test_cross_file_dependency_is_supporting_only() -> None:
    requirements = [
        _req("ac:publish", "Failure handler must publish telemetry events.")
    ]
    files = [
        _file("app/handler.py", "@@\n+from app.telemetry import emit\n+emit('fail')\n")
    ]
    deps = [
        ScopeDependencyEvidence(
            finding_id="dep:1",
            impacted_path="app/handler.py",
            changed_path="app/telemetry.py",
            relationship_kind=ImpactRelationshipKind.CONFIRMED_IMPORT,
            impact_effect=ImpactEffectKind.DIRECT,
            depth=1,
            explanation="handler imports telemetry emit helper",
        )
    ]
    packages = build_requirement_evidence_packages(
        task=_task(requirements),
        files=files,
        symbols=[],
        dependencies=deps,
        base_content={"app/telemetry.py": "def emit(event): pass\n"},
        head_content={
            "app/handler.py": "from app.telemetry import emit\nemit('fail')\n",
            "app/telemetry.py": "def emit(event): pass\n",
        },
    )
    package = packages[0]
    dep_items = [item for item in package.items if item.kind == EvidenceItemKind.DEPENDENCY]
    assert dep_items
    assert all(item.supporting_only for item in dep_items)
    assert all(
        item.selection_reason == EvidenceSelectionReason.DEPENDENCY_SUPPORTING
        for item in dep_items
    )


def test_existing_behaviour_unchanged_by_pr() -> None:
    requirements = [
        _req("ac:format", "Amounts must format as currency strings.")
    ]
    # PR changes an unrelated file; currency helper exists unchanged on base/head.
    files = [_file("app/logging.py", "@@\n+print('hi')\n")]
    packages = build_requirement_evidence_packages(
        task=_task(requirements),
        files=files,
        symbols=[],
        dependencies=[],
        base_content={
            "app/currency.py": "def format_currency(amount): return f'${amount:.2f}'\n",
            "app/logging.py": "print('old')\n",
        },
        head_content={
            "app/currency.py": "def format_currency(amount): return f'${amount:.2f}'\n",
            "app/logging.py": "print('hi')\n",
        },
    )
    package = packages[0]
    currency_items = [item for item in package.items if item.path == "app/currency.py"]
    assert currency_items
    assert all(
        item.novelty in {EvidenceNovelty.UNCHANGED, EvidenceNovelty.PRE_EXISTING}
        for item in currency_items
    )


def test_added_modified_deleted_symbols() -> None:
    requirements = [_req("ac:api", "API gateway must route widget requests.")]
    symbols = [
        _symbol(
            stable_key="sym:add",
            name="route_widget",
            path="gateway/routes.py",
            change_kind=SymbolRevisionChangeKind.ADDED,
        ),
        _symbol(
            stable_key="sym:mod",
            name="dispatch",
            path="gateway/routes.py",
            change_kind=SymbolRevisionChangeKind.MODIFIED,
        ),
        _symbol(
            stable_key="sym:del",
            name="legacy_route",
            path="gateway/legacy.py",
            change_kind=SymbolRevisionChangeKind.DELETED,
        ),
    ]
    packages = build_requirement_evidence_packages(
        task=_task(requirements),
        files=[_file("gateway/routes.py", "@@\n+def route_widget():\n+    pass\n")],
        symbols=symbols,
        dependencies=[],
        base_content={},
        head_content={},
    )
    by_key = {
        item.symbol_stable_key: item
        for item in packages[0].items
        if item.kind == EvidenceItemKind.CHANGED_SYMBOL
    }
    assert by_key["sym:add"].novelty == EvidenceNovelty.INTRODUCED_BY_PR
    assert by_key["sym:mod"].novelty == EvidenceNovelty.INTRODUCED_BY_PR
    assert by_key["sym:del"].novelty == EvidenceNovelty.REMOVED_BY_PR


def test_relevant_versus_unrelated_tests() -> None:
    requirements = [
        _req("ac:retry", "Transient failures must retry with backoff.")
    ]
    head = {
        "tests/test_retry.py": (
            "def test_retry_backoff():\n"
            "    assert retry(attempts=3) == 'ok'\n"
        ),
        "tests/test_unrelated.py": (
            "def test_formatting():\n"
            "    assert format_currency(1) == '$1.00'\n"
        ),
    }
    packages = build_requirement_evidence_packages(
        task=_task(requirements),
        files=[],
        symbols=[],
        dependencies=[],
        base_content={},
        head_content=head,
    )
    package = packages[0]
    test_paths = {item.path for item in package.items if item.kind == EvidenceItemKind.TEST}
    assert "tests/test_retry.py" in test_paths
    assert "tests/test_unrelated.py" not in test_paths
    retry_test = next(item for item in package.items if item.path == "tests/test_retry.py")
    assert retry_test.assertions
    assert retry_test.selection_reason == EvidenceSelectionReason.TEST_ASSERTION


def test_missing_baseline_snapshots_marked_unknown() -> None:
    requirements = [
        _req("ac:auth", "Authenticate requests before serving private data.")
    ]
    packages = build_requirement_evidence_packages(
        task=_task(requirements),
        files=[
            _file(
                "auth/guard.py",
                "@@\n+def authenticate(user):\n+    return True\n",
            )
        ],
        symbols=[],
        dependencies=[],
        base_content={},
        head_content={"auth/guard.py": "def authenticate(user):\n    return True\n"},
    )
    package = packages[0]
    assert any("Baseline" in note or "base-revision" in note for note in package.limitations)
    head_items = [item for item in package.items if item.kind == EvidenceItemKind.HEAD_SOURCE]
    assert head_items
    # C5.1: missing baseline fails baseline_complete only; retrieval stays independent.
    assert package.baseline_complete is False
    assert package.retrieval_complete is True
    assert package.inspection_diagnostics is not None
    baseline_items = [
        item for item in package.items if item.kind == EvidenceItemKind.BASELINE_SOURCE
    ]
    assert baseline_items
    assert all(item.novelty == EvidenceNovelty.UNKNOWN for item in baseline_items)
    assert all(item.novelty != EvidenceNovelty.PRE_EXISTING for item in package.items)


def test_truncated_inventory_and_token_limits() -> None:
    requirements = [
        _req("ac:bulk", "Scheduler must enqueue delayed jobs with priorities.")
    ]
    files = [
        _file(f"jobs/job_{index}.py", f"@@\n+def enqueue_delayed_job_{index}():\n+    schedule(priority=1)\n")
        for index in range(12)
    ]
    packages = build_requirement_evidence_packages(
        task=_task(requirements),
        files=files,
        symbols=[],
        dependencies=[],
        base_content={},
        head_content={item.path: "def enqueue_delayed_job():\n    schedule(priority=1)\n" for item in files},
        repository_intelligence=build_repository_intelligence(
            [item.path for item in files],
            inventory_completeness=InventoryCompleteness.PARTIAL,
        ),
        limits=RetrievalLimits(max_diffs=3, max_head=2, max_package_chars=2500),
    )
    package = packages[0]
    assert package.omitted_evidence
    assert len([item for item in package.items if item.kind == EvidenceItemKind.DIFF]) <= 3
    assert package.retrieval_complete is False


def test_unknown_domain_acceptance_criteria_still_retrieve() -> None:
    # Deliberately unfamiliar domain vocabulary — no catalogue intents required.
    requirements = [
        _req(
            "ac:orbital",
            "Orbital dock clamps must release after pressure equalisation completes.",
        )
    ]
    files = [
        _file(
            "dock/clamps.py",
            (
                "@@\n"
                "+def release_clamps():\n"
                "+    if pressure_equalised():\n"
                "+        unlock()\n"
            ),
        )
    ]
    packages = build_requirement_evidence_packages(
        task=_task(requirements),
        files=files,
        symbols=[],
        dependencies=[],
        base_content={},
        head_content={
            "dock/clamps.py": (
                "def release_clamps():\n"
                "    if pressure_equalised():\n"
                "        unlock()\n"
            )
        },
    )
    assert packages[0].items
    assert any(item.kind == EvidenceItemKind.DIFF for item in packages[0].items)
    assert "pressure" in retrieval_terms(requirements[0].statement)


def test_extract_assertions_ignores_names_alone() -> None:
    body = (
        "def test_availability_helpers():\n"
        "    value = helper()\n"
        "    assert value.status == 'ready'\n"
    )
    asserts = extract_assertions(body)
    assert any("assert" in line for line in asserts)
    assert extract_assertions("def test_availability_helpers():\n    pass\n") == []


def test_spine_attaches_requirement_evidence_packages() -> None:
    packages = build_requirement_evidence_packages(
        task=_task(
            [
                _req(
                    "ac:orbital",
                    "Orbital dock clamps must release after pressure equalisation completes.",
                )
            ]
        ),
        files=[
            _file(
                "dock/clamps.py",
                "@@\n+def release_clamps():\n+    if pressure_equalised():\n+        unlock()\n",
            )
        ],
        symbols=[],
        dependencies=[],
        base_content={"dock/clamps.py": "def release_clamps():\n    pass\n"},
        head_content={
            "dock/clamps.py": (
                "def release_clamps():\n"
                "    if pressure_equalised():\n"
                "        unlock()\n"
            )
        },
    )
    spine = build_scope_evidence_spine(
        inventory_paths=["dock/clamps.py"],
        repository_content={"dock/clamps.py": "def release_clamps():\n    unlock()\n"},
        base_repository_content={"dock/clamps.py": "def release_clamps():\n    pass\n"},
        requirement_evidence_packages=packages,
    )
    assert len(spine.requirement_evidence_packages) == 1
    assert spine.requirement_evidence_packages[0].requirement_id == "ac:orbital"
    assert spine.requirement_evidence_packages[0].items

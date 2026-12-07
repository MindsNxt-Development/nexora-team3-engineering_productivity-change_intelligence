# Change Intelligence Phase 5.6.2 — Python Test Discovery Engine

## 1. Scope

Deterministic **AST-only** Python test discovery implementing the Phase 5.6.1
`TestDiscoveryProvider` contract. Discovers conventional pytest / unittest
candidates from repository snapshots. No test execution, imports of repository
modules, relationship extraction, recommendations, persistence, LLM, or public
HTTP API.

## 2. Architecture

| Piece | Role |
| --- | --- |
| `analysis/test_discovery.py` | Path heuristics, AST extractors, `PythonTestDiscoveryEngine`, `SnapshotBackedTestDiscoveryProvider` |
| `services/test_discovery.py` | Thin `TestDiscoveryService` wrapper (internal DI) |
| `providers/mock_test_discovery_fixtures.py` | Deterministic snapshot inventories for discovery tests |
| `ChangeIntelligenceProviders.test_discovery` | Optional provider slot (wired in `create_mock_providers`) |

Flow: path inventory → conventional candidates (`test_*.py` / `*_test.py`) →
selected-path snapshot → `parse_snapshot_file` (shared parser; never executes) →
AST walk → `TestDiscoveryResult`.

## 3. Test file identification

Only basename patterns:

- `test_*.py`
- `*_test.py`

Files whose names merely contain `test` (e.g. `contest_utils.py`, `helpers.py`)
are not candidates.

## 4. pytest detection

- Top-level `test_*` functions (sync/async)
- Classes matching `Test*` that are **not** unittest `TestCase` subclasses
- `test_*` methods inside those classes
- Helpers / non-`test_*` methods are ignored

## 5. unittest detection

Static import alias resolution only:

- `import unittest` → `unittest.TestCase`
- `from unittest import TestCase` / `TestCase as Alias`
- `test_*` methods inside recognized subclasses
- No import execution

## 6. Framework ambiguity

When a file contains both pytest-style and unittest-style tests:

- File-level `framework=unknown`
- Per-case frameworks preserved
- Explicit limitation recorded

## 7. Result semantics

| Status | Meaning |
| --- | --- |
| `EMPTY` | Success; no identifiable tests (no children; empty inventory ≠ failure) |
| `COMPLETE` | Tests found; all candidates processed cleanly |
| `PARTIAL` | Some candidates missing / unsupported / parse-failed (never silent EMPTY) |
| `FAILED` | Repository or revision unavailable |

## 8. Security

- `ast.parse` only via shared `python_parser`
- Never `import` / `exec` / `eval` repository source
- Missing, binary, truncated, unsupported content is not parsed as valid tests
- Syntax / recursion / size failures are isolated per file

## 9. Explicit non-goals

No test↔code relationships, impact mapping, recommendations, execution,
generation, public API, frontend, persistence, or new third-party dependencies.

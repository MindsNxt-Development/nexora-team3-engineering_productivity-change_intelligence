# Change Intelligence Phase 5.1 & 5.2 — Repository Snapshot Provider and Impact Schemas

## 1. Purpose and scope

Phase 5.1 adds a CI-owned **repository snapshot provider** boundary and a deterministic mock mini-repository so later phases can load file contents at a revision.

Phase 5.2 adds **additive impact-analysis schemas** (symbols, imports, edges, findings, coverage) as data contracts only.

This implementation does **not** perform repository impact analysis, AST extraction, import resolution, dependency graphs, live GitHub Contents/Trees calls, persistence, API endpoints, or UI.

## 2. Provider protocol and responsibilities

`RepositorySnapshotProvider` (`providers/contracts.py`):

```text
get_snapshot(RepositorySnapshotRequest) -> RepositorySnapshotResult
```

Responsibilities:

- Accept repository identity + revision + selected paths (or a documented scope).
- Return per-path availability, optional content, and coverage/limitations.
- Remain independent of EP GitHub services, EP DB models, and EP persistence.
- Allow a future live GitHub adapter to implement the same protocol without changing analysis services.

Registered on `ChangeIntelligenceProviders.repository_snapshot` and exposed via `get_repository_snapshot_provider` in DI. No public HTTP route in this phase.

## 3. Snapshot request/response contract

| Type | Role |
| --- | --- |
| `RepositorySnapshotRequest` | `repository_id`, `revision`, `paths`, `scope` |
| `RepositoryFileSnapshot` | One path at one revision with availability + content rules |
| `SnapshotCoverage` | Requested/returned/available/missing/truncated/binary/unsupported paths + limitations |
| `RepositorySnapshotResult` | Status, files, coverage, message |

`SnapshotScopeKind` currently supports only `selected_paths`.

### Empty path requests

With `scope=selected_paths` and `paths=[]`:

- Status `ok`
- Empty `files`
- `complete_repository_snapshot=false`
- Limitation stating no paths were requested

An empty selection is **not** a full-tree snapshot.

## 4. Availability statuses

| Status | Meaning | Content |
| --- | --- | --- |
| `available` | Full text for the path at the revision | Required; `content_truncated=false` |
| `missing` | Path absent / not found at revision | Must be `null` |
| `truncated` | Partial text only | Required partial body; `content_truncated=true` |
| `binary` | Non-text asset | Must be `null` |
| `unsupported` | Present but outside supported analyzers | May include text for inspection |

Do not substitute empty strings for missing or truncated files.

## 5. Mock repository structure

Provider: `MockRepositorySnapshotProvider`
IDs:

- Repository: `github:repository:ci-fixture-impact`
- Head revision: `a1b2c3d4e5f60718293a4b5c6d7e8f901234abcd`
- Base revision: `b2c3d4e5f60718293a4b5c6d7e8f901234abcde0`

| Path | Role |
| --- | --- |
| `utils/helpers.py` | Shared utility; no local imports |
| `utils/__init__.py` | Re-exports helpers |
| `services/auth.py` | Multiple functions/classes; imports helpers |
| `services/billing.py` | Imports auth + helpers (head only) |
| `services/__init__.py` | Package marker |
| `standalone.py` | No local dependencies |
| `config.yml` | Unsupported language |
| `assets/logo.bin` | Binary |
| `services/partial.py` | Truncated Python content |
| `services/removed_module.py` | Known missing at revision |

Existing Team 1 / Team 2 / GitHub PR mocks are unchanged.

## 6. Coverage and limitation behavior

- `complete_repository_snapshot` is always `false` for selected-path mocks.
- Unknown repository → `repository_not_found` (no files).
- Unknown revision → `revision_not_found` (no files).
- Missing / truncated / binary / unsupported requested paths → `partial` with explicit coverage lists.
- Distinctions:
  - **Not in this response** — path was never requested.
  - **Known missing** — requested; inventory marks missing or path absent from inventory.
  - **Unsupported / truncated** — retrieved (or partially retrieved) but not fully analyzable.

## 7. Impact schema definitions

Module: `schemas/impact.py` (plus `RepositoryFileSnapshot` in `schemas/repository_snapshot.py`).

| Schema | Purpose |
| --- | --- |
| `CodeSymbol` | Defined symbol metadata |
| `ImportDependency` | Syntactic import edge |
| `SymbolReference` | Name/attribute/call site (not automatically a confirmed call) |
| `DependencyEdge` | Graph edge with evidence |
| `ChangedSymbol` | Symbol touched by a change |
| `ImpactEvidenceReference` | Traceable evidence fields |
| `ImpactFinding` | Potential impacted path/symbol + relationship + confidence |
| `ImpactCoverage` | Languages, loaded/missing/truncated/unsupported paths, limitations |
| `RepositoryImpactAnalysisResult` | Analysis envelope; **task_id optional** |

`schema_version` for the result envelope is `5.0`.

## 8. Evidence and confidence semantics

Evidence may carry: source/target paths, symbol name, relationship kind, line range, method, revision, explanation.

Relationship kinds (kept distinct):

- `confirmed_import`
- `confirmed_call`
- `symbol_reference`
- `possible_dependency`
- `unresolved_dependency`
- `unsupported_analysis`
- `incomplete_coverage`

Qualitative confidence only:

| Value | Intended meaning |
| --- | --- |
| `high` | Confirmed import or resolved call with loaded source |
| `medium` | Resolved symbol reference or partially resolved import |
| `low` | Possible/ambiguous only |
| `none` | Unsupported or missing evidence — no impact claim |

No numeric scores, probabilities, or deployment-risk classifications.

## 9. Intentionally not implemented

- Python AST extraction / import resolution / caller detection
- Dependency graph construction and impact traversal
- Live GitHub Contents or Trees integration
- TypeScript/JavaScript analysis
- Cross-repository dependencies
- Impact HTTP API / UI
- Analysis persistence / migrations
- LLM analysis, risk scoring, merge decisions, RCA, AI fix/recovery

## 10. Path to Phase 5.3 (Python AST) without changing the provider boundary

Phase 5.3.1–5.3.3 implements inventory listing, module indexing, safe `ast` parsing, and
syntactic import/symbol extraction. See
[`CHANGE_INTELLIGENCE_PHASE5_3_1_5_3_3.md`](CHANGE_INTELLIGENCE_PHASE5_3_1_5_3_3.md).

Phase 5.3 (through 5.3.7) completes the structural pipeline through import resolution,
references/calls, and dependency graph construction. Overview:
[`CHANGE_INTELLIGENCE_PHASE5_3.md`](CHANGE_INTELLIGENCE_PHASE5_3.md).

Snapshot retrieval stays behind `RepositorySnapshotProvider` (now including `list_paths`).
A live GitHub implementation can replace the mock without rewriting analyzers.

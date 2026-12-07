# Change Intelligence Phase 5.6.4 — Test Impact Mapping

## Scope

Deterministic static mapping of Phase 5.6.2 discovered tests and Phase 5.6.3
resolved test relationships to Phase 5.4 changed/impacted production targets.
No ranking, recommendation, execution order, test execution, generation,
persistence, HTTP endpoint, frontend, or LLM.

## Architecture

| Component | Role |
| --- | --- |
| `schemas/test_impact.py` | Mapping, result, request, status, completeness and protocol contracts |
| `analysis/test_impact_mapping.py` | Pure `map_test_impact` engine; no I/O or parsing |
| `services/test_impact_mapping.py` | Orchestrates existing impact, discovery and relationship services |
| `api/dependencies.py` | Internal DI and factory functions |

The service runs:

1. `RepositoryImpactService.analyze` for base → head.
2. `TestDiscoveryService.discover_tests` at head.
3. `TestRelationshipAnalysisService.analyze_discovery` using the same discovery
   result (discovery is not run twice).
4. The pure mapper over those three immutable results.

## Exact identity rules

Symbol mappings require exact identity:

- `SymbolRevisionChange.head_symbol_id == relationship.target_symbol_id`, or
- `ImpactFinding.impacted_symbol.symbol_id == relationship.target_symbol_id`.

No name or filename matching is used for symbols.

Module mappings require:

- an exact changed-file path matching `relationship.target_file_path`, or
- an exact impact-finding `impacted_path` match.

Module relationships remain module-level and never receive a symbol ID.

## Direct and transitive mappings

- Changed symbols/files and Phase 5.4 direct findings become `direct`.
- Phase 5.4 `impact_effect=indirect` findings become `transitive`.
- Direct and transitive mappings are distinct logical mappings.
- Dependency paths and Phase 5.4 evidence are copied verbatim for transitive
  mappings. Missing transitive paths are explicit limitations and make the
  result partial.

## Scope

Phase 5.6.3 scope is preserved:

- test-case relationships map only that test case;
- test-class relationships remain class-level;
- file relationships remain file-level.

Nothing is expanded onto every test in a class or file.

## Confidence

| Evidence | Maximum mapping confidence |
| --- | --- |
| Resolved direct call / constructor / method | high |
| Symbol import or non-call reference | medium |
| Module import | medium |
| Transitive resolved path | medium |
| Weak relationship | low |
| Unresolved / ambiguous / unsupported | no mapping; observation only |

The mapper takes the minimum of relationship confidence, Phase 5.4 finding
confidence, the transitive cap, and the weak-evidence cap. Confidence is not a
probability, execution result, or measured coverage.

## Deduplication

Stable IDs include repository, head revision, test file/scope/case,
relationship type, exact production target, direct/transitive type and changed
path. Repeated evidence for one logical mapping is merged while distinct
evidence sites are retained. Different test cases, production targets, changed
roots, and direct/transitive effects remain separate.

## Completeness

`TestImpactMappingCoverage` separately reports discovery, relationship,
repository-impact, inventory/traversal, and mapping outcomes.

- `complete`: mappings exist and all required inputs are complete.
- `empty`: complete inputs reliably produce no mappings; no children.
- `partial`: mappings may exist, but discovery/relationships/impact/inventory/
  traversal is incomplete, a transitive path is missing, or unresolved/
  ambiguous/unsupported observations remain.
- `failed`: a required input is missing/failed, not implemented, or identities
  do not match.

Standard-library and external observations never map to production code.

## Security

The mapper only compares existing schema values. It does not read repository
source, parse ASTs, import modules, execute code, or execute tests. The
orchestration reuses the already security-bounded Phase 5.4 and 5.6 services.

## Non-goals

No recommendation/prioritization, execution ordering, risk-score changes,
test execution/generation, persistence, live integration, public API, frontend,
or new dependency.

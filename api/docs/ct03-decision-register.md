# CT-03 decision register

Date: 2026-10-30. CT-03 version 0.1 is a draft. Requirement approval is not wire-contract approval.

Status values:

| Status | Meaning |
|---|---|
| Open | No signed contract change chooses the outcome. |
| Partially resolved | Part of the behavior is fixed in the verified schema or in an approved requirement, and the decision itself is still open. |
| Confirmed | A contract revision or an explicit confirmation selects the outcome. |

No row below is Confirmed. People named here are the reviewers in the CT-03 draft: Srushti for Team 3, Sagar for Team 5, Vignesh as coordinator. Team 1's identity owner is the Team 1 contract party. This register does not add a new approver.

## D01 Transport and ownership direction

| | |
|---|---|
| Current understanding | The draft proposes `POST /internal/v1/engineering/import`, one entity per request, Team 5 pushing to Team 3. The route is marked proposed and not implemented. Team 3 API modules are empty. Ownership of canonical rows by Team 3 and of GitHub connectivity by Team 5 is in the approved requirement statement. |
| Proposed resolution | None. The empty API must not be filled with the proposed route until the direction is signed. |
| Responsible | Project coordinator. Team 3 and Team 5 accept the written direction. |
| Required confirmation | Host, path, version, and one-entity cardinality, or a different direction that replaces section 5.1. |
| Implementation impact | Blocks the ingestion endpoint and the tests that call it. |
| Status | Open. The ownership split in the requirement text is not a confirmation of this route. |

## D02 Workload authentication and organization context

| | |
|---|---|
| Current understanding | The draft requires a workload identity, audience, and organization proof. A body `organization_id` is not proof. `api/app/core/security.py` is empty. Team 1's contract describes user and employee APIs. It does not name the service-to-service credential Team 3 must validate. |
| Proposed resolution | None. Fail closed is the draft rule and is not an implemented check. |
| Responsible | Team 1 for the workload contract. Team 3 consumes it. |
| Required confirmation | Credential type, Team 3 audience, import scope, and the claim that carries the organization id. |
| Implementation impact | Blocks every write. Tenant isolation cannot rely on the repository unique key alone. |
| Status | Open |

## D03 Canonical and provider identifier mapping

| | |
|---|---|
| Current understanding | Canonical primary keys are UUIDs and are loaded in `neondb`. Provider repository id, pull-request id, and review id have scoped unique constraints. Branch and changed-file composite external ids are not columns. Draft acknowledgment examples use non-UUID strings such as `pull-request-example-42`. `organization_id` is `varchar(255)`, while Team 1 uses UUID. |
| Proposed resolution | A compatible direction, not a decision, is to keep the existing UUID primary keys and let Team 5 store them after the first acknowledgment. That direction is unsupported until the coordinator accepts it, because the draft examples use other opaque strings. The organization-id form is a separate choice and is not proposed here. |
| Responsible | Project coordinator. Team 3 owns the stored key. Team 5 owns the transport external id. Team 1 must agree the organization identifier. |
| Required confirmation | Canonical id form, branch external id, changed-file external id, parent external id per entity, and whether acknowledgment `canonical.revision` echoes `source.revision`. |
| Implementation impact | Blocks parent resolution, branch and changed-file upsert, and the id returned to Team 5. |
| Status | Partially resolved for the existence of UUID primary keys and the three provider-id unique keys. Open for the wire format, branch and file external ids, revision echo, and organization-id type. |

## D04 GitHub authentication and read scopes

| | |
|---|---|
| Current understanding | Team 5 owns GitHub credentials. Team 3's schema has no token, webhook secret, or installation credential. The draft does not select the GitHub App mode or the read scopes. |
| Proposed resolution | Keep credentials out of Team 3. Scope selection stays with Team 5. |
| Responsible | Team 5. |
| Required confirmation | Authorization mode and the read scopes required for repository, branch, commit, pull request, changed file, and review metadata. |
| Implementation impact | Blocks live GitHub retrieval. It does not block a fixture-driven test of Team 3 after D01 and D02. |
| Status | Partially resolved for "Team 3 stores no credentials." Open for the GitHub mode and scopes. |

## D05 Parent ordering, deletion, stale revisions, and force-push

| | |
|---|---|
| Current understanding | Foreign keys require a repository before a branch, commit, or pull request, and a pull request before a changed file or review. `commit.branch_id` is required and the commit payload has no branch. Branch name is not unique. There is no `source.revision`, tombstone, or force-push rule. SHA and provider timestamps are not an approved chronological order. |
| Proposed resolution | None. The ingestion design refuses to invent a branch or to overwrite by arrival time. That refusal is a holding stance, not an approved contract outcome. |
| Responsible | Team 3 for canonical effects. Team 5 accepts the revision values and delete operations it must send. The coordinator breaks a conflict. |
| Required confirmation | Revision comparison rule, delete effect per entity, force-push effect on `last_commit_sha`, whether `commit.branch_id` stays required, and whether `(repository_id, name)` is unique. |
| Implementation impact | Blocks commit insert from the current payload, branch upsert, and `ignored_stale`. |
| Status | Open |

## D06 Patch size, redaction, classification, and retention

| | |
|---|---|
| Current understanding | `patch_availability` is a nullable string on `pr_changed_file`. There is no `patch` column and no size or retention number in the draft. The changed-file fixture includes synthetic patch text. Mapping tests do not store that text. |
| Proposed resolution | None. The holding stance is to refuse a non-null `patch` before a write. Availability values can be stored once the rest of the file identity is approved. |
| Responsible | Team 3 for storage. Team 5 accepts the transmission limits. The coordinator resolves a conflict on classification or retention. |
| Required confirmation | Store or exclude patch text. If stored: maximum size, redaction, classification, and retention. The outcome when a patch violates those rules. |
| Implementation impact | Blocks any changed-file delivery that contains patch text. |
| Status | Open |

## D07 Backfill and reconciliation

| | |
|---|---|
| Current understanding | The draft says historical backfill uses the same schemas and idempotency rules as webhook delivery. No backfill scope or schedule is selected. `eng001_0002` did not invent historical values. `neondb` has the schema and no engineering rows were read for this register. |
| Proposed resolution | Use the same future ingestion contract for backfill. Do not create a second historical schema. |
| Responsible | Team 5 and Team 3. |
| Required confirmation | Initial scope and reconciliation schedule. |
| Implementation impact | Blocks historical load. It does not block the first incremental path once ingestion exists. |
| Status | Open |

## D08 HTTP errors, retry behavior, and admission rules

| | |
|---|---|
| Current understanding | The draft proposes status codes and names such as `PARENT_NOT_READY` and `IDEMPOTENCY_CONFLICT`. It says the matrix needs joint approval. No numeric retry limit is defined. Team 3 has no error responses because it has no route. |
| Proposed resolution | None. Tests must not assert those draft codes as approved behavior. |
| Responsible | Project coordinator. Team 3 produces the responses. Team 5 consumes them for checkpoint and retry. |
| Required confirmation | Status, code, and retryability for authentication failure, forbidden tenant, schema failure, missing parent, idempotency conflict, oversized payload, admission limit, and unavailable service. Which reference mismatch is `rejected` and which is `quarantined`. |
| Implementation impact | Blocks a client that advances or retries from Team 3 responses. |
| Status | Open |

## D09 Builds, workflows, and deployments in v1

| | |
|---|---|
| Current understanding | `build.py` and `deployment.py` are empty and unmapped. `deployment_metrics` and `incident_pr_link` are not in the 17 tables. The post-migration check confirmed they are absent from `neondb`. The draft leaves them for a later contract revision if they are not in the first slice. |
| Proposed resolution | Keep them out of the first ingestion slice. DORA stays unimplemented. |
| Responsible | Project coordinator. |
| Required confirmation | Whether contract version 1 includes builds, workflow runs, and deployments. |
| Implementation impact | Blocks deployment frequency, lead time to deploy, change-failure rate, and restore time. It does not block the six entity types. |
| Status | Partially resolved for "not in the current schema." Open for whether version 1 must add them. |

## D10 Team 3 read API scope

| | |
|---|---|
| Current understanding | The draft lists example read paths and says their schemas are owned by Team 3 and are not asserted by CT-03. `api/app/api/v1/` modules are empty. |
| Proposed resolution | None. Read APIs are not required to accept the first write from Team 5. |
| Responsible | Team 3, with the consumers named when Teams 4 and 5 confirm what they call. |
| Required confirmation | Which read endpoints exist and their response schemas. |
| Implementation impact | Blocks downstream reads. It does not block ingestion. |
| Status | Open |

## Durable receipt and idempotency

| | |
|---|---|
| Current understanding | Delivery is at-least-once in the draft. `applied`, `duplicate`, and `ignored_stale` require a stored receipt. The 17 tables have no `receipt_id`, `delivery_id`, or fingerprint. The five unique keys do not cover branch or changed file and do not detect a changed body. The draft scopes the idempotency key to producer, organization, connection, and delivery id. The fingerprint byte form is undefined. Whether `Idempotency-Key` equals `delivery_id` is undefined. |
| Proposed resolution | Keep receipt data out of the entity tables. Add an ingestion receipt store only after the field list, fingerprint, and same-transaction rule are approved. Team 5 keeps its own checkpoint. |
| Responsible | Project coordinator. Team 3 accepts the receipt it must store. Team 5 accepts the retry and checkpoint rule. |
| Required confirmation | Receipt fields, fingerprint canonical bytes, header equality, and crash recovery by replaying the same delivery id. |
| Implementation impact | Blocks a durable acknowledgment. Unique constraints alone are not a receipt. |
| Status | Open |

## Related choices that sit inside the rows above

| Choice | Register row | Status |
|---|---|---|
| Organization id UUID versus opaque string | D02 and D03, with Team 1 | Open |
| `employee_id` versus `user_id` on `created_by`, `merged_by`, and `reviewer_id` | Separate Team 1 confirmation, not a CT-03 D-number | Open |
| Committer-identity table and GitHub login | Team 1 section 9.3 | Open |
| Department and team point-in-time snapshot versus current lookup | Team 1 | Open |
| Draft required fields versus nullable columns, including `eng001_0003` | D03 and D05 after a zero-null precheck | Open |
| Closed enum sets | D08 | Open |
| Date-time without an offset | D08 | Open |
| `pr_metrics` time units and one-row cardinality | Team 3 | Open |
| Team 2 task, project, intent, and acceptance criteria | Team 2 | Open |

## Confirmation rule

A row moves to Confirmed only when the named owners accept a CT-03 revision, or a Team 1 or Team 2 contract, that states the outcome. Implementation of the verified `eng001_0002` schema does not confirm a draft wire rule.

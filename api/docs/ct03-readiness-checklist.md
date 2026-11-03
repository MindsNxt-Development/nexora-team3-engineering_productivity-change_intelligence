# CT-03 implementation-readiness checklist

CT-03 version 0.1 is a draft. The GitHub engineering handoff requirement is approved. The wire contract is not finalized, and no ingestion endpoint exists. This checklist records what must be decided before Team 3 can implement ingestion safely. It does not choose those decisions.

Sources: `api/docs/ct03-ingestion-design.md`, `api/docs/ct03-canonical-field-mapping.md`, and CT-03 draft sections 7–11 and 16–17. Field placement stays the mapping already documented. The current schema stays the 17 tables after `eng001_0002`.

CT-03 section 17 assigns canonical semantics and Team 3 endpoint behavior to Team 3, connector transport and delivery behavior to Team 5, and cross-team boundary conflicts to the project coordinator. Workload identity depends on the Team 1 identity contract. Where a row names one owner, that party is accountable for closing the question. The named contract change still needs the acceptance section 17 requires.

D04, D07, D09, and D10 stay open and are listed after the gate. Closing the blockers below does not finalize those four items.

## Gate

Ingestion implementation stays blocked until every item in this gate has an approved CT-03 change:

| Blocker | Unresolved question | Owner |
|---|---|---|
| CT03-D01 | Is the first delivery a Team 5 push of one entity to `POST /internal/v1/engineering/import`? | Project coordinator |
| CT03-D02 | Which workload identity, audience, and organization proof does Team 3 validate? | Team 1 |
| CT03-D03 | Which canonical id and external-id rules apply to all six entities? | Project coordinator |
| CT03-D05 | How does Team 3 order, delete, rewrite, and attach commits and branches? | Team 3 |
| CT03-D06 | May patch text be stored, and under what size, redaction, classification, and retention rules? | Team 3 |
| CT03-D08 | Which HTTP status, error code, and retry rule applies to each failure? | Project coordinator |
| Durable receipt | Where is a delivery receipt stored, and when is it safe to return `applied`, `duplicate`, or `ignored_stale`? | Project coordinator |

## CT03-D01

**Unresolved question.** Is the first implementation a push from Team 5 to a Team 3 internal endpoint, and is that endpoint `POST /internal/v1/engineering/import` with one entity record per request?

**Why it prevents safe ingestion.** The importer has no approved host, path, or cardinality. Building the proposed route would publish an interface the contract still marks proposed. Accepting a batch, or accepting a pull from Team 3 back to Team 5, would be a different trust boundary and a different failure model. Parent ordering and acknowledgment both assume the delivery shape this decision selects.

**Decision owner.** Project coordinator. Team 3 and Team 5 both have to accept the written direction.

**Expected decision or contract change.** A CT-03 revision that states the integration direction, the endpoint host, path, and version, and whether each request carries one entity. If the direction is not the proposed push, the revision replaces section 5.1 and the examples that call that route. The revision keeps the requirement status separate from contract approval.

**Test once resolved.** One synthetic fixture for each of the six entity types is submitted at the approved route and cardinality. A request that uses another path, or a body whose cardinality differs from the approved rule, fails in the approved way and writes no canonical row.

## CT03-D02

**Unresolved question.** Which Team 1 workload-identity mechanism, audience, and organization-context proof must Team 3 validate before reading a delivery? How is `organization_id` established so the body field is not itself the proof?

**Why it prevents safe ingestion.** The draft requires Team 3 to fail closed when identity, tenant, import scope, or parent ownership cannot be verified. The current `repository.organization_id` column is an opaque string with no foreign key. Two tenants may use the same GitHub repository id. Without a proven organization, a lookup on provider id alone can bind a child row to the wrong tenant, and a caller-supplied `organization_id` can select another tenant's repository. Header names and the bearer placeholder in the draft are not a selected protocol.

**Decision owner.** Team 1. Team 3 consumes that contract and fails closed when the proof is missing or the proven organization disagrees with the delivery.

**Expected decision or contract change.** A Team 1 identity-contract update, referenced by a CT-03 revision, that names the workload credential, the Team 3 audience, the operation scope, and the organization claim Team 3 must check. The revision states that a matching body `organization_id` is required and that the body field alone is insufficient. It does not turn `organization_id` into a foreign key to a Team 1 table.

**Test once resolved.** A delivery with a valid workload credential for organization A and body `organization_id` A stores a repository under A. The same provider repository id delivered for organization B stores a second repository. A missing, wrong-audience, or expired credential writes nothing. A body `organization_id` that disagrees with the proven organization writes nothing. A `references.repository_id` owned by the other organization writes no child row.

## CT03-D03

**Unresolved question.** Which identifier rules are canonical?

- Do acknowledgment `canonical.id` values remain the UUID primary keys already on the models (`repository_id`, `branch_id`, `commit_id`, `pr_id`, `pr_file_id`, `review_id`)?
- What exact string is `source.external_id` for a branch and for a changed file?
- Do `references.repository_id` and `references.pull_request_id`, when present, use that same canonical form?
- Does acknowledgment `canonical.revision` echo `source.revision`, or is it a distinct Team 3 revision?
- For a branch, commit, and pull request, must `source.parent_external_id` equal `record.provider_repository_id`?
- For a changed file and review, must `source.parent_external_id` equal `record.provider_pull_request_id`?

**Why it prevents safe ingestion.** The models generate UUID primary keys. The draft acknowledgment examples use other opaque strings, such as `pull-request-example-42` and `repository-example-01`. Those example references do not parse as the current primary keys, so parent resolution cannot treat them as stored ids. Branch identity in the examples is a composite such as `101001:refs/heads/main`, and changed-file identity is a composite such as `2042001:src/security/tenant_context.py`. Neither composite is a column. A path can contain a colon, so splitting the example on the first colon is not a safe parser. Parent external ids in the examples point at a repository for branch, commit, and pull request, and at a pull request for changed file and review. The contract text only says the parent is a provider parent such as a repository or pull request. Using the wrong parent attaches a changed file or review to the wrong pull request.

**Decision owner.** Project coordinator. This is the platform identifier question (Q02) plus the Team 5 transport id and the Team 3 stored key. Team 3 and Team 5 both accept the revision.

**Expected decision or contract change.** A CT-03 revision that defines, for each of the six entities, the provider external id, the parent external id, and the canonical id Team 3 returns. It states whether those canonical ids are the existing UUIDs. It defines branch and changed-file external ids without requiring Team 3 to invent a delimiter rule. It states what `canonical.revision` contains. Example payloads are updated so `references.repository_id` and `references.pull_request_id` use that canonical form. The revision does not add a stored copy of a parent provider id onto child rows unless it explicitly changes the mapping document.

**Test once resolved.** A repository delivery returns a `canonical.id` in the approved form and a later child resolves `references.repository_id` to that same row. A branch fixture using the approved external id resolves to one repository and the approved branch identity. A changed-file fixture whose path contains a colon resolves to one pull request and one path. A reference that is well formed but belongs to another organization writes nothing. A reference that disagrees with the provider id writes nothing. The returned `canonical.revision` matches the approved revision rule.

## CT03-D05

**Unresolved question.** How do canonical writes behave when provider state is reordered, removed, or rewritten?

- How is an incoming `source.revision` compared with the revision already stored for that entity?
- What does `operation` `delete` do to a repository, branch, commit, pull request, changed file, and review?
- What does a branch force-push or head rewrite do to `branch.last_commit_sha` and to commits already stored?
- Does `commit.branch_id` stay required? If it stays required, which approved branch reference does the commit delivery carry?
- Is `(repository_id, branch.name)` unique?
- Is `(pr_id, file_path)` unique?

The request-fingerprint definition is recorded with durable receipt semantics below, so the revision rule and the duplicate-delivery rule stay separate.

**Why it prevents safe ingestion.** `source.revision` has no column. The examples use SHAs, timestamps, and labels that do not share one sort order, and provider timestamps are not an approved total order. An importer that overwrote a row because a delivery arrived later could replace a newer pull-request state with an older one and could not return `ignored_stale`. `operation` `delete` has no approved row effect, and the schema has no tombstone. Applying delete as a physical delete, or ignoring it, would both be unapproved.

`commit.branch_id` is required. The CT-03 commit record has no branch. Inserting a commit requires choosing or creating a branch the payload does not identify. Branch `(repository_id, name)` and changed-file `(pr_id, file_path)` are not unique, so a retry of the same branch or file can insert a second row. The scoped unique keys on repository, commit, pull request, and review do not solve those two entities.

**Decision owner.** Team 3. Team 5 accepts the revision values and delete operations it must send. The coordinator resolves a conflict between those two.

**Expected decision or contract change.** A CT-03 revision that gives one comparison rule for `source.revision`, the row effect of `delete` for each entity, and the force-push rule for branch head SHA. It states whether `commit.branch_id` remains required and, if so, the branch reference added to the commit record. It states whether branch name is unique per repository and whether changed-file path is unique per pull request. Schema work that adds a revision column, a tombstone, a branch unique constraint, or a change to `commit.branch_id` waits for this revision. This checklist does not authorize that migration.

**Test once resolved.** Deliver a newer pull-request revision, then an older one. The stored row remains the newer approved state, and the response uses the approved stale outcome. A delete fixture leaves the row in the approved end state. A force-push fixture leaves `last_commit_sha` and related commits in the approved end state and does not create a second branch if the approved identity is unique. A commit fixture persists only when the approved branch rule is satisfied, and it persists no row when that rule is unmet. Two changed-file deliveries with the same approved file identity produce the approved cardinality.

## CT03-D06

**Unresolved question.** May Team 3 store changed-file `patch` text? If yes, what maximum size, redaction, classification, and retention rules apply? If no, what does Team 5 send instead?

**Why it prevents safe ingestion.** `pr_changed_file` has `patch_availability` and has no `patch` column. The synthetic changed-file example includes patch text. Persisting the row and dropping the text would acknowledge a delivery Team 3 did not store. Rejecting every non-null patch is the holding behavior in the ingestion design. That holding behavior is not an approved contract outcome. `truncated`, `binary`, and `not_available` must stay distinct from an empty patch, and missing patch text must not be fabricated. Size and retention numbers are absent from the draft and are not supplied here.

**Decision owner.** Team 3. Team 5 accepts the limits it must enforce before transmission. The coordinator resolves a conflict about classification or retention.

**Expected decision or contract change.** A CT-03 revision that either excludes patch text from the stored record or defines the exact size, redaction, classification, and retention rules under which Team 3 may store it. The revision states the outcome for a patch that violates those rules. It keeps `patch_availability` as an explicit value. A schema change that adds a patch column waits for this revision.

**Test once resolved.** A binary fixture with `patch: null` and `patch_availability: binary` stores the availability and leaves patch text empty. The same pattern holds for `truncated`, `not_available`, and `not_requested`. A fixture with patch text is stored only when the approved rules allow that text, and the stored value matches the approved redaction. A fixture outside the approved size or classification writes no changed-file row and returns the approved error. Logs and error bodies for that fixture omit the patch text.

## CT03-D08

**Unresolved question.** Which HTTP status, stable error code, retryability flag, and admission limit apply to each of these draft cases?

- Invalid or missing workload identity
- Workload or tenant not permitted
- Schema validation failure
- Missing parent repository or pull request
- Same idempotency key with a different fingerprint
- Payload over the approved limit
- Team 3 admission limit
- Team 3 temporarily unavailable

The draft proposes `401 AUTHENTICATION_REQUIRED`, `403` or tenant-safe `404 IMPORT_NOT_AUTHORIZED`, `400 SCHEMA_VALIDATION_FAILED`, `409 PARENT_NOT_READY`, `409 IDEMPOTENCY_CONFLICT`, `413 PAYLOAD_TOO_LARGE`, `429 RATE_LIMITED`, and `503 CANONICAL_SERVICE_UNAVAILABLE`. Those codes and any numeric retry or admission limits are not approved.

**Why it prevents safe ingestion.** Team 5 advances a checkpoint only after a durable acknowledgment, and it retries only the cases the contract marks retryable. A parent-not-ready response marked as a permanent rejection would stall a repository that arrives later. The same response marked as an immediate success would let Team 5 skip a child forever. Retry limits and `Retry-After` are unspecified. Choosing statuses now would freeze client behavior the contract says still needs joint approval. Error bodies also have to carry a sanitized `request_id`, `correlation_id`, stable code, safe message, and retryability flag, and they have to omit credentials and raw provider payloads.

**Decision owner.** Project coordinator. Team 3 produces the responses. Team 5 consumes them for checkpoint and retry. Both accept the matrix.

**Expected decision or contract change.** A CT-03 revision that replaces the proposed error table with the approved status, code, retryability, and admission behavior for each case above. It states whether a missing parent is retryable, whether an idempotency conflict is terminal, and which numeric limits apply. Those limits come from the approved revision. They are not inferred from the examples. The revision also states when a mismatch between a canonical reference and a provider id is `rejected` and when it is `quarantined`.

**Test once resolved.** Each approved failure fixture returns the approved status, code, and retryability, plus `request_id` and `correlation_id`. A missing parent writes no child and uses the approved retryable or terminal outcome. An idempotency conflict writes no second canonical state. The unavailable fixture carries the approved retry hint. None of the error fixtures contain an authorization credential or an unsaved patch.

## Durable delivery receipt semantics

**Unresolved question.** What makes an ingestion result durable?

- Where are `receipt_id`, `delivery_id`, idempotency scope, and request fingerprint stored? The 17 current tables have no columns for them.
- What is the idempotency scope, and which bytes form the fingerprint?
- Must the `Idempotency-Key` header equal `delivery_id`?
- Which of `applied`, `duplicate`, and `ignored_stale` may be returned, and only after which write is committed?
- How is a crash after the canonical row is committed, and before Team 5 records its checkpoint, recovered without a second canonical row?

**Why it prevents safe ingestion.** The draft says delivery is at-least-once and that Team 3 returns an acknowledgment only after the outcome is durably recorded. `applied` means a canonical row was created or updated and Team 5 may advance. `duplicate` means the same delivery and fingerprint were already processed and Team 5 reuses the previous receipt. The same idempotency key with a different fingerprint is a conflict, not a second success. None of `delivery_id`, the fingerprint, or `receipt_id` can be stored today. Unique constraints on repository, commit, pull request, and review can reject a second non-null identity. They cannot tell a retry of the same body from a changed body, and they do not cover branch or changed file. Returning `applied` from an insert that can be retried, or returning `duplicate` without a stored receipt, lets Team 5 advance a checkpoint for an outcome Team 3 cannot reproduce.

**Decision owner.** Project coordinator. The receipt is the boundary between Team 3's commit and Team 5's checkpoint. Team 3 accepts the receipt it must store. Team 5 accepts the retry and checkpoint rule.

**Expected decision or contract change.** A CT-03 revision that defines the receipt fields, the idempotency scope, the fingerprint byte form, and whether `Idempotency-Key` equals `delivery_id`. It states that `applied` and `duplicate` are returned only after the receipt and the canonical write are durable together, and it states the recovery for a timeout after Team 3 may have committed: retry the same delivery id, or read the same receipt, and do not mint a new delivery id. A new receipt table or receipt columns wait for this revision. This checklist does not add that store.

**Test once resolved.** Replaying the same delivery id and fingerprint returns `duplicate`, the original canonical id, and the original receipt, with one canonical row. The same delivery id and a different approved fingerprint leave the stored row unchanged and return the approved conflict. Two concurrent first deliveries of one new repository produce one row and one receipt. A test that commits the canonical row and drops the response before the caller checkpoints, then retries the same delivery id, returns the stored receipt and does not insert a second row. An acknowledgment fixture includes the approved canonical id, organization, and revision.

## Related rules that stay unapproved

These questions sit inside the gate. Preparation work must not freeze an answer for them.

| Question | Where it belongs |
|---|---|
| Are the draft required fields still required while the mapped columns remain nullable? | Wire validation. `eng001_0003` stays uncreated until a real backfill precheck passes. |
| Are `author` and `committer` required objects while name, email, and provider user id stay optional? | Commit validation, inside the unapproved required-field set. |
| Are the draft enum sets for `visibility`, pull-request `state`, changed-file `status`, review `state`, and `patch_availability` closed? | Validation. The columns stay unconstrained strings until the sets are approved. |
| Is a date-time without an offset invalid on input? | Validation. Existing naive database values are a separate migration concern. The offset rule is not approved. |
| Does ingestion leave `repository.is_active` unset? | Mapping. The column has no CT-03 field. |
| Do `pull_request.number` uniqueness and `references.project_id` storage stay out of the first slice? | Mapping. `number` is not a match key. `project_id` is not `task_pr_link.task_id`. |

## Open decisions outside this gate

These remain unresolved. They do not become approved because the gate above is still open, and closing the gate does not close them.

| Decision | Unresolved question | Effect on this slice |
|---|---|---|
| CT03-D04 | Which GitHub authorization mode and read scopes does Team 5 use? | Team 5 live retrieval. Team 3 stores no credentials. Fixture-driven mapping tests can proceed without it. |
| CT03-D07 | What is the initial backfill scope and reconciliation schedule? | Historical import. It uses the same future schemas and receipt rules. No historical values are invented here. |
| CT03-D09 | Are builds, workflow runs, and deployments in contract version 1? | Outside the six-entity slice. `build.py` and `deployment.py` stay empty. |
| CT03-D10 | Which Team 3 read endpoints do Teams 4 and 5 require? | Downstream reads. Not part of writing a delivery. |

## Preparation Team 3 can complete now

This work uses the current models and the synthetic draft examples. It does not open an endpoint, choose an unsettled rule, or change schema.

1. **Draft fixtures.** Add the synthetic CT-03 example payloads as fixtures labeled contract version 0.1, draft, and not evidence of an implemented endpoint. Include the six entity examples, the binary changed-file example, and the sample acknowledgment and error documents. Keep the non-UUID reference strings as examples of the unresolved form. Do not rewrite them into UUIDs.
2. **Field-mapping tests.** Assert the mapping document against the SQLAlchemy models without a database connection. Cover the renamed columns: `html_url` to `repository.url`, pull-request `body` to `description`, changed-file `path` to `file_path`, review `body` to `comments`, branch `head_sha` to `last_commit_sha`, and pull-request `created_at` and `updated_at` to `provider_created_at` and `provider_updated_at`. Assert GitHub user strings stay on `author_provider_user_id`, `committer_provider_user_id`, `author_external_id`, and `reviewer_external_id`, while `created_by`, `merged_by`, and `reviewer_id` stay UUID columns.
3. **Schema-boundary tests.** Extend the existing schema alignment checks. Assert the five scoped unique names, the absence of a branch unique constraint, required `commit.branch_id`, no `patch` column, `patch_availability` present, and no columns for `source.revision`, `delivery_id`, `connection_id`, `correlation_id`, `deleted_at`, or `source_revision`. Assert provider timestamps are timezone-aware and bookkeeping `created_at` and `updated_at` are naive. These tests already have a home beside `api/tests/unit/test_ct03_schema_alignment.py`.
4. **Pure mapping examples.** A table-driven test can turn one synthetic record dictionary into the column dictionary from the ingestion design. It uses no session and no database. It asserts where a value would go. It does not reject missing draft-required fields, does not classify enums, and does not return an HTTP status.
5. **Parent-resolution fixtures, expected results deferred.** Store the parent and cross-tenant cases as fixtures with the expected outcome marked unresolved wherever D02, D03, or D05 decides it. A skipped test that names the missing decision is enough. An assertion that a specific status code is returned would invent D08.

Preparation does not include an ingestion route, authentication, a receipt or idempotency table, tombstones, patch storage, revision ordering, `eng001_0003`, enum check constraints, or a live database. Existing unit tests remain the verification for the current models until those mapping tests are added.

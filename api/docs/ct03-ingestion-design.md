# CT-03 ingestion design

CT-03 version 0.1 remains a draft wire contract. The GitHub engineering handoff requirement is approved. The endpoint, authentication, required-field set, deletion behavior, stale-revision comparison, and acknowledgment rules are not approved. This document describes how a future Team 3 importer would accept one CT-03 delivery, map it onto the current SQLAlchemy models, and acknowledge it. It does not implement that importer.

The design preserves the existing 17 tables. It adds no migration, idempotency table, tombstone, patch column, or revision column. Field placement follows `api/docs/ct03-canonical-field-mapping.md`. Example values in `CT-03-Example-Payloads.json` are synthetic review fixtures. They are not stored rows and they are not a finalized identifier format.

Team 5 owns GitHub credentials, webhook verification, pagination, and delivery state. Team 3 owns the canonical rows. This importer would not call GitHub and would not store provider credentials.

## 1. Proposed request flow

The draft proposes one entity per request:

```http
POST /internal/v1/engineering/import
```

That route is CT03-D01. It is not implemented. Batching is outside this design.

```text
Team 5 normalized delivery
  -> workload and tenant check
  -> envelope and record validation
  -> identity consistency checks
  -> parent resolution
  -> canonical field mapping
  -> persistence gate
  -> durable acknowledgment
```

1. **Receive the delivery.** The body is the common envelope in CT-03 section 7. The draft headers are `Authorization`, `Content-Type: application/json`, `Idempotency-Key`, and `X-Correlation-ID`. Header names and the workload protocol depend on CT03-D02.
2. **Authenticate the caller and bind the tenant.** Team 3 would validate workload identity, audience, import scope, and organization, then fail closed when any of those checks fail. `organization_id` in the body does not prove tenant membership. The verified workload organization and the body `organization_id` must refer to the same tenant. The final mechanism is CT03-D02. This design does not select a token format.
3. **Validate the envelope and the record.** Apply section 3. `entity_type` selects one of `repository`, `branch`, `commit`, `pull_request`, `changed_file`, or `review`. A delete `operation` stops here until CT03-D05 approves deletion. No row is removed and no tombstone is written.
4. **Check identity consistency.** The envelope `source` fields and the record identity must describe the same entity. Section 3 lists those checks. Branch and changed-file external-id formats stay unresolved under CT03-D03, so those two checks stay unspecified.
5. **Resolve parents.** Section 4. A missing or cross-tenant parent stops the flow before any child insert. The draft name for that outcome is `PARENT_NOT_READY`. The HTTP status for it is CT03-D08.
6. **Map the record.** Section 2. Mapping copies approved record fields onto existing columns. It leaves Team 1 UUID columns unset. It does not copy envelope metadata into bookkeeping timestamps.
7. **Apply the persistence gate.** Section 5. The gate refuses a write when the current schema cannot store the payload, cannot identify the row for a later retry, or cannot order it against an older delivery. Refusal happens before insert.
8. **Acknowledge only a durable outcome.** The draft acknowledgment carries `receipt_id`, `delivery_id`, `status`, canonical type, canonical id, organization, revision, `request_id`, and `correlation_id`. Status names in the draft are `applied`, `duplicate`, `ignored_stale`, `rejected`, and `quarantined`. Current tables have no receipt, delivery, fingerprint, or revision columns, so this flow cannot yet return a durable `applied`, `duplicate`, or `ignored_stale` receipt. Section 6 describes those outcomes for the later implementation. HTTP codes remain CT03-D08.

The other eleven Team 3 tables stay unchanged by this flow. A delivery does not create `task_pr_link`, `commit_pr_link`, metrics, scopes, findings, components, or analyses. `references.project_id` is accepted as an optional envelope field and is not written to `task_pr_link.task_id`.

On insert or update of a mapped row, the future importer would set that row's naive `created_at` and `updated_at` from the application clock. `observed_at`, `sent_at`, and provider event times stay out of those columns. Provider event times go only to the timezone-aware columns named in section 2.

## 2. Entity mapping

Canonical primary keys are application-generated UUIDs: `repository.repository_id`, `branch.branch_id`, `commit.commit_id`, `pull_request.pr_id`, `pr_changed_file.pr_file_id`, and `pr_review.review_id`. A future acknowledgment `canonical.id` would be that UUID rendered as a string, if CT03-D03 keeps UUID canonical ids. The draft examples use opaque strings such as `pull-request-example-42`. Those example strings are not a second key to generate.

`source.provider` is written only on the repository row, in `repository.provider`. For this contract the draft value is `github`. Child rows reach provider and organization through `repository_id` or `pr_id`.

GitHub user ids stay in the string columns below. `pull_request.created_by`, `pull_request.merged_by`, and `pr_review.reviewer_id` stay unset on this path.

### Repository

Model `Repository`, table `repository`.

| Draft record or envelope field | Column |
|---|---|
| Envelope `organization_id` | `organization_id` |
| `source.provider` | `provider` |
| `provider_repository_id` | `provider_repository_id` |
| `owner_login` | `owner_login` |
| `name` | `name` |
| `full_name` | `full_name` |
| `html_url` | `url` |
| `default_branch` | `default_branch` |
| `visibility` | `visibility` |
| `archived` | `archived` |
| `disabled` | `disabled` |
| `provider_created_at` | `provider_created_at` |
| `provider_updated_at` | `provider_updated_at` |

`is_active` has no CT-03 field. The importer leaves it unset. Match key when all three columns are present: `(organization_id, provider, provider_repository_id)`, which is `uq_repository_org_provider_external`. `uq_repository_org_full_name` also applies to `(organization_id, full_name)`.

### Branch

Model `Branch`, table `branch`.

| Draft field | Column |
|---|---|
| Parent repository | Required `repository_id` |
| `name` | `name` |
| `head_sha` | `last_commit_sha` |
| `is_default` | `is_default` |
| `protected` | `protected` |
| `provider_updated_at` | `provider_updated_at` |

`provider_repository_id` is not copied onto the branch. The envelope external id, illustrated as `101001:refs/heads/main`, is not stored. There is no unique constraint on `(repository_id, name)`.

### Commit

Model `Commit`, table `commit`.

| Draft field | Column |
|---|---|
| Parent repository | Required `repository_id` |
| `sha` | `sha` |
| `parent_shas` | `parent_shas` as JSON |
| `message` | `message` |
| `author.name` | `author_name` |
| `author.email` | `author_email` |
| `author.provider_user_id` | `author_provider_user_id` |
| `committer.name` | `committer_name` |
| `committer.email` | `committer_email` |
| `committer.provider_user_id` | `committer_provider_user_id` |
| `authored_at` | `authored_at` |
| `committed_at` | `committed_at` |
| `html_url` | `html_url` |

An empty `parent_shas` array is the draft root-commit shape and would be stored as an empty JSON list. Parent SHAs are not foreign keys, and the importer would not require those commit rows to exist.

`branch_id` is required by the current model. The CT-03 commit record has no branch. The importer has no approved source for `branch_id`.

Match key when `sha` is present: `(repository_id, sha)`, which is `uq_commit_repository_sha`.

### Pull request

Model `PullRequest`, table `pull_request`.

| Draft field | Column |
|---|---|
| Parent repository | Required `repository_id` |
| `provider_pull_request_id` | `provider_pull_request_id` |
| `number` | `number` |
| `title` | `title` |
| `body` | `description` |
| `state` | `state` |
| `draft` | `draft` |
| `source_branch` | `source_branch` |
| `target_branch` | `target_branch` |
| `head_sha` | `head_sha` |
| `base_sha` | `base_sha` |
| `author_external_id` | `author_external_id` |
| `created_at` | `provider_created_at` |
| `updated_at` | `provider_updated_at` |
| `closed_at` | `closed_at` |
| `merged_at` | `merged_at` |
| `merge_commit_sha` | `merge_commit_sha` |
| `html_url` | `html_url` |

`source_branch` and `target_branch` stay strings. The importer would not look up or create `branch` rows for them. `head_sha`, `base_sha`, and `merge_commit_sha` stay strings and are not foreign keys to `commit`. `number` is not the match key. Match key: `(repository_id, provider_pull_request_id)`, which is `uq_pull_request_repository_provider_pr`.

### Changed file

Model `PrChangedFile`, table `pr_changed_file`.

| Draft field | Column |
|---|---|
| Parent pull request | Required `pr_id` |
| `path` | `file_path` |
| `previous_path` | `previous_path` |
| `status` | `status` |
| `additions` | `additions` |
| `deletions` | `deletions` |
| `changes` | `changes` |
| `patch_availability` | `patch_availability` |
| `patch` | No column |

`provider_repository_id` and `provider_pull_request_id` are reached through `pr_id`, then `pull_request.repository_id`. The envelope external id, illustrated as `2042001:src/security/tenant_context.py`, is not stored. There is no unique constraint on `(pr_id, file_path)`. `is_important` has no CT-03 field and stays unset. `patch_availability` is stored as text. A null availability is not an empty patch.

### Review

Model `PrReview`, table `pr_review`.

| Draft field | Column |
|---|---|
| Parent pull request | Required `pr_id` |
| `provider_review_id` | `provider_review_id` |
| `reviewer_external_id` | `reviewer_external_id` |
| `state` | `state` |
| `body` | `comments` |
| `commit_sha` | `commit_sha` |
| `submitted_at` | `submitted_at` |
| `html_url` | `html_url` |

`commit_sha` is not a foreign key. The importer would not require a `commit` row. Match key: `(pr_id, provider_review_id)`, which is `uq_pr_review_pr_provider_review`.

## 3. Validation

CT-03 section 8 says Team 3 must approve required fields, nullable fields, deletion, stale revision, and canonical mapping before implementation. Every draft requirement below is therefore marked **not approved**. Storage widths are existing model limits. They are not CT-03 length limits. The draft does not define numeric minima, maxima, or payload-size limits, and this design does not invent them.

Shared type rules for a future validator:

- JSON types must match the draft type. A string is not accepted in place of a boolean, integer, array, or date-time.
- A date-time written to a timezone-aware column must include an offset. The draft gives no interpretation for a date-time without an offset.
- Enum values are stored as strings. The current schema has no check constraints. Membership in the draft sets is not approved until those sets are approved.
- The draft says unknown fields are rejected unless Team 3 later agrees to extension handling. That rejection rule itself awaits agreement.
- Values that cannot fit the existing column fail validation. The importer must not truncate them. Widths: organization and provider ids `String(255)`; `repository.provider` and the enum-like strings `String(50)`; repository `url` `String(500)`; `default_branch` `String(100)`; `branch.name` and pull-request branch names `String(255)`; SHAs `String(100)`; `file_path` and `previous_path` `String(500)`; pull-request `title` `String(500)`. Commit `html_url`, pull-request `html_url`, review `html_url`, `message`, pull-request `description`, and review `comments` are `Text`.
- `parent_shas` is a JSON array of strings, not a PostgreSQL array.

### Envelope

| Field | Draft type | Draft requirement | Approval |
|---|---|---|---|
| `schema_version` | string | Required. Initial draft value `1`. | Not approved |
| `organization_id` | string | Required | Not approved. Opaque string, not a foreign key. |
| `connection_id` | string | Required | Not approved. No column. |
| `delivery_id` | string | Required | Not approved. No column. |
| `correlation_id` | string | Required | Not approved. No column. |
| `entity_type` | enum | Required. Six names in section 1. | Not approved |
| `operation` | enum | Required. `upsert` or `delete`. | Not approved. Delete behavior is CT03-D05. |
| `source.provider` | string | Required. `github` for this contract. | Not approved |
| `source.account_id` | string | Required | Not approved. No column. |
| `source.external_id` | string | Required | Not approved. Stored only where section 2 has a provider id or SHA. |
| `source.parent_external_id` | string or null | Conditional | Not approved. See section 4. |
| `source.revision` | string | Required | Not approved. No column. Comparison rule is CT03-D05. |
| `references.project_id` | string or null | Optional | Not approved. No column. |
| `references.repository_id` | string or null | Conditional | Not approved. See section 4 and CT03-D03. |
| `references.pull_request_id` | string or null | Conditional | Not approved. See section 4 and CT03-D03. |
| `record` | object | Required for upsert | Not approved |
| `observed_at` | date-time | Required | Not approved. No column. |
| `sent_at` | date-time | Required | Not approved. No column. |

Proposed consistency checks, all waiting on approval:

- `source.provider` is `github`.
- For a repository, `source.external_id` equals `record.provider_repository_id`, and `source.parent_external_id` is null.
- For a commit, `source.external_id` equals `record.sha`, and `source.parent_external_id` equals `record.provider_repository_id`.
- For a pull request, `source.external_id` equals `record.provider_pull_request_id`, and `source.parent_external_id` equals `record.provider_repository_id`.
- For a review, `source.external_id` equals `record.provider_review_id`, and `source.parent_external_id` equals `record.provider_pull_request_id`.
- Branch and changed-file `source.external_id` formats are not checked until CT03-D03 defines them. The examples join parent id, a colon, and a ref or path. A path may contain a colon, so this design does not define a split rule.
- `Idempotency-Key` and `delivery_id` are both present in the draft. Whether they must be equal is an open question in section 8.

### Repository record

| Field | Draft type | Draft requirement | Approval |
|---|---|---|---|
| `provider_repository_id` | string | Required | Not approved |
| `owner_login` | string | Required | Not approved |
| `name` | string | Required | Not approved |
| `full_name` | string | Required | Not approved |
| `html_url` | string | Required | Not approved. Stored in `url`. |
| `default_branch` | string or null | Optional | Not approved. Column is shorter than `branch.name`. |
| `visibility` | enum `public`, `private`, `internal` | Required | Value set not approved |
| `archived` | boolean | Required | Not approved |
| `disabled` | boolean | Required | Not approved |
| `provider_created_at` | date-time or null | Optional | Not approved |
| `provider_updated_at` | date-time | Required | Not approved |

### Branch record

| Field | Draft type | Draft requirement | Approval |
|---|---|---|---|
| `provider_repository_id` | string | Required | Not approved. Used to resolve the parent, not stored on the branch. |
| `name` | string | Required | Not approved |
| `head_sha` | string | Required | Not approved |
| `is_default` | boolean | Required | Not approved |
| `protected` | boolean or null | Optional | Not approved |
| `provider_updated_at` | date-time | Required | Not approved |

The draft says a branch name is unique within its repository. The table does not enforce that. Uniqueness is CT03-D05.

### Commit record

| Field | Draft type | Draft requirement | Approval |
|---|---|---|---|
| `provider_repository_id` | string | Required | Not approved. Parent resolution only. |
| `sha` | string | Required | Not approved. Draft says a full provider SHA. No character pattern is approved. |
| `parent_shas` | array of strings | Required. Empty for a root commit. | Not approved |
| `message` | string | Required | Not approved |
| `author` | object | Required | Not approved. Inner nullability is unresolved. |
| `author.name` | string | "when available" | Not approved |
| `author.email` | string | "when available" | Not approved |
| `author.provider_user_id` | string | "when available" | Not approved |
| `committer` | object | Required | Not approved. Same inner uncertainty as `author`. |
| `committer.name`, `email`, `provider_user_id` | string | "when available" | Not approved |
| `authored_at` | date-time or null | Optional | Not approved |
| `committed_at` | date-time | Required | Not approved |
| `html_url` | string | Required | Not approved |

### Pull-request record

| Field | Draft type | Draft requirement | Approval |
|---|---|---|---|
| `provider_repository_id` | string | Required | Not approved. Parent resolution only. |
| `provider_pull_request_id` | string | Required | Not approved |
| `number` | integer | Required | Not approved. No approved range. Not a unique key. |
| `title` | string | Required | Not approved |
| `body` | string or null | Optional | Not approved. Size and sensitive-data policy are open. Stored in `description`. |
| `state` | enum `open`, `closed` | Required | Value set not approved |
| `draft` | boolean | Required | Not approved |
| `source_branch` | string | Required | Not approved |
| `target_branch` | string | Required | Not approved |
| `head_sha` | string | Required | Not approved |
| `base_sha` | string or null | Optional | Not approved |
| `author_external_id` | string or null | Optional | Not approved |
| `created_at` | date-time | Required | Not approved. Maps to `provider_created_at`. |
| `updated_at` | date-time | Required | Not approved. Maps to `provider_updated_at`. |
| `closed_at` | date-time or null | Optional | Not approved |
| `merged_at` | date-time or null | Optional | Not approved |
| `merge_commit_sha` | string or null | Optional | Not approved |
| `html_url` | string | Required | Not approved |

### Changed-file record

| Field | Draft type | Draft requirement | Approval |
|---|---|---|---|
| `provider_repository_id` | string | Required | Not approved. Parent resolution only. |
| `provider_pull_request_id` | string | Required | Not approved. Parent resolution only. |
| `path` | string | Required | Not approved |
| `previous_path` | string or null | Optional | Not approved |
| `status` | enum `added`, `modified`, `removed`, `renamed`, `copied`, `changed`, `unchanged` | Required | Value set not approved |
| `additions` | integer | Required | Not approved. No approved range. |
| `deletions` | integer | Required | Not approved. No approved range. |
| `changes` | integer | Required | Not approved. No approved range. |
| `patch_availability` | enum `available`, `truncated`, `binary`, `not_available`, `not_requested` | Required | Value set not approved |
| `patch` | string or null | Optional | Not approved. No column. CT03-D06. |

`truncated`, `binary`, and `not_available` stay explicit availability values. The importer must not treat them as an empty successful patch, and it must not invent patch text.

### Review record

| Field | Draft type | Draft requirement | Approval |
|---|---|---|---|
| `provider_repository_id` | string | Required | Not approved. Parent resolution only. |
| `provider_pull_request_id` | string | Required | Not approved. Parent resolution only. |
| `provider_review_id` | string | Required | Not approved |
| `reviewer_external_id` | string or null | Optional | Not approved |
| `state` | enum `approved`, `changes_requested`, `commented`, `dismissed`, `pending` | Required | Value set not approved |
| `body` | string or null | Optional | Not approved. Size and sensitive-data policy are open. Stored in `comments`. |
| `commit_sha` | string or null | Optional | Not approved |
| `submitted_at` | date-time or null | Optional | Not approved |
| `html_url` | string or null | Optional | Not approved |

## 4. Parent resolution

Lookup is always inside the verified organization. A canonical id from `references` is used only when it parses as a UUID, the row exists, and the row belongs to that organization. The example ids `repository-example-01` and `pull-request-example-42` are not UUIDs. Until CT03-D03 settles canonical ids, those example references do not resolve against the current primary keys.

If a reference id and a provider id disagree, the delivery stops before a write. The draft status closest to that case is `quarantined` or `rejected`. Which one applies is not approved.

PostgreSQL unique constraints treat nulls as distinct. A parent lookup that omitted `organization_id`, `provider`, or the provider id could match the wrong row or match nothing. The resolver requires those identity fields to be present even though the columns are still nullable.

### Branch, commit, and pull request

The parent is a repository.

1. Read `record.provider_repository_id`. For these three entity types the examples set `source.parent_external_id` to that same repository provider id. The contract text only says the parent id is a provider parent such as a repository or pull request, so this equality is a proposed check, not an approved rule.
2. If `references.repository_id` is present, load `repository` by `repository_id`. Require `organization_id`, `provider`, and `provider_repository_id` to match the delivery.
3. If `references.repository_id` is absent, load by `(organization_id, provider, provider_repository_id)`.
4. Zero matches: stop. The draft retryable outcome is `PARENT_NOT_READY`. The importer does not create a repository from a child payload.
5. More than one match: stop and quarantine. The scoped unique constraint should prevent this once the identity columns are populated. Duplicate null-identity rows can still exist from earlier data.

The resolved `repository.repository_id` becomes `branch.repository_id`, `commit.repository_id`, or `pull_request.repository_id`.

### Commit branch

After the repository is resolved, `commit.branch_id` is still required. The commit payload does not identify a branch. Resolving a branch from `head_sha`, from the repository default branch, or by creating a branch would invent a relationship the draft does not state. Until CT03-D05 decides whether `branch_id` stays required, commit persistence stops at this gate.

### Changed file and review

The parent is a pull request, and that pull request's repository must be the repository named by `record.provider_repository_id`.

1. Resolve the repository with the same rules as above, using `record.provider_repository_id` and, when present, `references.repository_id`.
2. In the examples, `source.parent_external_id` equals `record.provider_pull_request_id`. That equality is proposed, not approved.
3. If `references.pull_request_id` is present, load `pull_request` by `pr_id`. Require `repository_id` and `provider_pull_request_id` to match the resolved repository and the record.
4. If `references.pull_request_id` is absent, load by `(repository_id, provider_pull_request_id)`.
5. Zero matches: stop with the same parent-not-ready behavior. The importer does not create a pull request from a changed-file or review payload.
6. The resolved `pr_id` becomes `pr_changed_file.pr_id` or `pr_review.pr_id`.

`last_commit_sha`, pull-request branch names, and `pr_review.commit_sha` do not participate in parent resolution.

### Proposed send order

The draft asks Team 5 to send a repository before its branches, commits, and pull requests when the parent mapping is unknown, and to send a pull request before its changed files and reviews. Team 3 still treats a missing parent as not ready. Arrival order is not a substitute for the lookup above.

## 5. What can be persisted now

"Has a column" means the current model can hold the value. It does not mean a future endpoint should write it before the blocking decisions in section 8.

### Values the current columns can hold

- Repository identity and metadata in section 2, including envelope `organization_id` and `source.provider` on that row only.
- Branch metadata, once a repository parent exists.
- Commit metadata other than a branch, once a repository parent exists, including `parent_shas` as JSON.
- Pull-request metadata in section 2, with `created_by` and `merged_by` left unset.
- Changed-file metadata other than `patch`, once a pull-request parent exists, with `is_important` left unset.
- Review metadata in section 2, with `reviewer_id` left unset.
- Timezone-aware provider timestamps listed in the mapping document.
- Naive bookkeeping `created_at` and `updated_at` set by Team 3.

### Values and behaviors the current schema cannot complete

- Envelope fields with no column: `schema_version`, `connection_id`, `delivery_id`, `correlation_id`, `entity_type`, `operation`, `source.account_id`, `source.revision`, `references.project_id`, `observed_at`, and `sent_at`.
- Branch composite external id and changed-file composite external id.
- `patch` text. A delivery with a non-null `patch` cannot be stored completely. The importer must not drop the text and still report the delivery applied. Until CT03-D06, that delivery stops before a write.
- Delete, tombstones, and force-push history.
- A stored receipt, request fingerprint, or canonical revision.
- Idempotent upsert of a branch, because `(repository_id, name)` is not unique.
- Idempotent upsert of a changed file, because `(pr_id, file_path)` is not unique.
- Insert of a commit, because `branch_id` is required and the payload has no branch.
- Durable `applied`, `duplicate`, and `ignored_stale` acknowledgments, because the receipt and revision are not stored.
- Builds, workflow runs, and deployments. Those stay outside this slice under CT03-D09.

Scoped unique constraints on repository, commit, pull request, and review can reject a second non-null identity. They cannot by themselves tell a retry of the same delivery from a different body, and they cannot detect a stale revision.

## 6. Duplicate deliveries and stale updates

Delivery is at-least-once in the draft. This design does not claim exactly-once processing, and it does not implement either behavior. Both require CT03-D03, CT03-D05, and CT03-D08, plus a future receipt store that is out of scope here.

### Duplicate delivery

The draft idempotency scope is Team 5 producer, organization, connection, and `delivery_id`. The same scope and the same request fingerprint return the previous receipt with status `duplicate` and the same canonical id. Team 5 may then advance its checkpoint. A new `delivery_id` is not created for a retry of an uncertain request.

The same idempotency key with a different fingerprint is a conflict in the draft, not a second success. The proposed code is `IDEMPOTENCY_CONFLICT`. The fingerprint algorithm is not defined. This design does not choose a hash, a field list, or a canonical JSON form.

Conceptually, the receipt and the canonical write commit or roll back together. A crash after the row is stored and before Team 5 records a checkpoint is resolved by retrying the same delivery id and returning the stored receipt. It is not resolved by inserting another canonical row.

None of that can be recorded on the 17 tables. Implementing upsert without a receipt would make a retry depend on unique constraints alone, which is the wrong outcome for branches, changed files, and conflicting bodies.

### Stale update

The draft says out-of-order provider events happen, and Team 3 uses `source.revision` and provider timestamps to ignore stale state. The comparison function is not defined. `source.revision` is a string. The examples use timestamps, SHAs, and labels such as `pr-2042001-updated-20261029T061500Z`. Those forms do not share one sort order. Provider timestamps are not, by themselves, an approved total order.

The acknowledgment example also uses a canonical `revision` value, `pr-revision-08`, that differs from the request `source.revision`. Whether Team 3 echoes `source.revision` or issues its own revision is unresolved.

Until that rule and a stored revision exist, a future importer must not overwrite a row just because a delivery arrived later, and it must not return `ignored_stale`. The conceptual outcome, once approved, is: compare the incoming revision with the stored revision using the approved rule; when the stored revision is newer, leave the row unchanged and return `ignored_stale` with the current canonical id and revision.

Force-push, branch-head rewrite, and deletion stay under CT03-D05. This design does not choose an ordering or a tombstone for them.

### Proposed statuses that remain unimplemented

| Draft status | Conceptual result | Why it waits |
|---|---|---|
| `applied` | One canonical row was created or updated, and a receipt was stored. | No receipt column or table. Update-in-place needs the stale rule. |
| `duplicate` | Prior receipt returned for the same fingerprint. | No receipt store and no fingerprint rule. |
| `ignored_stale` | Row left unchanged because a newer revision is stored. | No revision column and no comparison rule. |
| `rejected` | Validation, tenant, or contract failure. No checkpoint advance. | Field requirements and error codes are unapproved. |
| `quarantined` | Ambiguous mapping. Team 5 pauses that scope. | Parent-conflict and identity-format rules are unapproved. |

## 7. Acceptance tests for a future endpoint

These tests belong to a later implementation. They are not present in the current suite. Tests that need an unsettled decision should fail closed, or stay skipped, until that decision is approved. Synthetic fixtures from the CT-03 examples are the intended inputs. Webhook signature checks, GitHub pagination, and credential storage remain Team 5 tests. Team 3's importer tests start from an already normalized delivery.

### Mapping and validation

- A repository upsert writes `html_url` to `repository.url`, `organization_id` to `repository.organization_id`, and `source.provider` to `repository.provider`, and leaves `is_active` unset.
- A pull-request upsert writes `body` to `description`, `created_at` to `provider_created_at`, and `updated_at` to `provider_updated_at`. Naive `created_at` and `updated_at` differ from those provider times.
- `author_external_id` is stored on `pull_request.author_external_id`. `created_by` and `merged_by` stay unset.
- A review upsert writes `body` to `comments` and `reviewer_external_id` to `reviewer_external_id`. `reviewer_id` stays unset.
- A commit with an empty `parent_shas` array stores a JSON list. Parent SHAs do not require commit rows.
- A changed file writes `path` to `file_path` and stores `patch_availability` of `binary` with a null patch. `is_important` stays unset.
- A changed file with non-null `patch` text is refused before insert, and no `pr_changed_file` row is created, until CT03-D06 approves patch storage.
- `truncated`, `binary`, and `not_available` remain stored as those availability strings when the rest of the record is eligible to persist.
- Unknown envelope or record fields are rejected once that rule is approved.
- A date-time without an offset is rejected.
- A string longer than the destination column is rejected and is not truncated.
- Each draft enum rejects a value outside its set once that set is approved.
- `references.project_id` does not create a `task_pr_link`.
- `operation` `delete` does not remove a row and does not write a tombstone.

### Tenancy and parents

- Two organizations may import the same `provider_repository_id` and receive two `repository` rows.
- A child whose `references.repository_id` belongs to another organization is rejected, and no child row is written.
- A branch, commit, or pull request whose repository provider id matches no row in that organization creates no child row.
- A changed file or review whose pull request matches no row creates no child row.
- A present `references.repository_id` that disagrees with `provider_repository_id` creates no row.
- A present `references.pull_request_id` that disagrees with `provider_pull_request_id` or with the resolved repository creates no row.
- Pull-request `source_branch` and `target_branch` do not create `branch` rows.
- Review `commit_sha` and branch `head_sha` do not create `commit` rows.
- A commit delivery does not invent `branch_id`. While `branch_id` remains required, no `commit` row is written.

### Duplicates, conflicts, and stale events

These tests require the receipt and revision decisions. Until then, the endpoint is not available to satisfy them.

- Replaying the same delivery id and fingerprint returns `duplicate`, the original canonical UUID, and the original receipt, with one canonical row.
- The same delivery id and a different body return the conflict outcome and leave the stored row unchanged.
- A later pull-request close followed by an older pull-request update leaves the newer approved revision in place and returns `ignored_stale`.
- A branch head rewrite follows the approved force-push rule and does not create a second branch row once branch identity is unique.
- Concurrent retries of one new repository delivery result in one row and one receipt.
- A crash after the canonical commit and before the caller records a checkpoint is recovered by retrying the same delivery id, without a second row.

### Contract acceptance that stays outside this slice

- Invalid webhook signature, revoked GitHub access, partial provider pagination, and GitHub rate-limit backoff are Team 5 connector tests.
- Workload-identity failure, admission limits, and retry headers wait on CT03-D02 and CT03-D08.
- Credential and patch redaction tests must show that logs and errors omit authorization material and unsaved patch text. The exact log schema is not defined here.
- Build, deployment, and canonical read-endpoint tests wait on CT03-D09 and CT03-D10.

## 8. Questions before implementation

Team 5 and the technical coordinator need to answer these before an endpoint, migration, or receipt store is built. CT-03 section 16 already records D01 through D10. The questions below are the decisions that block this design.

| Id | Question | Blocks |
|---|---|---|
| CT03-D01 | Is `POST /internal/v1/engineering/import` the Team 3 ingestion route, with one entity per request? | The flow in section 1. |
| CT03-D02 | Which workload identity, audience, and organization proof does Team 3 validate? | Tenant binding. Body `organization_id` cannot prove tenancy alone. |
| CT03-D03 | Do canonical ids remain UUIDs? What is the exact branch external id, the exact changed-file external id, and the acknowledgment `canonical.revision`? | Parent references, idempotent identity, and acknowledgments. Example reference ids are not UUIDs. |
| CT03-D04 | Which GitHub authorization mode and read scopes does Team 5 use? | Team 5 retrieval. Team 3 still stores no credentials. |
| CT03-D05 | How are stale revisions compared? What is a request fingerprint? How do delete, force-push, and branch rewrite work? Does `commit.branch_id` stay required? Does `(repository_id, name)` become unique? Does `(pr_id, file_path)` become unique? | Commits, branch and changed-file upserts, `ignored_stale`, and deletion. |
| CT03-D06 | May patch text be stored, and under what size, redaction, classification, and retention rules? | Any changed-file delivery that includes `patch`. |
| CT03-D07 | What is the initial backfill scope and reconciliation schedule? | Historical import. The same future schema and idempotency rules would apply. No historical values are invented here. |
| CT03-D08 | Which HTTP statuses, error codes, retry limits, and admission limits are final? | `PARENT_NOT_READY`, `IDEMPOTENCY_CONFLICT`, validation failures, and `Retry-After`. |
| CT03-D09 | Are builds, workflow runs, and deployments in contract version 1? | Out of this slice. `build.py` and `deployment.py` stay empty. |
| CT03-D10 | Which Team 3 read APIs must exist for Teams 4 and 5? | Downstream reads. Not part of ingestion. |

Additional questions that sit inside those decisions:

- Must `Idempotency-Key` equal `delivery_id`?
- For branch, commit, and pull request, must `source.parent_external_id` equal `record.provider_repository_id`?
- For changed file and review, must `source.parent_external_id` equal `record.provider_pull_request_id`?
- When both a canonical reference and a provider id are present, which mismatch result is `rejected` and which is `quarantined`?
- Are `author` and `committer` objects required while their name, email, and provider user id remain optional?
- Are the draft enum sets closed?
- Are the draft required fields still required, given that the current columns are nullable and `eng001_0003` has not been created?
- Does the acknowledgment revision echo `source.revision`, or does Team 3 assign a different revision?
- Which fields enter the idempotency fingerprint, and what is the canonical byte form?
- What should the importer do with a non-null `patch` until CT03-D06 is approved? This design refuses the delivery before a write.
- Is a date-time without an offset invalid, as this design proposes?
- Should `repository.is_active` remain unset by ingestion?

## Blocking decisions

Implementation of the endpoint stays blocked. The draft contract is not finalized.

The decisions that block the first importer are:

- **CT03-D01** and **CT03-D02**: there is no approved route or tenant proof.
- **CT03-D03**: branch and changed-file external ids have no stored form, and the example canonical ids are not the UUID primary keys in the models.
- **CT03-D05**: `source.revision` is not stored, so stale updates cannot be detected. `commit.branch_id` is required even though the commit record has no branch. Branch name and changed-file path are not unique, so retries can create extra rows. Delete and force-push behavior are unspecified.
- **CT03-D06**: non-null patch text has nowhere to go and must not be discarded silently.
- **CT03-D08**: acknowledgment and error codes are proposed only.
- **Receipt storage**: `delivery_id`, fingerprint, and `receipt_id` have no table. Duplicate detection and a durable acknowledgment cannot be completed on the current 17 tables.

Repository, pull-request, and review columns can hold a first mapped upsert once identity, revision, and receipt decisions exist. Commit insert, branch upsert, changed-file upsert, patch storage, deletion, and stale ignore cannot be implemented correctly on the schema as it stands.

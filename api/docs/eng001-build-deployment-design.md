# ENG-001 build and deployment design assessment

Date: 2026-11-02. Source of requirements: `Nexora_Team3_Engineering_Productivity_Change_Intelligence_Spec`, 1 October 2026, page 6 (ENG-001) and page 20 (final deliverables).

The tables described here are implemented by Alembic revision `eng001_0008`. See `api/docs/eng001-build-deployment-implementation.md`. The live Neon database has not been upgraded. One addition beyond the first column list: a vendor id requires a provider name, so the repository-scoped unique index does not treat a null provider as a distinct key.

**Proposed** means a Team 3 design choice. The specification does not list columns for Build or Deployment. Those columns are not confirmed Team 5 or Team 4 fields.

## What the specification requires

Page 6 says ENG-001 creates canonical engineering entities that do not depend directly on GitHub, GitLab, Jira, or any single vendor. Team 5 connectors normalize vendor data. Team 3 builds intelligence on the canonical entities. The five named entities are:

- Canonical Repository
- Canonical Commit
- Canonical Pull Request
- Canonical Build
- Canonical Deployment

Page 3 and page 5 draw one engineering chain:

`Employee → Team → Project → Task → Repository → Branch → Commit → Pull Request → Build → Deployment`

Page 5 says Team 3 owns that engineering portion. The next hop is `Service → Incident → RCA`, where Team 3 and Team 4 connect. The resolution direction drawn there is `Incident → Deployment → PR → Commit → Task → Team`.

Page 9 lists Deployment Frequency and Lead Time among productivity measures. It does not define the formula or the columns used to calculate them.

Page 17 lists Team 4 as providing and consuming Deployment, Service, and Incident, used for change-to-deployment and deployment-to-incident. Page 17 does not define a deployment schema.

Page 20 lists Builds, Deployments, Build ID, and Deployment ID among Team 3 deliverables and integration-contract identifiers.

The specification gives field lists for a repository (page 7) and a pull request (page 8). It gives no field list, status enum, or cardinality for Build or Deployment.

## What is implemented

Alembic head in code is `eng001_0008`. Twenty-four Team 3 tables exist. Repository, commit, pull request, build, and deployment are implemented. `deployment_metrics` and `incident_pr_link` remain absent. The initial migration states that those two ERD tables were excluded. Service, incident, and RCA are not tables.

CT-03 version 0.1 is a draft GitHub handoff. It does not supply a build or deployment payload. This assessment does not treat it as an approved contract and does not assume Team 5 can send either entity today.

## Gap against ENG-001

| Page 6 entity | Implementation |
|---|---|
| Canonical Repository | Implemented as `repository`. Page 7 also draws `project_id`. The current column is absent. That difference is outside the two missing entities. |
| Canonical Commit | Implemented as `commit` |
| Canonical Pull Request | Implemented as `pull_request` |
| Canonical Build | Implemented as `build`, `build_commit`, and `build_pull_request` |
| Canonical Deployment | Implemented as `deployment` |

Page 20's Build ID and Deployment ID are `build_id` and `deployment_id`. Deployment Frequency and Lead Time are still undefined and are not calculated.

## Ownership

| Concern | Reading of the specification | Proposed Team 3 boundary |
|---|---|---|
| Canonical build and deployment records | Named as Team 3 ENG-001 entities and page 20 deliverables | Team 3 stores them |
| Vendor connection and payload delivery | Team 5 owns connectors (pages 6 and 15) | Team 3 stores provider ids as strings when a payload exists. No payload is specified today |
| Service, incident, RCA | Page 5 places these after Deployment, on the Team 4 side of the graph | Not Team 3 tables. A future Team 4 incident may cite `deployment_id`. Team 3 does not store that incident |
| Page 17 "Team 4 provides/consumes Deployment" | The same page also gives Team 3 the engineering chain through Deployment | Proposed reading: Team 3 owns the canonical row. Team 4 consumes its id. This is not a confirmed Team 4 schema |

## Proposed Build

`build` is a new Team 3 table. It is not implemented.

| Column | Type | Null | Why it is proposed |
|---|---|---|---|
| `build_id` | uuid | No | Primary key. Page 20's Build ID. Application `uuid4`, same as the other Team 3 keys |
| `repository_id` | uuid | No | Foreign key to `repository`. The graph places Build on a repository's engineering chain |
| `provider` | varchar(50) | Yes | Vendor name. Same storage width as `repository.provider`. Keeps the row usable for GitHub Actions, GitLab, or another vendor |
| `provider_build_id` | varchar(255) | Yes | Vendor id. Not the UUID primary key. Same separation as `provider_repository_id` |
| `status` | varchar(50) | Yes | Provider-independent lifecycle label. No check constraint and no closed list |
| `started_at` | timestamptz | Yes | When the build started, if the source reports it |
| `finished_at` | timestamptz | Yes | When the build finished, if the source reports it |
| `url` | text | Yes | Vendor HTML URL, matching `commit.html_url` |
| `created_at`, `updated_at` | timestamp | Yes | Team 3 bookkeeping, naive, matching the current tables |

Proposed identity: unique `(repository_id, provider, provider_build_id)` where `provider_build_id` is not null. Two builds with a null vendor id are allowed.

The specification does not name these columns. They follow the repository and pull-request pattern already on pages 7 and 8 (`id`, `provider`, `external_id`, `status`, timestamps) and the current CDM rule that vendor ids are strings.

### How a build relates to repository, commit, and pull request

Proposed, because the drawn chain is not a cardinality rule:

| Relationship | Shape | Rule |
|---|---|---|
| Repository | Many builds, one repository | `repository_id` required |
| Commit | Many-to-many through `build_commit` | A build may name zero, one, or many commits. A commit may be named by many builds. Unique `(build_id, commit_id)` |
| Pull request | Many-to-many through `build_pull_request` | A build may name zero, one, or many pull requests. Unique `(build_id, pr_id)` |

`build_commit` and `build_pull_request` hold only the two foreign keys, a UUID primary key, and `created_at`. They do not copy commit or pull-request bodies.

A linear reading of page 5 would put exactly one pull request and one commit on each build. That reading is not stated as a constraint. The link tables avoid it. A build of a branch with no pull request is valid. A build with no recorded commit is valid until a source supplies one.

## Proposed Deployment

`deployment` is a new Team 3 table. It is not implemented.

| Column | Type | Null | Why it is proposed |
|---|---|---|---|
| `deployment_id` | uuid | No | Primary key. Page 20's Deployment ID |
| `repository_id` | uuid | No | Foreign key to `repository` |
| `build_id` | uuid | Yes | Foreign key to `build`. Not unique, so one build may be deployed more than once |
| `commit_id` | uuid | Yes | Foreign key to `commit`. The deployed commit when a build row is absent or not the chosen reference |
| `provider` | varchar(50) | Yes | Vendor name |
| `provider_deployment_id` | varchar(255) | Yes | Vendor id, distinct from `deployment_id` |
| `environment_name` | varchar(255) | Yes | Environment label such as a vendor environment name. Not a Team 4 service |
| `status` | varchar(50) | Yes | Provider-independent lifecycle label. No check constraint |
| `started_at` | timestamptz | Yes | Start, when reported |
| `finished_at` | timestamptz | Yes | Finish, when reported. Available later for Lead Time and Deployment Frequency. The specification does not define those formulas |
| `url` | text | Yes | Vendor URL |
| `created_at`, `updated_at` | timestamp | Yes | Bookkeeping |

Proposed identity: unique `(repository_id, provider, provider_deployment_id)` where `provider_deployment_id` is not null.

### How a deployment relates to build, commit, repository, and environment

| Relationship | Proposed shape |
|---|---|
| Repository | Required. Many deployments per repository |
| Build | Optional. Many deployments may point at one build. `build_id` is not unique |
| Commit | Optional direct foreign key. If both `build_id` and `commit_id` are set, each must belong to the same `repository_id`. The commit on the deployment is not required to equal a commit linked from the build |
| Environment | `environment_name` is a string on the deployment. There is no environment table. The specification does not define environments. The column exists so two deployments of one build can be told apart without inventing a Team 4 service |
| Pull request | No direct foreign key. Reach a pull request through `build_pull_request` or through `commit_pr_link` |
| Incident, service, RCA | No columns |

Page 5's resolution arrow from Deployment back to a pull request is satisfied by those existing and proposed links. It does not require a `deployment.pr_id` column.

## Lifecycle and status

Page 7 uses `status` on a repository and page 8 uses `status` on a pull request. Neither page gives the allowed values. Build and deployment use the same idea.

Proposed rule: `status` is a nullable string. Writers store a short provider-independent word. The database does not check it. Examples that are not a closed list: for a build, `queued`, `running`, `succeeded`, `failed`, `cancelled`; for a deployment, `pending`, `in_progress`, `succeeded`, `failed`. A vendor status that does not match an example is still stored. Mapping from a vendor word to that label is a later ingestion concern. Team 5 has not defined that mapping.

`started_at` and `finished_at` are nullable provider times with an offset, consistent with the current provider timestamps. They are not a substitute for `status`.

## What is available now, and what is not

| Information | Status |
|---|---|
| Repository, commit, and pull request rows to attach later | Implemented |
| Canonical `build_id` and `deployment_id` | Not implemented |
| Team 5 build or deployment payload, external id, or status list | Not specified. CT-03 v0.1 does not include them |
| Team 4 service, incident, and RCA records | Out of Team 3. Not designed here |
| Deployment Frequency and Lead Time formulas | Named on page 9. Not defined. Not calculated by storing these rows |
| `repository.project_id` from page 7 | Not in the current model. Not added by this proposal |

Team 3 can create the tables before a Team 5 contract exists. Ingestion stays absent until that contract exists. Empty tables still give Team 4 and the rest of Nexora a stable Build ID and Deployment ID once rows are written by a later import.

## Impact on existing entities

No change is required to the twenty current tables for this proposal. New foreign keys point from the new tables into `repository`, `commit`, `pull_request`, and `build`.

| Existing entity | Impact |
|---|---|
| `repository` | One-to-many builds and deployments. No new column |
| `commit` | Optional membership in `build_commit`. Optional `deployment.commit_id`. `commit_branch` stays the branch membership |
| `pull_request` | Optional membership in `build_pull_request`. No new column |
| `task_pr_link` | Unchanged. A task reaches a deployment only through the pull request and then a build or commit link |
| `pr_metrics` | Unchanged. Deployment Frequency is not a new metrics table in this proposal |
| `ingestion_receipt` | Unchanged. A later import could store `entity_type` `build` or `deployment`. That behavior is not specified |
| Team 4 | No incident or service table is added |

`commit.branch_id` remains the non-authoritative leftover described in the design review. Build membership does not use it.

## Proposed ERD

Solid lines would be Team 3 foreign keys. They are not in the database. The current twenty-table diagram is otherwise unchanged. Service, incident, and RCA are omitted.

```mermaid
erDiagram
  repository ||--o{ build : contains
  repository ||--o{ deployment : contains
  build ||--o{ build_commit : records
  commit ||--o{ build_commit : "built as"
  build ||--o{ build_pull_request : records
  pull_request ||--o{ build_pull_request : "built with"
  build ||--o{ deployment : "deployed as"
  commit ||--o{ deployment : "deployed commit"
  pull_request ||--o{ commit_pr_link : linked
  commit ||--o{ commit_pr_link : linked
```

`environment_name` is an attribute of `deployment`, not a box. A future Team 4 incident would point at `deployment_id` from outside this diagram.

## Recommendation

The proposed `build`, `build_commit`, `build_pull_request`, and `deployment` tables are sufficient to represent the two ENG-001 entities the schema does not have. They stay vendor-independent, leave Service, Incident, and RCA to Team 4, and do not require a Team 5 payload before the tables exist.

`eng001_0008` adds these tables in code. Page 6's five canonical entities are now represented. Page 20's wider deliverables, including metrics, change intelligence, and the dashboard, stay open. Deployment Frequency and Lead Time still need a definition before they can be calculated from `finished_at`. The live database is unchanged until an upgrade is approved.

# ENG-001 build and deployment implementation

Date: 2026-11-02. Revision `eng001_0008` follows `eng001_0007`. Revisions `eng001_0001` through `eng001_0007` were not modified. This revision was not executed against Neon. `neondb` remains at the revision last verified, `eng001_0002`, until an upgrade is approved.

The column list comes from `api/docs/eng001-build-deployment-design.md`. The specification names Build and Deployment and does not list their fields. Nothing in this revision is a Team 5 payload contract.

## Tables

| Table | Primary key | Role |
|---|---|---|
| `build` | `build_id` | One build in one repository |
| `build_commit` | `build_commit_id` | Build to commit, many to many |
| `build_pull_request` | `build_pull_request_id` | Build to pull request, many to many |
| `deployment` | `deployment_id` | One deployment in one repository |

`build_id` and `deployment_id` are application UUIDs. `provider_build_id` and `provider_deployment_id` are separate nullable strings.

## Provider identity

A vendor id is unique for one repository and one provider when the vendor id is present:

- `uq_build_repository_provider_external` on `(repository_id, provider, provider_build_id)` where `provider_build_id` is not null
- `uq_deployment_repository_provider_external` on `(repository_id, provider, provider_deployment_id)` where `provider_deployment_id` is not null

The same vendor id may exist in another repository, and under another provider in the same repository. Several rows may omit the vendor id.

PostgreSQL treats nulls as distinct in a unique index. A vendor id with a null provider would not be scoped. The check constraints close that gap:

- `ck_build_provider_id_requires_provider`: `provider_build_id IS NULL OR provider IS NOT NULL`
- `ck_deployment_provider_id_requires_provider`: `provider_deployment_id IS NULL OR provider IS NOT NULL`

`provider` and the vendor id are storage fields. They do not imply a GitHub Actions, GitLab, or other payload shape.

## Status and time

`status` is `varchar(50)`, nullable, with no check constraint. Example words are not a closed list. `started_at` and `finished_at` are timezone-aware and nullable. A value with no offset is rejected by the model. `created_at` and `updated_at` stay naive bookkeeping timestamps.

`finished_at` is available for a later Deployment Frequency or Lead Time calculation. Those formulas are not defined and are not computed.

## Relationships

| Link | Rule |
|---|---|
| Build to repository | Required |
| Build to commit | Optional many-to-many. Unique `(build_id, commit_id)` |
| Build to pull request | Optional many-to-many. Unique `(build_id, pr_id)` |
| Deployment to repository | Required |
| Deployment to build | Optional. Not unique |
| Deployment to commit | Optional. Not unique. Not required to be a commit linked from the build |
| Environment | `environment_name` string. No environment table |
| Pull request from a deployment | No direct foreign key |

The ORM requires a linked commit, pull request, or build to belong to the deployment or build repository. A raw SQL insert does not run that check. The foreign key still requires the referenced row to exist.

## Deletion

Every new foreign key is `ON DELETE NO ACTION`. Deleting a repository, build, commit, or pull request fails while a new row still references it. There is no cascade and no `SET NULL`. Link rows have to be removed first. There is no tombstone column.

## Indexes

`ix_build_repository_id`, `ix_build_commit_commit_id`, `ix_build_pull_request_pr_id`, `ix_deployment_repository_id`, `ix_deployment_build_id`, `ix_deployment_commit_id`. The pair unique constraints index `build_id` on the link tables.

## What this revision does not do

- It does not create `service`, `incident`, `rca`, `deployment_metrics`, or `incident_pr_link`.
- It does not add an ingestion API or extend `ingestion_receipt` behavior.
- It does not define a Team 5 field mapping. `workflow` names, logs, and artifact URLs are not columns.
- It does not change the twenty tables that already existed.
- It does not upgrade Neon.

## Tests

Unit tests cover many commits and pull requests on one build, duplicate links, repository-scoped vendor ids, a vendor id without a provider, an open status string, cross-repository rejection, two deployments of one build, a deployment with no build and no commit, timezone-aware lifecycle times, and `NO ACTION` delete of a repository that still has a build. Migration tests upgrade an empty SQLite database to `eng001_0008`, downgrade to `eng001_0007` and `eng001_0002`, and upgrade again. Offline PostgreSQL SQL from `eng001_0002` to head contains the new tables and `ON DELETE NO ACTION`, and does not delete existing rows. That SQL was not executed.

## ENG-001

Page 6 of the specification lists Repository, Commit, Pull Request, Build, and Deployment. Those five entities now have Team 3 tables. Page 20's remaining deliverables, including metrics, change intelligence, and the dashboard, are not part of this revision. The revision is not on the live database until `alembic upgrade head` is approved.

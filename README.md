# Shared database primitives

This package contains provider-neutral ORM models, sessions, and generic budget
operations. Provider credentials and payment stores belong to payment-service.
Each service image receives only its own fresh migration bundle.

The frozen mixed Alembic chain through `0053_onboarding_runs` and the frozen
owner baselines remain in this repository, unchanged:

- `src/controlplane_db/alembic/`
- `src/controlplane_db/migration_chains/` (`0053_baseline.py` and `baseline.sql` for each owner)

The checkout-only runner beside those trees (`migrations.py`, `startup.py`,
and `test_retention.py`) is how qualification applies them. Hatch excludes
the histories and that runner from the runtime wheel and the sdist, so a
shared install does not receive another owner's chain. `qualification/history_tests` preserves the historical
upgrade tests and runs them from this checkout against disposable PostgreSQL.
`scripts/verify_frozen_histories.py` checks the recorded baseline digests.
Provider credential stores stay out of this package. The tests that need those
stores remain at `qualification/preserved_provider_tests` and are not part of
the shared runtime check.

Run `bash scripts/check-package.sh` with `TEST_DATABASE_URL` selecting disposable
PostgreSQL. Source, wheel, and rebuilt-sdist checks exercise current generic
budget transaction and tenant boundaries. The same command runs the historical
upgrade tests from this checkout. Those history results do not replace the
current package qualification.

For managed PostgreSQL rehearsals, bootstrap the database and grant its migrator
USAGE and CREATE on the database's public schema. Precreate the restricted
`payment_mismatch_actor` NOLOGIN role and grant membership to the payment
migrator. Runtime logins must remain separate from migration ownership.
The platform and payment upgrade tests exercise a table-owning migrator without
CREATEROLE, superuser or BYPASSRLS. Historical backfills run under transactional
table locks and restore forced RLS before commit. Retiring the old custody
schema still requires every custody table to be empty.

## Disposable consumer database bootstrap

ACL and API Keys use the platform and events owner chains in CI. The
`controlplane-db@v0.1.0` source checkout exposes their bootstrap through
`controlplane_db.migrations`. Fetch the version tag selected by the consumer's
`uv.lock` and verify that it resolves to the recorded commit before running it.
Use the consumer's Python environment for the CLI's dependencies.

After starting a disposable PostgreSQL instance, set `DATABASE_URL` to that
instance's fixture URL and run the CLI in a separate process:

```sh
PYTHONPATH="$DB_SOURCE/src" python -P -m controlplane_db.migrations upgrade --chain platform --chain events
```

`DATABASE_URL` is required wherever the package reads it (session, Alembic and
legacy startup); there is no built-in default database URL or credential.

In container qualification, mount `src` read-only into the bootstrap process.
Application and test processes continue to import installed runtime models.
Consumers apply their own schema and seed their own test data after bootstrap.
The shared wheel and source distribution exclude the migration runner and
chains.

## Startup table requirements and CI

`migration_chains/startup-tables.json` records the tables required by the
checkout startup runner. The historical ownership and baseline inventories are
unchanged. A newer unknown payment revision can omit the seven custody tables
retired by 0064, but must retain every current requirement. Malformed and
cross-owner revisions and unversioned tables still refuse startup.

Normal package CI uses `scripts/check-package.sh --contracts` for offline source,
wheel and rebuilt-sdist contracts and mocked startup checks. The central
`controlplane-db-installed` nightly suite retains the complete PostgreSQL command
without arguments. No migration is applied as part of this startup-guard fix.

## Explicit organization memberships

`OrganizationUserMembership` adds separate `member`, `owner` and `admin` rows
for an existing tenant user and organization. Composite foreign keys require
both references to share the row's tenant. A role has no default; duplicate
user/organization/role tuples are refused. These records grant no tenant or
platform administration and do not create or link a person.

The source-only platform revision `platform_0088_org_memberships` installs the
table with forced tenant row policies and no public grants. Its downgrade locks
the table and refuses populated data, including data hidden by row policies.
User Service still needs the authenticated transactional reconciler and owner
API adoption. Runtime models alone do not install a deployed schema.

The PR checks this migration against minimal parent-table fixtures in the
existing Infra-owned disposable PostgreSQL, including cross-tenant references,
row-policy refusal and downgrade preservation. The central scheduled database
adapter also discovers these cases and retains the full older-schema comparison.

## Core jobs

The `core-schema` source bundle installs `controlplane_core.jobs` in the
existing Core database. Apply it before starting the Core build that enqueues
jobs, using a restricted migrator with database `CREATE` and a separate existing
Core runtime role. Use the source bundle’s migration command with
`--database-url-file` and `--runtime-role`. Only Core should hold that runtime
role. The shared runtime wheel carries no migration bundle.

The table accepts tenant and domain identifiers, requester IDs, and a bounded
audit action. It has no credential field or arbitrary payload column. Domain
cleanup can outlive tenant deletion. Core claims due rows with
`FOR UPDATE SKIP LOCKED`, deletes completed rows, and stops retrying after five
failed attempts. The schema migration is transactional and can be reapplied
with the same bundle and role.

## Publication preparation

PR and main qualification fetch the frozen public dependency graph with a fresh
home and cache, without inherited Git or registry credentials. Source, wheel and
rebuilt-source checks remain internal build validation; CI does not upload those
packages or test reports to Actions. Test results remain in job logs.

Distribution preparation follows FyberLabs/infra#993: GHCR containers tagged
`latest` and immutable `sha-<commit>` on main. This database library does not define a standalone service
entrypoint. Its consumer-image preparation, owner and third-party notices,
and reachable-history review remain separate follow-ups. No package
release or registry visibility change is made by the anonymous build checks.

The [publication preparation record](docs/publication/README.md) describes the
owner/dependency notices, prepared GHCR consumer image and reachable-history
review. These checks do not change visibility or publish a release.

## Runtime distribution

Runtime builds do not download or bundle third-party source archives. Owner
LICENSE/NOTICE and dependency legal texts remain in the image. Source-bundle
records describe earlier builds only; no separate source container is introduced.

The [retained-history ledger](docs/historical-distributions/README.md) binds
flagged historical content from the previous review to exact bytes and
conservative dispositions. CI qualifies the current package and image.

## Container image selection

CI qualifies the current build. Historical registry image reviews have been retired.

Container builds and CI select images by version or channel tag. CI checks
Dockerfiles, Compose files, and workflow image declarations for digest selectors.
The container check compares the final image layers with the resolved base tag.
The recorded layer digests under `licenses/` describe historical builds.

### Private TEST financial coordination

The TEST image delivers the owner bundle at `/opt/controlplane-db/split-closure-schema`, outside the Python wheel. The restricted `user_owner` migrator installs it explicitly with `migrate.py`. It requires the database-bound TEST policy and grants the
coordinator calls only to the concrete Payment and Plane migration owners.
The coordinator validates installed row and truncation triggers, reads the
original verified disposable scope from User, and binds supported erasures
to the exact row digest and transaction. The legacy public routines remain
the production path.

This migration does not grant worker access. Worker admission requires the
complete owner source contract and the supported native path for both
ordinary service writes and private TEST cleanup.

The private inherited-source routine accepts an image from a fenced relation
and returns typed references for the same tenant. It recognizes the Payment
outcome's recorded lease and billing IDs, owned lease meter records, known
transport event formats, and Squad bot owner keys. Owners resolve these
references through their native bindings before attributing a row. A Squad
key requires a verified same-tenant account link. Unknown formats and
malformed or cross-tenant references report unresolved.

After installing native owner routines, each of the Payment and Plane
migrators runs `split-closure-schema/grant_owner_worker.py` for the existing
private worker role. The script grants schema use and the exact discovery
and supported erasure calls. It refuses roles with inherited owner membership
or direct access to the owner's relations. It grants no registration,
permission-staging, or write-fence calls.

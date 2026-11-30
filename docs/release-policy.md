# Release compatibility

This component's declared release line is **0.1**. Owner CI checks
the tracked version policy on pull requests, main updates and tag pushes.
Patch versions advance independently and preserve the accepted package contract.

Keep any candidate metadata, the qualified artifact and its exported contract
tied to the owner build. Preserve immutable published artifacts and record
stable provenance in `releases/accepted`. See [Releasing](releasing.md) for
this repository's current publication channels.

Spanopticon consumes published component artifacts in its own [release and
qualification flow](https://github.com/hyperme-sh/spanopticon/blob/main/docs/releases.md).

Do not add required reviewers, branch protections, approval rulesets, environment
approvals, CODEOWNERS approval requirements, or release/deployment approval gates
unless the user explicitly requests that specific change. This includes production
releases. Automated tests and advisory reviews are welcome; human approval
prerequisites are not. GitHub plan upgrades are not release-adoption prerequisites.

## Artifact qualification

CI exports all packaged database runtime, ORM, session, migration and SQL resource
bytes directly from the wheel without importing candidate code. Conservative
byte equality includes implementation-only changes; this is not a semantic
compatibility analyzer. Version metadata is excluded from the contract while the
whole wheel digest is bound to the candidate. Rebuilt-sdist contracts must match.
Offline resource/startup tests and disposable PostgreSQL security/owner-upgrade
cases run in the existing hosted lane across source and both wheel contexts.
Deployed database upgrade/adoption and downstream service integration remain
separate. Accepted provenance identifies the immutable tested release.

## Test qualification and stable acceptance

GitHub `test-<commit>` prereleases are development snapshots. Their embedded
package version does not reserve a stable version. Artifact and consumer evidence
lives under `releases/qualification`; the current wheel binding is still checked
by package CI, alongside any future explicit stable candidate. Earlier test
snapshot receipts are preserved there with an explicit non-stable classification.

The accepted bundle records the immutable stable release and its artifact
provenance. Use `releases/qualification` for development snapshots.


### Published stable distribution

The accepted record binds the existing immutable `v0.24.0` release to its actual
GitHub release ID, source revision and published asset digests. Test snapshots
remain under `releases/qualification` and do not establish stable acceptance.
Runtime deployment and coordinated consumer acceptance remain separate.

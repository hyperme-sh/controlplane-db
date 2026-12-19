# Releasing controlplane-db

This repository has no package or wheel distribution. It publishes a qualified
consumer runtime image to GHCR as `latest` and `sha-<commit>` on main merges;
semver release tags are explicit release-time operations only. Consuming service
images use version or `latest` tags per FyberLabs/infra rules.

Pull-request version policy still checks the declared version line. The owner version policy also runs on tag pushes. The former package release-channel workflow has been removed.

Public container publication and the remaining Apache repositories are tracked in [FyberLabs/infra#993](https://github.com/FyberLabs/infra/issues/993).

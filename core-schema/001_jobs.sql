CREATE TABLE controlplane_core.jobs (
    id uuid PRIMARY KEY,
    kind text NOT NULL,
    tenant_id uuid,
    domain text CHECK (domain ~ '^[A-Za-z0-9.-]{1,253}$'),
    requester_id uuid,
    requester_tenant_id uuid,
    audit_action text CHECK (audit_action IN ('create', 'update', 'delete', 'read', 'login', 'logout', 'error', 'download')),
    created_at timestamptz NOT NULL DEFAULT statement_timestamp(),
    available_at timestamptz NOT NULL DEFAULT statement_timestamp(),
    attempts integer NOT NULL DEFAULT 0 CHECK (attempts BETWEEN 0 AND 5),
    CHECK (
        (kind IN ('add-domain', 'remove-domain') AND tenant_id IS NOT NULL AND domain IS NOT NULL
            AND requester_id IS NULL AND requester_tenant_id IS NULL AND audit_action IS NULL)
        OR (kind = 'verify-dns' AND tenant_id IS NOT NULL AND domain IS NOT NULL
            AND requester_id IS NOT NULL AND audit_action IS NULL)
        OR (kind = 'audit-report' AND domain IS NULL AND requester_id IS NOT NULL
            AND requester_tenant_id IS NULL)
    )
);

CREATE INDEX core_jobs_due ON controlplane_core.jobs (available_at, created_at, id)
    WHERE attempts < 5;

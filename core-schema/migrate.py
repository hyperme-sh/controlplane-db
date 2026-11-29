"""Install the isolated Core job schema using its database migrator."""

import argparse
import hashlib
from pathlib import Path

import psycopg
from psycopg import sql


DDL = Path(__file__).with_name("001_jobs.sql")


def apply(connection: psycopg.Connection, runtime_role: str) -> None:
    definition = DDL.read_bytes()
    checksum = hashlib.sha256(definition).hexdigest()
    runtime = sql.Identifier(runtime_role)
    with connection.transaction(), connection.cursor() as cursor:
        cursor.execute("SET LOCAL search_path TO pg_catalog, pg_temp")
        cursor.execute("SELECT pg_advisory_xact_lock(hashtext('controlplane_core.jobs'))")
        cursor.execute("""
            SELECT EXISTS (
                SELECT FROM pg_roles AS role
                JOIN pg_roles AS owner ON owner.rolname = current_user
                WHERE role.rolname = %s AND role.oid <> owner.oid
                  AND NOT (role.rolsuper OR role.rolbypassrls OR role.rolcreaterole
                           OR role.rolcreatedb OR role.rolreplication)
                  AND NOT (owner.rolsuper OR owner.rolbypassrls OR owner.rolcreaterole
                           OR owner.rolcreatedb OR owner.rolreplication)
                  AND NOT pg_has_role(role.oid, owner.oid, 'MEMBER')
            )
        """, (runtime_role,))
        if not cursor.fetchone()[0]:
            raise ValueError("Use separate restricted Core migration and runtime roles")

        cursor.execute("SELECT to_regnamespace('controlplane_core')")
        if cursor.fetchone()[0] is not None:
            cursor.execute("SELECT to_regclass('controlplane_core.schema_version')")
            if cursor.fetchone()[0] is None:
                raise ValueError("Unrecognized Core job schema")
            cursor.execute("SELECT sha256, runtime_role FROM controlplane_core.schema_version")
            if cursor.fetchall() != [(checksum, runtime_role)]:
                raise ValueError("Core job schema version or runtime role differs")
            cursor.execute("SELECT to_regclass('controlplane_core.jobs')")
            if cursor.fetchone()[0] is None:
                raise ValueError("Core job table is missing")
            return

        cursor.execute("CREATE SCHEMA controlplane_core")
        cursor.execute("REVOKE ALL ON SCHEMA controlplane_core FROM PUBLIC")
        cursor.execute(definition.decode())
        cursor.execute("CREATE TABLE controlplane_core.schema_version (sha256 text PRIMARY KEY, runtime_role text NOT NULL)")
        cursor.execute("INSERT INTO controlplane_core.schema_version VALUES (%s, %s)", (checksum, runtime_role))
        cursor.execute("REVOKE ALL ON ALL TABLES IN SCHEMA controlplane_core FROM PUBLIC")
        cursor.execute(sql.SQL("GRANT USAGE ON SCHEMA controlplane_core TO {}").format(runtime))
        cursor.execute(sql.SQL("GRANT SELECT, DELETE ON controlplane_core.jobs TO {}").format(runtime))
        cursor.execute(sql.SQL("""
            GRANT INSERT (id, kind, tenant_id, domain, requester_id, requester_tenant_id, audit_action),
                  UPDATE (attempts, available_at) ON controlplane_core.jobs TO {}
        """).format(runtime))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database-url-file", type=Path, required=True)
    parser.add_argument("--runtime-role", required=True)
    args = parser.parse_args()
    try:
        with psycopg.connect(args.database_url_file.read_text().strip()) as connection:
            apply(connection, args.runtime_role)
    except Exception:
        raise SystemExit("Core job schema installation failed") from None

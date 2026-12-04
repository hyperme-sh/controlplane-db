"""Grant only the canonical TEST closure calls to an existing private role."""

import argparse
from pathlib import Path

import psycopg
from psycopg import sql


_SCOPED = "(text,timestamptz,uuid,bigint,integer)"
_WORKER_FUNCTIONS = {
    "user_owner": ("account_require_split_financial_coverage()", "erase_test_subscription_links" + _SCOPED),
    "payment_owner": (
        "discover_billing_closure_sources" + _SCOPED,
        "discover_direct_payment_closure_sources" + _SCOPED,
        "discover_inherited_payment_closure_sources" + _SCOPED,
        "erase_test_expired_payer_risk(text,timestamptz,bigint)",
        "erase_test_connect_access" + _SCOPED,
    ),
    "plane_owner": (
        "discover_lease_closure_sources" + _SCOPED,
        "discover_subject_closure_sources" + _SCOPED,
        "discover_inherited_plane_closure_sources" + _SCOPED,
        "erase_test_expired_callback_claims" + _SCOPED,
        "erase_test_personal_associations" + _SCOPED,
    ),
}


def grant(connection: psycopg.Connection, worker_role: str) -> None:
    """As the native owner, grant calls without granting access to source tables."""
    with connection.transaction(), connection.cursor() as cursor:
        cursor.execute("SET LOCAL search_path TO pg_catalog, pg_temp")
        cursor.execute("SELECT test_authority.require_test_database()")
        cursor.execute("""
            SELECT ns.nspname
            FROM pg_namespace ns JOIN pg_roles owner ON owner.oid = ns.nspowner
            JOIN pg_roles worker ON worker.rolname = %s
            WHERE ns.nspname IN ('user_owner', 'payment_owner', 'plane_owner') AND owner.rolname = current_user
              AND NOT (owner.rolsuper OR owner.rolbypassrls OR owner.rolcreaterole OR owner.rolcreatedb OR owner.rolreplication)
              AND NOT (worker.rolsuper OR worker.rolbypassrls OR worker.rolcreaterole
                       OR worker.rolcreatedb OR worker.rolreplication)
              AND NOT has_schema_privilege(worker.oid, ns.oid, 'CREATE')
              AND NOT EXISTS (
                  SELECT 1 FROM pg_namespace controlled
                  WHERE controlled.nspname IN ('user_owner', 'payment_owner', 'plane_owner')
                    AND pg_has_role(worker.oid, controlled.nspowner, 'MEMBER')
              )
              AND NOT EXISTS (
                  SELECT 1 FROM pg_class relation
                  WHERE relation.relnamespace = ns.oid AND relation.relkind IN ('r', 'p', 'v', 'm', 'f')
                    AND (ns.nspname <> 'user_owner' OR relation.relname IN (
                        'split_financial_sources', 'split_financial_delete_permissions'
                    ))
                    AND (has_table_privilege(worker.oid, relation.oid, 'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
                         OR has_any_column_privilege(worker.oid, relation.oid, 'SELECT,INSERT,UPDATE,REFERENCES'))
              )
        """, (worker_role,))
        candidates = cursor.fetchall()
        if len(candidates) != 1:
            raise ValueError("A restricted private worker and native schema owner are required")
        schema, = candidates[0]
        cursor.execute(sql.SQL("GRANT USAGE ON SCHEMA {} TO {}").format(
            sql.Identifier(schema), sql.Identifier(worker_role),
        ))
        for signature in _WORKER_FUNCTIONS[schema]:
            cursor.execute(sql.SQL("GRANT EXECUTE ON FUNCTION {}.{} TO {}").format(
                sql.Identifier(schema), sql.SQL(signature), sql.Identifier(worker_role),
            ))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database-url-file", type=Path, required=True)
    parser.add_argument("--worker-role", required=True)
    args = parser.parse_args()
    with psycopg.connect(args.database_url_file.read_text().strip()) as connection:
        grant(connection, args.worker_role)


if __name__ == "__main__":
    main()

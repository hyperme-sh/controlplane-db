"""Install private canonical TEST owner coordination using the User migrator."""

import argparse
from pathlib import Path

import psycopg
from psycopg import sql


_OWNER_CALLS = (
    "account_lock_split_financial_registration()",
    "account_register_split_financial_producer(text,integer,oid[])",
    "account_lock_split_financial_scope(text,timestamptz,uuid,bigint)",
    "account_lock_split_personal_scope(text,timestamptz,uuid,bigint)",
    "account_authorize_split_financial_delete(text,timestamptz,uuid,bigint,oid,jsonb)",
    "account_guard_split_financial_write(text,oid,jsonb,jsonb)",
    "account_split_inherited_references(oid,uuid,jsonb)",
)


def install(connection: psycopg.Connection) -> None:
    """Provision the coordinator before separate owner installations."""
    definitions = ("001_coordinator.sql", "002_inherited_sources.sql")
    with connection.transaction(), connection.cursor() as cursor:
        cursor.execute("SET LOCAL search_path TO pg_catalog, pg_temp")
        cursor.execute("""
            SELECT n.nspname, r.rolname, r.rolname = current_user
            FROM pg_namespace AS n JOIN pg_roles AS r ON r.oid = n.nspowner
            WHERE n.nspname IN ('user_owner', 'payment_owner', 'plane_owner')
              AND NOT (r.rolsuper OR r.rolbypassrls OR r.rolcreaterole OR r.rolcreatedb OR r.rolreplication)
        """)
        owners = {schema: (name, current) for schema, name, current in cursor.fetchall()}
        if (set(owners) != {"user_owner", "payment_owner", "plane_owner"}
                or not owners["user_owner"][1]
                or len({owner[0] for owner in owners.values()}) != 3):
            raise ValueError("Distinct restricted canonical migration owners are required")
        cursor.execute("SELECT test_authority.require_test_database()")
        cursor.execute("""
            SELECT pg_try_advisory_xact_lock(hashtextextended('user_owner.split_financial_sources', 0))
        """)
        if not cursor.fetchone()[0]:
            raise ValueError("Split financial coordination must retry")
        for filename in definitions:
            cursor.execute(Path(__file__).with_name(filename).read_text())
        for schema in ("payment_owner", "plane_owner"):
            owner = sql.Identifier(owners[schema][0])
            cursor.execute(sql.SQL("GRANT USAGE ON SCHEMA user_owner TO {}").format(owner))
            for signature in _OWNER_CALLS:
                cursor.execute(sql.SQL("GRANT EXECUTE ON FUNCTION user_owner.{} TO {}").format(
                    sql.SQL(signature), owner,
                ))
        cursor.execute(sql.SQL("GRANT EXECUTE ON FUNCTION user_owner.account_require_split_open_payment_actor(text) TO {}")
                       .format(sql.Identifier(owners["payment_owner"][0])))
        cursor.execute(sql.SQL("GRANT EXECUTE ON FUNCTION user_owner.account_require_split_open_actor(text) TO {}")
                       .format(sql.Identifier(owners["plane_owner"][0])))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--database-url-file", type=Path, required=True)
    args = parser.parse_args()
    with psycopg.connect(args.database_url_file.read_text().strip()) as connection:
        install(connection)


if __name__ == "__main__":
    main()

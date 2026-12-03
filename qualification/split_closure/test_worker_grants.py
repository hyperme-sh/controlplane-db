"""Qualify exact scoped grants using disposable schema owners and roles."""

import importlib.util
import os
from pathlib import Path

import psycopg
import pytest
from psycopg import sql

spec = importlib.util.spec_from_file_location(
    "split_worker_grants", Path(__file__).resolve().parents[2] / "split-closure-schema/grant_owner_worker.py",
)
worker_grants = importlib.util.module_from_spec(spec)
spec.loader.exec_module(worker_grants)


def test_restricted_worker_grants_have_no_native_table_access():
    url = os.environ["TEST_DATABASE_URL"].replace("postgresql+psycopg://", "postgresql://", 1)
    with psycopg.connect(url) as connection, connection.transaction(force_rollback=True), connection.cursor() as cursor:
        cursor.execute("""
            CREATE ROLE fixture_payment_owner;
            CREATE ROLE fixture_plane_owner;
            CREATE ROLE fixture_worker;
            CREATE ROLE fixture_reader;
            CREATE SCHEMA payment_owner AUTHORIZATION fixture_payment_owner;
            CREATE SCHEMA plane_owner AUTHORIZATION fixture_plane_owner;
            CREATE SCHEMA test_authority;
            CREATE FUNCTION test_authority.require_test_database() RETURNS void
                LANGUAGE plpgsql AS $$ BEGIN RETURN; END $$;
            GRANT USAGE ON SCHEMA test_authority TO fixture_payment_owner, fixture_plane_owner;
        """)
        for schema, owner in (("payment_owner", "fixture_payment_owner"), ("plane_owner", "fixture_plane_owner")):
            cursor.execute(sql.SQL("SET LOCAL ROLE {}").format(sql.Identifier(owner)))
            table = sql.Identifier(schema, "private_source")
            guard = sql.Identifier(schema, "internal_guard")
            cursor.execute(sql.SQL("CREATE TABLE {} (id int)").format(table))
            cursor.execute(sql.SQL("GRANT SELECT ON {} TO fixture_reader").format(table))
            cursor.execute(sql.SQL("""
                CREATE FUNCTION {}() RETURNS void LANGUAGE plpgsql AS $$ BEGIN RETURN; END $$;
                REVOKE ALL ON FUNCTION {}() FROM PUBLIC;
            """).format(guard, guard))
            for signature in worker_grants._WORKER_FUNCTIONS[schema]:
                procedure = sql.SQL("{}.{}").format(sql.Identifier(schema), sql.SQL(signature))
                cursor.execute(sql.SQL("""
                    CREATE FUNCTION {} RETURNS void LANGUAGE plpgsql AS $$ BEGIN RETURN; END $$;
                    REVOKE ALL ON FUNCTION {} FROM PUBLIC;
                """).format(procedure, procedure))
            with pytest.raises(ValueError, match="restricted private worker"):
                worker_grants.grant(connection, "fixture_reader")
            worker_grants.grant(connection, "fixture_worker")
            worker_grants.grant(connection, "fixture_worker")
            cursor.execute("RESET ROLE")

        cursor.execute("SET LOCAL ROLE fixture_worker")
        cursor.execute("SELECT payment_owner.discover_inherited_payment_closure_sources('fixture',now(),NULL,0,1)")
        cursor.execute("SELECT plane_owner.discover_inherited_plane_closure_sources('fixture',now(),NULL,0,1)")
        for query in (
            "SELECT * FROM payment_owner.private_source",
            "DELETE FROM plane_owner.private_source",
            "SELECT payment_owner.internal_guard()",
        ):
            with pytest.raises(psycopg.errors.InsufficientPrivilege), connection.transaction():
                cursor.execute(query)

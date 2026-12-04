"""Contracts for the canonical TEST owner registration and deletion boundary."""

import os
import importlib.util
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql
from psycopg.types.json import Jsonb

spec = importlib.util.spec_from_file_location(
    "split_closure_migration", Path(__file__).resolve().parents[2] / "split-closure-schema/migrate.py",
)
migration = importlib.util.module_from_spec(spec)
spec.loader.exec_module(migration)
grant_spec = importlib.util.spec_from_file_location(
    "split_worker_grants", Path(__file__).resolve().parents[2] / "split-closure-schema/grant_owner_worker.py",
)
worker_grants = importlib.util.module_from_spec(grant_spec)
grant_spec.loader.exec_module(worker_grants)


def test_split_scope_and_single_use_delete_permission():
    url = os.environ["TEST_DATABASE_URL"].replace("postgresql+psycopg://", "postgresql://", 1)
    connection = psycopg.connect(url, autocommit=True)
    with connection, connection.transaction(force_rollback=True), connection.cursor() as cursor:
        cursor.execute("""
            CREATE ROLE closure_user_owner;
            CREATE ROLE closure_payment_owner;
            CREATE ROLE closure_plane_owner;
            CREATE ROLE closure_reader;
            CREATE ROLE closure_worker;
            CREATE SCHEMA user_owner AUTHORIZATION closure_user_owner;
            CREATE SCHEMA payment_owner AUTHORIZATION closure_payment_owner;
            CREATE SCHEMA plane_owner AUTHORIZATION closure_plane_owner;
            CREATE SCHEMA test_authority;
            CREATE FUNCTION test_authority.require_test_database() RETURNS void
                LANGUAGE plpgsql AS $$ BEGIN RETURN; END $$;
            REVOKE ALL ON FUNCTION test_authority.require_test_database() FROM PUBLIC;
            GRANT USAGE ON SCHEMA test_authority TO closure_user_owner;
            GRANT EXECUTE ON FUNCTION test_authority.require_test_database() TO closure_user_owner;
            GRANT USAGE ON SCHEMA user_owner TO closure_reader;
            SET LOCAL ROLE closure_user_owner;
            CREATE TABLE user_owner.account_lifecycles (
                subject text PRIMARY KEY, requested_by text, source text, state text, closed_at timestamptz,
                financial_deleted_at timestamptz, financial_epoch bigint, financial_hold boolean, effects jsonb
            );
            CREATE TABLE user_owner.identity_retirements (subject text PRIMARY KEY, retired_at timestamptz);
            CREATE TABLE user_owner.account_lifecycle_scopes (
                subject text, tenant_id uuid, user_ids jsonb, effects jsonb
            );
            ALTER TABLE user_owner.account_lifecycle_scopes ENABLE ROW LEVEL SECURITY;
            ALTER TABLE user_owner.account_lifecycle_scopes FORCE ROW LEVEL SECURITY;
            CREATE POLICY tenant_scope ON user_owner.account_lifecycle_scopes
                USING (tenant_id::text = current_setting('app.current_tenant_id', true));
        """)
        migration.install(connection)
        migration.install(connection)
        worker_grants.grant(connection, "closure_worker")
        cursor.execute("SET LOCAL ROLE closure_worker")
        with pytest.raises(psycopg.errors.InsufficientPrivilege), connection.transaction():
            cursor.execute("SELECT user_owner.account_require_split_financial_coverage()")
        cursor.execute("SET LOCAL ROLE closure_user_owner")
        subject, tenant, renter, api_key = map(str, (uuid4(), uuid4(), uuid4(), uuid4()))
        closed_at = datetime.now(UTC) - timedelta(days=1)
        effects = {
            "scope_discovery": True,
            "scope_tenants": [tenant],
            "identity": {"disabled": True},
            "disposable_test_renter_verified": True,
            "platform_profile": {"user_ids": []},
        }
        cursor.execute("""
            INSERT INTO user_owner.account_lifecycles VALUES
                (%s, %s, 'self_service', 'deleting', %s, NULL, 8, false, %s)
        """, (subject, subject, closed_at, Jsonb(effects)))
        cursor.execute("INSERT INTO user_owner.identity_retirements VALUES (%s, %s)", (subject, closed_at))
        cursor.execute("SELECT set_config('app.current_tenant_id', %s, true)", (tenant,))
        cursor.execute("""
            INSERT INTO user_owner.account_lifecycle_scopes VALUES (%s, %s, %s, %s)
        """, (subject, tenant, Jsonb([renter]), Jsonb({
            "profile_inventory_complete": True,
            "api_keys": {"keys": [{"id": api_key}]},
        })))
        cursor.execute("RESET ROLE")
        for schema, owner, sources in (
            ("payment_owner", "closure_payment_owner", (
                ("billing", "billing_records"), ("payment", "payer_mismatch_accounts"),
                ("payment", "payment_outcome_inbox"),
                ("payment", "service_outbox"), ("payment", "connect_payout_locations"),
            )),
            ("plane_owner", "closure_plane_owner", (
                ("hypermesh", "hypermesh_payment_callback_claims"),
                ("hypermesh", "hypermesh_meter_forwards"),
                ("hypermesh", "squad_bot_bindings"),
            )),
        ):
            cursor.execute(sql.SQL("SET LOCAL ROLE {}").format(sql.Identifier(owner)))
            cursor.execute(sql.SQL("""
                CREATE FUNCTION {}.guard_financial_source() RETURNS trigger
                LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
                BEGIN
                    IF TG_OP = 'DELETE' THEN
                        PERFORM user_owner.account_guard_split_financial_write(TG_ARGV[0], TG_RELID, to_jsonb(OLD), NULL);
                        RETURN OLD;
                    END IF;
                    RETURN NEW;
                END $$;
                CREATE FUNCTION {}.refuse_financial_source_truncate() RETURNS trigger
                LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'fenced'; END $$;
            """).format(sql.Identifier(schema), sql.Identifier(schema)))
            registered = {}
            for producer, relation in sources:
                table = sql.Identifier(schema, relation)
                if relation == "payer_mismatch_accounts":
                    cursor.execute(sql.SQL("""
                        CREATE TABLE {} (account_key text PRIMARY KEY, reserved_count integer,
                            reserved_cents bigint, financial_retain_until timestamptz)
                    """).format(table))
                else:
                    cursor.execute(sql.SQL("CREATE TABLE {} (id int)").format(table))
                with pytest.raises(psycopg.errors.InsufficientPrivilege), connection.transaction():
                    cursor.execute("""
                        SELECT user_owner.account_register_split_financial_producer(%s,1,ARRAY[%s::regclass::oid])
                    """, (producer, f"{schema}.{relation}"))
                cursor.execute(sql.SQL("""
                    CREATE TRIGGER closure_source_write AFTER INSERT OR UPDATE OR DELETE ON {} FOR EACH ROW
                    EXECUTE FUNCTION {}.guard_financial_source({});
                    CREATE TRIGGER closure_source_truncate BEFORE TRUNCATE ON {} FOR EACH STATEMENT
                    EXECUTE FUNCTION {}.refuse_financial_source_truncate();
                    ALTER TABLE {} ENABLE ALWAYS TRIGGER closure_source_write;
                    ALTER TABLE {} ENABLE ALWAYS TRIGGER closure_source_truncate;
                """).format(table, sql.Identifier(schema), sql.Literal(producer), table, sql.Identifier(schema), table, table))
                relations = registered.setdefault(producer, [])
                relations.append(f"{schema}.{relation}")
                cursor.execute("""
                    SELECT user_owner.account_register_split_financial_producer(%s,1,
                        ARRAY(SELECT item::regclass::oid FROM unnest(%s::text[]) AS item))
                """, (producer, relations))
            cursor.execute("RESET ROLE")

        cursor.execute("SET LOCAL ROLE closure_worker")
        cursor.execute("SELECT user_owner.account_require_split_financial_coverage()")
        with pytest.raises(psycopg.errors.InsufficientPrivilege), connection.transaction():
            cursor.execute("SELECT * FROM user_owner.split_financial_sources")
        cursor.execute("SET LOCAL ROLE closure_plane_owner")
        cursor.execute("ALTER TABLE plane_owner.hypermesh_meter_forwards DISABLE TRIGGER closure_source_write")
        cursor.execute("SET LOCAL ROLE closure_worker")
        with pytest.raises(psycopg.errors.InsufficientPrivilege), connection.transaction():
            cursor.execute("SELECT user_owner.account_require_split_financial_coverage()")
        cursor.execute("SET LOCAL ROLE closure_plane_owner")
        cursor.execute("ALTER TABLE plane_owner.hypermesh_meter_forwards ENABLE ALWAYS TRIGGER closure_source_write")
        cursor.execute("RESET ROLE")
        cursor.execute("SET LOCAL ROLE closure_reader")
        with pytest.raises(psycopg.errors.InsufficientPrivilege), connection.transaction():
            cursor.execute("SELECT user_owner.account_require_split_financial_coverage()")
        with pytest.raises(psycopg.errors.InsufficientPrivilege), connection.transaction():
            cursor.execute("SELECT * FROM user_owner.account_lock_split_financial_scope(%s,%s,%s,8)",
                           (subject, closed_at, tenant))
        cursor.execute("RESET ROLE")
        cursor.execute("SET LOCAL ROLE closure_plane_owner")
        for relation, row, reference in (
            ("hypermesh_meter_forwards", {"lease_id": renter}, {"lease_id": renter}),
            ("squad_bot_bindings", {"owner_sea_pubkey": "a" * 43 + "." + "b" * 43},
             {"squad_owner_key": "a" * 43 + "." + "b" * 43}),
        ):
            cursor.execute("""
                SELECT user_owner.account_split_inherited_references(%s::regclass::oid,%s,%s)
            """, (f"plane_owner.{relation}", tenant, Jsonb({"tenant_id": tenant, **row})))
            assert cursor.fetchone()[0] == {"state": "links", "references": [reference]}
        cursor.execute("RESET ROLE")
        cursor.execute("SET LOCAL ROLE closure_payment_owner")
        for actor in (subject, f"apikey:{api_key}", f" apikey:{api_key}"):
            with pytest.raises(psycopg.errors.InsufficientPrivilege), connection.transaction():
                cursor.execute("SELECT user_owner.account_require_split_open_payment_actor(%s)", (actor,))
        cursor.execute("SELECT user_owner.account_require_split_open_payment_actor(%s)", (str(uuid4()),))
        assert_inherited_references(cursor, tenant)
        cursor.execute("SELECT * FROM user_owner.account_lock_split_financial_scope(%s,%s,%s,8)",
                       (subject, closed_at, tenant))
        renters, actors = cursor.fetchone()
        assert [str(item) for item in renters] == [renter]
        assert actors == [subject, f"apikey:{api_key}"]
        with pytest.raises(psycopg.errors.InsufficientPrivilege), connection.transaction():
            cursor.execute("SELECT * FROM user_owner.account_lock_split_financial_scope(%s,%s,%s,8)",
                           (subject, closed_at, uuid4()))
        cursor.execute("""
            INSERT INTO payment_owner.payer_mismatch_accounts
            VALUES (encode(sha256(convert_to(%s,'UTF8')),'hex'),0,0,now() + interval '1 year')
        """, (subject,))
        with pytest.raises(psycopg.errors.InsufficientPrivilege), connection.transaction():
            cursor.execute("DELETE FROM payment_owner.payer_mismatch_accounts")
        authorize = """
            SELECT user_owner.account_authorize_split_financial_delete(%s,%s,NULL,8,
                'payment_owner.payer_mismatch_accounts'::regclass::oid,to_jsonb(r))
            FROM payment_owner.payer_mismatch_accounts AS r
        """
        with pytest.raises(psycopg.errors.InsufficientPrivilege), connection.transaction():
            cursor.execute(authorize, (subject, closed_at))
        cursor.execute("""
            UPDATE payment_owner.payer_mismatch_accounts SET financial_retain_until = now() - interval '1 year'
        """)
        cursor.execute(authorize, (subject, closed_at))
        cursor.execute("DELETE FROM payment_owner.payer_mismatch_accounts")
        assert cursor.rowcount == 1
        cursor.execute("RESET ROLE")
        assert cursor.execute("SELECT count(*) FROM user_owner.split_financial_delete_permissions").fetchone() == (0,)


def assert_inherited_references(cursor, tenant):
    lease, bill, other_tenant = map(str, (uuid4(), uuid4(), uuid4()))
    unresolved = {"state": "unresolved", "references": []}

    def project(relation, row):
        cursor.execute("""
            SELECT user_owner.account_split_inherited_references(%s::regclass::oid,%s,%s)
        """, (f"payment_owner.{relation}", tenant, Jsonb({"tenant_id": tenant, **row})))
        return cursor.fetchone()[0]

    refs = {"lease_id": lease, "billing_record_id": bill}
    payload = {"tenant_id": tenant, **refs}
    envelope = {
        "schema_version": 1, "service": "hypermesh-plane", "event_type": "hypermesh.lease.outcome.v1",
        "tenant_id": tenant, "payload": payload,
    }
    assert project("service_outbox", {"envelope": envelope}) == {"state": "links", "references": [refs]}
    assert project("service_outbox", {"envelope": {**envelope, "event_type": "unknown.v1"}}) == unresolved
    assert project("service_outbox", {"envelope": {
        **envelope, "payload": {**payload, "tenant_id": other_tenant},
    }}) == unresolved
    assert project("payment_outcome_inbox", {
        "closure_lease_id": lease, "closure_billing_record_id": bill,
    }) == {"state": "links", "references": [refs]}
    assert project("payment_outcome_inbox", {"closure_lease_id": lease}) == unresolved
    assert project("connect_payout_locations", {"host_org_id": lease}) == unresolved
    assert project("connect_payout_locations", {"host_org_id": lease, "enrollment_attempt_id": bill}) == {
        "state": "links", "references": [{"host_organization_id": lease, "connect_enrollment_attempt_id": bill}],
    }

    assert project("billing_records", {}) == unresolved

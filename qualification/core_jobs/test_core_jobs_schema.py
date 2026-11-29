from contextlib import contextmanager
import importlib.util
import os
from pathlib import Path
from uuid import uuid4

import psycopg
from psycopg import sql
import pytest


spec = importlib.util.spec_from_file_location(
    "core_migration", Path(__file__).resolve().parents[2] / "core-schema/migrate.py",
)
migration = importlib.util.module_from_spec(spec)
spec.loader.exec_module(migration)


def test_core_job_schema_restricts_access_and_supports_concurrent_claims():
    url = os.environ["TEST_DATABASE_URL"].replace("postgresql+psycopg://", "postgresql://", 1)
    owner, runtime, other = (f"core_{uuid4().hex}" for _ in range(3))

    @contextmanager
    def as_role(name):
        with psycopg.connect(url) as connection:
            connection.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(name)))
            yield connection

    with psycopg.connect(url, autocommit=True) as admin:
        for name in (owner, runtime, other):
            admin.execute(sql.SQL("CREATE ROLE {} NOLOGIN").format(sql.Identifier(name)))
        admin.execute(sql.SQL("GRANT CREATE ON DATABASE {} TO {}").format(
            sql.Identifier(admin.info.dbname), sql.Identifier(owner),
        ))
        try:
            with as_role(owner) as migrator:
                migration.apply(migrator, runtime)
                migration.apply(migrator, runtime)
                with pytest.raises(ValueError, match="runtime role differs"):
                    migration.apply(migrator, other)

            with as_role(runtime) as client:
                for _ in range(2):
                    client.execute("""
                        INSERT INTO controlplane_core.jobs (id, kind, requester_id)
                        VALUES (%s, 'audit-report', %s)
                    """, (uuid4(), uuid4()))
                with pytest.raises(psycopg.errors.CheckViolation), client.transaction():
                    client.execute("""
                        INSERT INTO controlplane_core.jobs (id, kind, requester_id, domain)
                        VALUES (%s, 'audit-report', %s, 'unexpected.example')
                    """, (uuid4(), uuid4()))
                with pytest.raises(psycopg.errors.InsufficientPrivilege), client.transaction():
                    client.execute("UPDATE controlplane_core.jobs SET kind='remove-domain'")

            with as_role(other) as client:
                with pytest.raises(psycopg.errors.InsufficientPrivilege), client.transaction():
                    client.execute("SELECT id FROM controlplane_core.jobs")

            claim = """
                SELECT id FROM controlplane_core.jobs WHERE attempts < 5
                ORDER BY available_at, created_at, id LIMIT 1 FOR UPDATE SKIP LOCKED
            """
            with as_role(runtime) as first, as_role(runtime) as second:
                first_job = first.execute(claim).fetchone()[0]
                second_job = second.execute(claim).fetchone()[0]
                assert first_job != second_job
                for connection, job in ((first, first_job), (second, second_job)):
                    connection.execute("DELETE FROM controlplane_core.jobs WHERE id=%s", (job,))
        finally:
            admin.execute("DROP SCHEMA IF EXISTS controlplane_core CASCADE")
            admin.execute(sql.SQL("REVOKE CREATE ON DATABASE {} FROM {}").format(
                sql.Identifier(admin.info.dbname), sql.Identifier(owner),
            ))
            for name in (owner, runtime, other):
                admin.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(name)))

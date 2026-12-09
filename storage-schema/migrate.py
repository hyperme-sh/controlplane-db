"""Apply only the fresh storage owner's schema; never import historical chains."""
import argparse
import hashlib
from pathlib import Path
import re

import psycopg
from psycopg import sql

DDL = Path(__file__).with_name('001_storage.sql')


def name(value):
    if not isinstance(value, str) or not re.fullmatch('[a-z][a-z0-9_]{0,62}', value):
        raise ValueError('Invalid storage role/schema name')
    return value


def upgrade_owner_schema(connection, schema, runtime_role, kind, baseline):
    with connection.transaction():
        created = baseline(connection, schema, runtime_role)
        # The baseline advisory lock and search path last through this outer transaction.
        with connection.cursor() as cursor:
            upgraded = require_p384_owner_identifiers(cursor, kind)
    return created or upgraded


def require_p384_owner_identifiers(cursor, kind):
    """Upgrade the two original ID constraints under the baseline migration lock."""
    id_column, prefix = {'group': ('set_id', 'set'), 'media': ('object_id', 'media')}[kind]
    table = 'storage_' + kind + '_objects'
    owner_pattern = r'^[A-Za-z0-9_-]{64}\.[A-Za-z0-9_-]{64}$'
    id_pattern = '^' + prefix + '_p_[a-f0-9]{192}_[a-f0-9]{32}$'
    changed = False
    for column, pattern in ((id_column, id_pattern), ('owner_principal', owner_pattern)):
        original = f'{table}_{column}_check'
        previous = f'{table}_{column}_v2_check'
        upgraded = f'{table}_{column}_v3_check'
        cursor.execute('SELECT conname FROM pg_catalog.pg_constraint '
                       "WHERE conrelid=%s::regclass AND contype='c' AND convalidated "
                       'AND conname IN (%s,%s,%s)', (table, original, previous, upgraded))
        names = cursor.fetchall()
        if names == [(upgraded,)]:
            continue
        if names not in ([(original,)], [(previous,)]):
            raise ValueError('Storage owner constraint state differs')
        cursor.execute(sql.SQL('ALTER TABLE {} DROP CONSTRAINT {}, ADD CONSTRAINT {} CHECK ({} ~ {})')
                       .format(sql.Identifier(table), sql.Identifier(names[0][0]), sql.Identifier(upgraded),
                               sql.Identifier(column), sql.Literal(pattern)))
        changed = True
    return changed


def apply(connection, schema, runtime_role):
    schema, runtime_role = name(schema), name(runtime_role)
    raw = DDL.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    with connection.transaction():
        with connection.cursor() as cursor:
            cursor.execute('SELECT current_user')
            owner = cursor.fetchone()[0]
            if owner == runtime_role:
                raise ValueError('Migration and runtime roles must differ')
            cursor.execute('SELECT rolname, rolsuper, rolbypassrls, rolcreaterole, rolcreatedb, rolreplication FROM pg_roles WHERE rolname IN (%s,%s)', (owner, runtime_role))
            roles = cursor.fetchall()
            if len(roles) != 2 or any(any(flags) for _, *flags in roles):
                raise ValueError('Restricted migration and runtime roles required')
            cursor.execute('SELECT pg_has_role(%s,%s,\'MEMBER\')', (runtime_role, owner))
            if cursor.fetchone()[0]:
                raise ValueError('Runtime must not inherit migration ownership')
            cursor.execute('SELECT pg_get_userbyid(nspowner) FROM pg_namespace WHERE nspname=%s', (schema,))
            if cursor.fetchone() != (owner,):
                raise ValueError('Migration role must own the declared schema')
            lock = int.from_bytes(hashlib.sha256(('storage-schema:'+schema).encode()).digest()[:8], 'big', signed=True)
            cursor.execute('SELECT pg_advisory_xact_lock(%s)', (lock,))
            cursor.execute(sql.SQL('SET LOCAL search_path TO {}, pg_catalog').format(sql.Identifier(schema)))
            cursor.execute('SELECT to_regclass(%s)', (schema+'.storage_schema_version',))
            if cursor.fetchone()[0] is not None:
                cursor.execute('SELECT version, sha256, runtime_role FROM storage_schema_version')
                if cursor.fetchall() != [(1, digest, runtime_role)]:
                    raise ValueError('Storage schema version differs')
                return False
            cursor.execute('SELECT tablename FROM pg_tables WHERE schemaname=%s', (schema,))
            if cursor.fetchall():
                raise ValueError('Fresh storage schema must be empty')
            cursor.execute(raw.decode())
            cursor.execute('CREATE TABLE storage_schema_version (version integer PRIMARY KEY CHECK(version=1), sha256 text NOT NULL, runtime_role text NOT NULL)')
            cursor.execute('INSERT INTO storage_schema_version VALUES (1,%s,%s)', (digest, runtime_role))
            cursor.execute(sql.SQL('GRANT USAGE ON SCHEMA {} TO {}').format(sql.Identifier(schema), sql.Identifier(runtime_role)))
            cursor.execute(sql.SQL('GRANT SELECT, UPDATE(id) ON tenants TO {}').format(sql.Identifier(runtime_role)))
            cursor.execute(sql.SQL('GRANT SELECT, INSERT, UPDATE ON storage_settings TO {}').format(sql.Identifier(runtime_role)))
    return True


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database-url-file', type=Path, required=True)
    parser.add_argument('--schema', required=True)
    parser.add_argument('--runtime-role', required=True)
    args = parser.parse_args()
    try:
        with psycopg.connect(args.database_url_file.read_text().strip()) as connection:
            apply(connection, args.schema, args.runtime_role)
    except Exception:
        raise SystemExit('Storage schema application failed; no credentials or database details are reported') from None

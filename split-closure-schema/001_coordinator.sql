-- Private TEST-only coordination. Installation does not admit a cleanup worker.
CREATE TABLE IF NOT EXISTS user_owner.split_financial_sources (
    producer text NOT NULL CHECK (producer IN ('billing', 'payment', 'hypermesh')),
    relation oid NOT NULL UNIQUE,
    protocol integer NOT NULL CHECK (protocol = 1),
    PRIMARY KEY (producer, relation)
);

CREATE TABLE IF NOT EXISTS user_owner.split_financial_delete_permissions (
    transaction_id xid8 NOT NULL,
    relation oid NOT NULL,
    row_digest bytea NOT NULL,
    PRIMARY KEY (transaction_id, relation, row_digest)
);

REVOKE ALL ON user_owner.split_financial_sources, user_owner.split_financial_delete_permissions FROM PUBLIC;

CREATE OR REPLACE FUNCTION user_owner.account_lock_split_financial_registration()
RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    PERFORM test_authority.require_test_database();
    IF NOT pg_try_advisory_xact_lock(hashtextextended('user_owner.split_financial_sources', 0)) THEN
        RAISE EXCEPTION 'Split financial coordination must retry' USING ERRCODE = '40001';
    END IF;
END;
$$;

CREATE OR REPLACE FUNCTION user_owner.split_financial_source_fenced(producer text, relation oid)
RETURNS boolean LANGUAGE sql STABLE SET search_path = pg_catalog, pg_temp AS $$
    SELECT EXISTS (
        SELECT 1 FROM pg_catalog.pg_class AS c
        JOIN pg_catalog.pg_namespace AS n ON n.oid = c.relnamespace AND c.relowner = n.nspowner
        WHERE c.oid = relation AND c.relkind = 'r'
          AND n.nspname = CASE WHEN producer IN ('billing', 'payment') THEN 'payment_owner'
                               WHEN producer = 'hypermesh' THEN 'plane_owner' END
          AND (producer = 'billing') = (c.relname = 'billing_records')
          AND EXISTS (
              SELECT 1 FROM pg_catalog.pg_trigger AS t JOIN pg_catalog.pg_proc AS p ON p.oid = t.tgfoid
              WHERE t.tgrelid = c.oid AND t.tgname = 'closure_source_write'
                AND t.tgtype = 29 AND t.tgenabled = 'A' AND t.tgqual IS NULL AND NOT t.tgisinternal
                AND t.tgargs = convert_to(producer, 'UTF8') || decode('00', 'hex')
                AND p.pronamespace = n.oid AND p.proowner = n.nspowner
                AND p.proname = 'guard_financial_source' AND p.prosecdef
          )
          AND EXISTS (
              SELECT 1 FROM pg_catalog.pg_trigger AS t JOIN pg_catalog.pg_proc AS p ON p.oid = t.tgfoid
              WHERE t.tgrelid = c.oid AND t.tgname = 'closure_source_truncate'
                AND t.tgtype = 34 AND t.tgenabled = 'A' AND t.tgqual IS NULL AND NOT t.tgisinternal
                AND p.pronamespace = n.oid AND p.proowner = n.nspowner
                AND p.proname = 'refuse_financial_source_truncate'
          )
    )
$$;

CREATE OR REPLACE FUNCTION user_owner.account_register_split_financial_producer(
    p_producer text, p_protocol integer, p_relations oid[]
) RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    PERFORM user_owner.account_lock_split_financial_registration();
    IF p_protocol IS DISTINCT FROM 1 OR p_producer IS NULL
       OR p_producer NOT IN ('billing', 'payment', 'hypermesh')
       OR cardinality(p_relations) NOT BETWEEN 1 AND 250 OR p_relations IS NULL
       OR cardinality(p_relations) <> (SELECT count(DISTINCT item) FROM unnest(p_relations) AS item)
       OR EXISTS (
           SELECT 1 FROM unnest(p_relations) AS item
           WHERE NOT user_owner.split_financial_source_fenced(p_producer, item)
       ) THEN
        RAISE EXCEPTION 'Native split financial source fences required' USING ERRCODE = '42501';
    END IF;
    -- A replay validates the same collection. A coverage change needs an
    -- explicit migration so a reduced set cannot silently supersede it.
    IF EXISTS (
        SELECT 1 FROM user_owner.split_financial_sources AS source
        WHERE source.producer = p_producer AND NOT (source.relation = ANY(p_relations))
    ) THEN
        RAISE EXCEPTION 'Cannot remove registered financial source coverage' USING ERRCODE = '42501';
    END IF;
    INSERT INTO user_owner.split_financial_sources (producer, relation, protocol)
    SELECT p_producer, item, p_protocol FROM unnest(p_relations) AS item
    ON CONFLICT (producer, relation) DO NOTHING;
END;
$$;

CREATE OR REPLACE FUNCTION user_owner.account_require_split_financial_coverage()
RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    PERFORM user_owner.account_lock_split_financial_registration();
    IF (SELECT count(DISTINCT producer) FROM user_owner.split_financial_sources) <> 3
       OR EXISTS (
           SELECT 1 FROM user_owner.split_financial_sources AS s
           WHERE NOT user_owner.split_financial_source_fenced(s.producer, s.relation)
       ) THEN
        RAISE EXCEPTION 'Complete native split financial scope required' USING ERRCODE = '42501';
    END IF;
END;
$$;

CREATE OR REPLACE FUNCTION user_owner.account_require_split_open_actor(p_subject text)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    PERFORM test_authority.require_test_database();
    IF p_subject IS NULL OR length(btrim(p_subject)) NOT BETWEEN 1 AND 512
       OR left(btrim(p_subject), 7) = 'apikey:' OR p_subject <> btrim(p_subject)
       OR current_setting('transaction_isolation') <> 'read committed' THEN
        RAISE EXCEPTION 'A current owner actor is required' USING ERRCODE = '42501';
    END IF;
    IF NOT pg_try_advisory_xact_lock_shared(hashtextextended('identity-retirement:' || p_subject, 0)) THEN
        RAISE EXCEPTION 'Owner actor admission must retry' USING ERRCODE = '40001';
    END IF;
    IF EXISTS (SELECT 1 FROM user_owner.identity_retirements WHERE subject = p_subject) THEN
        RAISE EXCEPTION 'Retired identity cannot receive owner access' USING ERRCODE = '42501';
    END IF;
END;
$$;

CREATE OR REPLACE FUNCTION user_owner.account_require_split_open_payment_actor(p_subject text)
RETURNS void LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT user_owner.account_require_split_open_actor(p_subject)
$$;

CREATE OR REPLACE FUNCTION user_owner.account_lock_split_financial_scope(
    p_subject text, p_closed_at timestamptz, p_tenant uuid, p_expected_epoch bigint
) RETURNS TABLE (renter_ids uuid[], actors text[])
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    original jsonb;
    aliases jsonb;
    users jsonb;
    prior_tenant text := current_setting('app.current_tenant_id', true);
BEGIN
    PERFORM user_owner.account_require_split_financial_coverage();
    IF p_subject IS NULL OR length(btrim(p_subject)) NOT BETWEEN 1 AND 512
       OR left(p_subject, 7) = 'apikey:' OR p_closed_at IS NULL OR NOT isfinite(p_closed_at)
       OR p_closed_at > transaction_timestamp() OR p_expected_epoch IS NULL
       OR current_setting('transaction_isolation') <> 'read committed' THEN
        RAISE EXCEPTION 'Complete native split financial scope required' USING ERRCODE = '42501';
    END IF;
    IF NOT pg_try_advisory_xact_lock(hashtextextended('identity-retirement:' || p_subject, 0)) THEN
        RAISE EXCEPTION 'Split financial scope must retry' USING ERRCODE = '40001';
    END IF;
    SELECT closure.effects INTO STRICT original FROM user_owner.account_lifecycles AS closure
    JOIN user_owner.identity_retirements AS identity ON identity.subject = closure.subject
    WHERE closure.subject = p_subject AND closure.closed_at = p_closed_at AND identity.retired_at <= p_closed_at
      AND closure.financial_epoch = p_expected_epoch AND closure.financial_deleted_at IS NULL
      AND closure.state IN ('closed', 'deleting') AND NOT closure.financial_hold
      AND closure.source = 'self_service' AND closure.requested_by = p_subject
      AND closure.effects @> '{"disposable_test_renter_verified":true,"scope_discovery":true,"identity":{"disabled":true}}'
      AND jsonb_typeof(closure.effects->'scope_tenants') = 'array'
    FOR UPDATE OF closure NOWAIT;

    IF p_tenant IS NULL THEN
        users := original->'platform_profile'->'user_ids';
        aliases := '[]'::jsonb;
    ELSE
        IF NOT (original->'scope_tenants' @> jsonb_build_array(p_tenant::text)) THEN
            RAISE EXCEPTION 'Tenant is outside the original closure scope' USING ERRCODE = '42501';
        END IF;
        PERFORM set_config('app.current_tenant_id', p_tenant::text, true);
        SELECT scope.user_ids, scope.effects->'api_keys'->'keys'
        INTO STRICT users, aliases FROM user_owner.account_lifecycle_scopes AS scope
        WHERE scope.subject = p_subject AND scope.tenant_id = p_tenant
          AND scope.effects @> '{"profile_inventory_complete":true}';
        PERFORM set_config('app.current_tenant_id', coalesce(prior_tenant, ''), true);
    END IF;
    IF jsonb_typeof(users) IS DISTINCT FROM 'array' OR jsonb_typeof(aliases) IS DISTINCT FROM 'array'
       OR jsonb_array_length(users) > 10000 OR jsonb_array_length(aliases) > 10000
       OR EXISTS (SELECT 1 FROM jsonb_array_elements_text(users) AS item WHERE item IS NULL)
       OR EXISTS (SELECT 1 FROM jsonb_array_elements(aliases) AS item WHERE item->>'id' IS NULL) THEN
        RAISE EXCEPTION 'Original renter and API key identifiers required' USING ERRCODE = '42501';
    END IF;
    RETURN QUERY SELECT
        ARRAY(SELECT DISTINCT item::uuid FROM jsonb_array_elements_text(users) AS item ORDER BY item::uuid),
        ARRAY[p_subject] || ARRAY(
            SELECT DISTINCT 'apikey:' || (item->>'id')::uuid::text
            FROM jsonb_array_elements(aliases) AS item ORDER BY 1
        );
END;
$$;

CREATE OR REPLACE FUNCTION user_owner.account_lock_split_personal_scope(
    p_subject text, p_closed_at timestamptz, p_tenant uuid, p_expected_epoch bigint
) RETURNS TABLE (renter_ids uuid[], actors text[])
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    RETURN QUERY SELECT scope.renter_ids, scope.actors
    FROM user_owner.account_lock_split_financial_scope(p_subject, p_closed_at, p_tenant, p_expected_epoch) AS scope;
    IF NOT EXISTS (
        SELECT 1 FROM user_owner.account_lifecycles WHERE subject = p_subject AND state = 'deleting'
    ) THEN
        RAISE EXCEPTION 'Personal erasure must be started' USING ERRCODE = '42501';
    END IF;
END;
$$;

CREATE OR REPLACE FUNCTION user_owner.erase_test_subscription_links(
    p_subject text, p_closed_at timestamptz, p_tenant uuid, p_epoch bigint, p_limit integer
) RETURNS TABLE(processed integer, remaining boolean)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE renters uuid[];
    prior_tenant text := current_setting('app.current_tenant_id', true);
    changed integer;
BEGIN
    IF p_limit IS NULL OR p_limit NOT BETWEEN 1 AND 100 THEN
        RAISE EXCEPTION 'Bounded subscription link cleanup required' USING ERRCODE = '42501';
    END IF;
    SELECT scope.renter_ids INTO STRICT renters
    FROM user_owner.account_lock_split_personal_scope(p_subject, p_closed_at, p_tenant, p_epoch) AS scope;
    PERFORM set_config('app.current_tenant_id', coalesce(p_tenant::text, ''), true);
    UPDATE user_owner.subscription_plans plan SET user_id = NULL
    WHERE plan.tenant_id IS NOT DISTINCT FROM p_tenant AND plan.id IN (
        SELECT owned.id FROM user_owner.subscription_plans owned
        WHERE owned.tenant_id IS NOT DISTINCT FROM p_tenant AND owned.user_id = ANY(renters)
        ORDER BY owned.id LIMIT p_limit FOR UPDATE NOWAIT
    );
    GET DIAGNOSTICS changed = ROW_COUNT;
    RETURN QUERY SELECT changed, EXISTS (
        SELECT 1 FROM user_owner.subscription_plans plan
        WHERE plan.tenant_id IS NOT DISTINCT FROM p_tenant AND plan.user_id = ANY(renters)
    );
    PERFORM set_config('app.current_tenant_id', coalesce(prior_tenant, ''), true);
END;
$$;

CREATE OR REPLACE FUNCTION user_owner.account_authorize_split_financial_delete(
    p_subject text, p_closed_at timestamptz, p_tenant uuid, p_epoch bigint, p_relation oid, p_image jsonb
) RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    source_name text;
BEGIN
    PERFORM user_owner.account_lock_split_financial_scope(p_subject, p_closed_at, p_tenant, p_epoch);
    IF p_image IS NULL OR jsonb_typeof(p_image) <> 'object'
       OR NOT EXISTS (SELECT 1 FROM user_owner.split_financial_sources WHERE relation = p_relation) THEN
        RAISE EXCEPTION 'Registered exact TEST financial row required' USING ERRCODE = '42501';
    END IF;
    SELECT n.nspname::text || '.' || c.relname INTO STRICT source_name
    FROM pg_catalog.pg_class AS c JOIN pg_catalog.pg_namespace AS n ON n.oid = c.relnamespace
    WHERE c.oid = p_relation;
    IF source_name = 'payment_owner.payer_mismatch_accounts' THEN
        IF p_tenant IS NOT NULL
           OR p_image->>'account_key' IS DISTINCT FROM encode(sha256(convert_to(p_subject, 'UTF8')), 'hex')
           OR (p_image->>'reserved_count')::int IS DISTINCT FROM 0
           OR (p_image->>'reserved_cents')::bigint IS DISTINCT FROM 0
           OR NOT coalesce(isfinite((p_image->>'financial_retain_until')::timestamptz)
                           AND (p_image->>'financial_retain_until')::timestamptz <= transaction_timestamp(), false) THEN
            RAISE EXCEPTION 'Unreserved native payer risk required' USING ERRCODE = '42501';
        END IF;
    ELSIF source_name = 'plane_owner.hypermesh_payment_callback_claims' THEN
        IF p_tenant IS NULL OR p_image->>'tenant_id' IS DISTINCT FROM p_tenant::text
           OR NOT coalesce(isfinite((p_image->>'expires_at')::timestamptz)
                           AND (p_image->>'expires_at')::timestamptz <= transaction_timestamp(), false) THEN
            RAISE EXCEPTION 'Expired tenant callback claim required' USING ERRCODE = '42501';
        END IF;
    ELSE
        RAISE EXCEPTION 'No split TEST erasure contract for this source' USING ERRCODE = '42501';
    END IF;
    INSERT INTO user_owner.split_financial_delete_permissions VALUES
        (pg_current_xact_id(), p_relation, sha256(convert_to(p_image::text, 'UTF8')));
END;
$$;

CREATE OR REPLACE FUNCTION user_owner.account_guard_split_financial_write(
    p_producer text, p_relation oid, p_old jsonb, p_new jsonb
) RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    PERFORM test_authority.require_test_database();
    IF current_setting('transaction_isolation') <> 'read committed'
       OR (p_old IS NULL AND p_new IS NULL)
       OR NOT EXISTS (
           SELECT 1 FROM user_owner.split_financial_sources
           WHERE producer = p_producer AND relation = p_relation
       ) THEN
        RAISE EXCEPTION 'Registered split financial write required' USING ERRCODE = '42501';
    END IF;
    IF NOT pg_try_advisory_xact_lock_shared(hashtextextended('user_owner.split_financial_sources', 0)) THEN
        RAISE EXCEPTION 'Native split financial write must retry' USING ERRCODE = '40001';
    END IF;
    IF p_new IS NULL AND EXISTS (
        SELECT 1 FROM pg_catalog.pg_class AS c JOIN pg_catalog.pg_namespace AS n ON n.oid = c.relnamespace
        WHERE c.oid = p_relation AND (n.nspname, c.relname) IN (
            ('payment_owner', 'payer_mismatch_accounts'),
            ('plane_owner', 'hypermesh_payment_callback_claims')
        )
    ) THEN
        DELETE FROM user_owner.split_financial_delete_permissions AS permission
        WHERE permission.transaction_id = pg_current_xact_id() AND permission.relation = p_relation
          AND permission.row_digest = sha256(convert_to(p_old::text, 'UTF8'));
        IF NOT FOUND THEN
            RAISE EXCEPTION 'Exact split TEST delete permission required' USING ERRCODE = '42501';
        END IF;
    END IF;
END;
$$;

REVOKE ALL ON FUNCTION user_owner.account_lock_split_financial_registration(),
    user_owner.split_financial_source_fenced(text,oid),
    user_owner.account_register_split_financial_producer(text,integer,oid[]),
    user_owner.account_require_split_financial_coverage(),
    user_owner.account_require_split_open_payment_actor(text),
    user_owner.account_require_split_open_actor(text),
    user_owner.account_lock_split_financial_scope(text,timestamptz,uuid,bigint),
    user_owner.account_lock_split_personal_scope(text,timestamptz,uuid,bigint),
    user_owner.erase_test_subscription_links(text,timestamptz,uuid,bigint,integer),
    user_owner.account_authorize_split_financial_delete(text,timestamptz,uuid,bigint,oid,jsonb),
    user_owner.account_guard_split_financial_write(text,oid,jsonb,jsonb) FROM PUBLIC;

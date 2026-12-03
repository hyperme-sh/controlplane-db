-- Return typed native links for an installed source image. A link is a
-- lookup key in this tenant, never a subject binding or deletion permission.
CREATE OR REPLACE FUNCTION user_owner.account_split_inherited_references(
    p_relation oid, p_tenant uuid, p_image jsonb
) RETURNS jsonb LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    source_name text;
    payload jsonb;
    item jsonb;
    reference_column text;
    reference_name text;
    unresolved constant jsonb := '{"state":"unresolved","references":[]}'::jsonb;
BEGIN
    IF p_tenant IS NULL OR jsonb_typeof(p_image) IS DISTINCT FROM 'object'
       OR p_image->>'tenant_id' IS DISTINCT FROM p_tenant::text THEN
        RETURN unresolved;
    END IF;
    SELECT n.nspname::text || '.' || c.relname INTO source_name
    FROM user_owner.split_financial_sources AS s
    JOIN pg_catalog.pg_class AS c ON c.oid = s.relation
    JOIN pg_catalog.pg_namespace AS n ON n.oid = c.relnamespace
    WHERE s.relation = p_relation
      AND user_owner.split_financial_source_fenced(s.producer, s.relation);
    CASE source_name
        WHEN 'payment_owner.payment_obligations',
             'payment_owner.payment_allocations',
             'payment_owner.payment_allocation_refunds' THEN
            payload := p_image;
        WHEN 'payment_owner.payment_outcome_inbox' THEN
            payload := jsonb_build_object('lease_id', p_image->>'closure_lease_id',
                                          'billing_record_id', p_image->>'closure_billing_record_id');
        WHEN 'plane_owner.hypermesh_meter_admissions',
             'plane_owner.hypermesh_meter_forwards',
             'plane_owner.hypermesh_meter_readings',
             'plane_owner.hypermesh_token_attempts' THEN
            reference_column := 'lease_id';
        WHEN 'payment_owner.connect_access_results' THEN
            reference_column := 'grant_id';
            reference_name := 'connect_access_grant_id';
        WHEN 'payment_owner.connect_method_changes', 'payment_owner.connect_payout_locations' THEN
            IF NOT coalesce(pg_input_is_valid(p_image->>'host_org_id', 'uuid'), false)
               OR NOT coalesce(pg_input_is_valid(p_image->>'enrollment_attempt_id', 'uuid'), false) THEN
                RETURN unresolved;
            END IF;
            item := jsonb_build_object('host_organization_id', (p_image->>'host_org_id')::uuid,
                                       'connect_enrollment_attempt_id', (p_image->>'enrollment_attempt_id')::uuid);
        WHEN 'payment_owner.connect_access_states', 'payment_owner.connect_postal_policy' THEN
            reference_column := 'host_org_id';
            reference_name := 'host_organization_id';
        WHEN 'plane_owner.visor_bots' THEN
            reference_column := 'owner_id';
            reference_name := 'squad_account_owner_id';
        WHEN 'plane_owner.squad_bot_bindings' THEN
            IF NOT coalesce(p_image->>'owner_sea_pubkey' ~ '^[A-Za-z0-9_-]{43}[.][A-Za-z0-9_-]{43}$', false) THEN
                RETURN unresolved;
            END IF;
            item := jsonb_build_object('squad_owner_key', p_image->>'owner_sea_pubkey');
        WHEN 'payment_owner.event_inbox', 'payment_owner.service_outbox',
             'plane_owner.event_inbox', 'plane_owner.service_outbox' THEN
            item := p_image->'envelope';
            payload := item->'payload';
            IF item->'schema_version' IS DISTINCT FROM '1'::jsonb
               OR item->>'tenant_id' IS DISTINCT FROM p_tenant::text
               OR payload->>'tenant_id' IS DISTINCT FROM p_tenant::text
               OR (item->>'service', item->>'event_type') NOT IN (
                   ('hypermesh-plane', 'hypermesh.lease.outcome.v1'),
                   ('payment-service', 'payment.obligation.recorded.v1'),
                   ('hypermesh-plane', 'plane.lease.usage.recorded.v1')
               ) OR item->>'service' IS NULL OR item->>'event_type' IS NULL THEN
                RETURN unresolved;
            END IF;
            IF item->>'event_type' = 'plane.lease.usage.recorded.v1' THEN
                IF NOT coalesce(pg_input_is_valid(payload->>'lease_id', 'uuid'), false)
                   OR NOT coalesce(pg_input_is_valid(payload->>'reading_id', 'uuid'), false) THEN
                    RETURN unresolved;
                END IF;
                RETURN jsonb_build_object('state', 'links', 'references', jsonb_build_array(jsonb_build_object(
                    'lease_id', (payload->>'lease_id')::uuid, 'meter_reading_id', (payload->>'reading_id')::uuid
                )));
            END IF;
            item := NULL;
        ELSE
            RETURN unresolved;
    END CASE;
    IF reference_column IS NOT NULL THEN
        IF NOT coalesce(pg_input_is_valid(p_image->>reference_column, 'uuid'), false) THEN
            RETURN unresolved;
        END IF;
        item := jsonb_build_object(coalesce(reference_name, reference_column),
                                   (p_image->>reference_column)::uuid);
    ELSIF item IS NULL THEN
        IF NOT coalesce(pg_input_is_valid(payload->>'lease_id', 'uuid'), false)
           OR NOT coalesce(pg_input_is_valid(payload->>'billing_record_id', 'uuid'), false) THEN
            RETURN unresolved;
        END IF;
        item := jsonb_build_object('lease_id', (payload->>'lease_id')::uuid,
                                   'billing_record_id', (payload->>'billing_record_id')::uuid);
    END IF;
    RETURN jsonb_build_object('state', 'links', 'references', jsonb_build_array(item));
END;
$$;

REVOKE ALL ON FUNCTION user_owner.account_split_inherited_references(oid,uuid,jsonb) FROM PUBLIC;

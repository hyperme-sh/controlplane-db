"""Check persisted identifier widths for both allocation stores."""
import psycopg
import pytest

import test_storage_groups as groups
import test_storage_media as media
from test_storage_owner import database


@pytest.mark.integration
@pytest.mark.parametrize("store", [groups, media], ids=["groups", "media"])
def test_only_p384_allocations_are_accepted(database, store, monkeypatch):
    _, app, _, _ = database
    tenant, _ = store.initialize(database)
    store.insert(app, tenant)
    with pytest.raises(psycopg.errors.CheckViolation):
        store.insert(app, tenant, store.SECOND.replace("a" * 192, "a" * 128))
    monkeypatch.setattr(store, "OWNER", "a" * 43 + "." + "b" * 43)
    with pytest.raises(psycopg.errors.CheckViolation):
        store.insert(app, tenant, store.SECOND)

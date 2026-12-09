"""Check persisted identifier widths for both allocation stores."""
import psycopg
import pytest

import test_storage_groups as groups
import test_storage_media as media
from test_storage_owner import database


@pytest.mark.integration
@pytest.mark.parametrize("store", [groups, media], ids=["groups", "media"])
def test_p384_allocation_and_legacy_row_coexist(database, store, monkeypatch):
    _, app, _, _ = database
    tenant, _ = store.initialize(database)
    store.insert(app, tenant)
    monkeypatch.setattr(store, "OWNER", "a" * 64 + "." + "b" * 64)
    store.insert(app, tenant, store.OBJECT.replace("a" * 128, "a" * 192))
    with pytest.raises(psycopg.errors.CheckViolation):
        store.insert(app, tenant, store.SECOND.replace("a" * 128, "a" * 160))

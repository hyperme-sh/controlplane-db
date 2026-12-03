"""Runtime metadata contracts, without a database server."""
import pytest

from controlplane_db.base import Base
import controlplane_db.models
from controlplane_db.session import async_engine_from_url, normalize_database_url


def test_generic_budget_model_is_tenant_bound():
    table = Base.metadata.tables['crypto_agent_budgets']
    assert 'tenant_id' in table.columns
    assert not table.columns['tenant_id'].nullable


def test_postgres_driver_normalization_preserves_connection_scope():
    value = normalize_database_url('postgresql://caller:password@db.example:5432/tenant_db')
    assert 'caller:password@db.example:5432/tenant_db' in value
    assert value.startswith('postgresql')


@pytest.mark.parametrize('configured', [None, '', '   '])
def test_database_engine_requires_an_explicit_url(monkeypatch, configured):
    if configured is None:
        monkeypatch.delenv('DATABASE_URL', raising=False)
    else:
        monkeypatch.setenv('DATABASE_URL', configured)

    with pytest.raises(ValueError, match='DATABASE_URL is required'):
        async_engine_from_url()


def test_database_engine_uses_configured_url_and_accepts_explicit_override(monkeypatch):
    monkeypatch.setenv('DATABASE_URL', 'postgresql://configured@db.example/db')

    configured = async_engine_from_url()
    explicit = async_engine_from_url('postgresql://override@db.example/db')

    assert configured.url.drivername == 'postgresql+asyncpg'
    assert configured.url.username == 'configured'
    assert explicit.url.username == 'override'

"""DATABASE_URL has no built-in default; configuration contracts, without a database server."""
import pytest

from controlplane_db.session import async_engine_from_url, default_database_url


def test_session_requires_database_url(monkeypatch):
    monkeypatch.delenv('DATABASE_URL', raising=False)
    with pytest.raises(ValueError, match='DATABASE_URL is required'):
        default_database_url()
    monkeypatch.setenv('DATABASE_URL', '')
    with pytest.raises(ValueError, match='DATABASE_URL is required'):
        default_database_url()


def test_session_uses_configured_database_url(monkeypatch):
    monkeypatch.setenv('DATABASE_URL', 'postgresql://app@db.example/tenant')
    assert default_database_url() == 'postgresql://app@db.example/tenant'
    assert async_engine_from_url().url.host == 'db.example'


def test_explicit_engine_url_needs_no_environment(monkeypatch):
    monkeypatch.delenv('DATABASE_URL', raising=False)
    engine = async_engine_from_url('postgresql://app@explicit.example/tenant')
    assert engine.url.host == 'explicit.example'


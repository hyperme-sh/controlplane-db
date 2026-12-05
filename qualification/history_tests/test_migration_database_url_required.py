"""Checkout-only configuration contracts for the unshipped migration code."""
import ast
import os
from pathlib import Path

import pytest


def _alembic_sync_url():
    # env.py runs migrations on import, so load only its URL function.
    source = (Path(__file__).parents[2] / 'src' / 'controlplane_db' / 'alembic' / 'env.py').read_text()
    function = next(node for node in ast.parse(source).body
                    if isinstance(node, ast.FunctionDef) and node.name == 'get_sync_url')
    namespace = {'os': os}
    exec(compile(ast.Module([function], []), 'env.py', 'exec'), namespace)
    return namespace['get_sync_url']


def test_alembic_requires_and_normalizes_database_url(monkeypatch):
    get_sync_url = _alembic_sync_url()
    monkeypatch.delenv('DATABASE_URL', raising=False)
    with pytest.raises(ValueError, match='DATABASE_URL is required'):
        get_sync_url()
    monkeypatch.setenv('DATABASE_URL', 'postgresql://app@db.example/tenant')
    assert get_sync_url() == 'postgresql+psycopg://app@db.example/tenant'

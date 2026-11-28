"""Regression tests: the server fails loudly when its database is unreachable and keeps the password private."""

import pytest

from app.core.config import settings
from app.db import database


async def test_unreachable_database_stops_startup_without_leaking_the_password(monkeypatch, caplog):
    before = database.engine
    monkeypatch.setattr(settings, "DATABASE_URL", "postgresql+asyncpg://app:hunter2-secret@127.0.0.1:1/app")
    with pytest.raises(RuntimeError) as raised:
        await database.init_engine()
    assert "Could not connect" in str(raised.value)
    assert "hunter2-secret" not in str(raised.value) + caplog.text
    assert database.engine is before, "there must be no quiet switch to another database"


def test_ranking_matrix_route_is_declared_once():
    from app.api.v1.settings import router

    paths = [(route.path, tuple(sorted(route.methods))) for route in router.routes]
    assert len(paths) == len(set(paths)), paths

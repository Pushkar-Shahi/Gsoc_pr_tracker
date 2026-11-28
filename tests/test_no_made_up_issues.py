"""Regression tests: every listed issue comes from GitHub or from a person; the app writes none itself."""

import uuid
from unittest.mock import AsyncMock, MagicMock

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app import main
from app.core.security import generate_session_token
from app.db.database import get_db
from app.models.models import Base, Issue, Repository, Task
from app.services.discovery_service import DiscoveryService

# One of the hand-written samples that earlier versions saved.
SAMPLE_ID = 6420284632
SAMPLE_TITLE = "Optimize message rendering performance in web app stream view"


@pytest.fixture
async def empty_database(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/empty.db")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


async def stored_titles(factory):
    async with factory() as db:
        return sorted((await db.execute(select(Issue.title))).scalars().all())


def start_up_on(monkeypatch, factory):
    monkeypatch.setattr(main, "get_session_factory", AsyncMock(return_value=factory))
    return main.seed_initial_data_if_needed()


async def test_an_empty_installation_stays_empty(empty_database, monkeypatch):
    await start_up_on(monkeypatch, empty_database)

    async def use_empty_database():
        async with empty_database() as db:
            yield db

    main.app.dependency_overrides[get_db] = use_empty_database
    headers = {"Authorization": f"Bearer {generate_session_token('admin')}"}
    try:
        async with AsyncClient(transport=ASGITransport(app=main.app), base_url="http://test", headers=headers) as client:
            listed = await client.get("/api/v1/issues")
            organizations = await client.get("/api/v1/issues/organizations")
    finally:
        main.app.dependency_overrides.pop(get_db, None)
    assert listed.status_code == 200, listed.text
    assert listed.json()["total"] == 0 and listed.json()["items"] == []
    assert organizations.json()["total_issues"] == 0

    # A scan that gets nothing back from GitHub adds nothing either.
    github = MagicMock()
    github.token = None
    github.rate_limit_remaining = github.rate_limit_limit = 5000
    github.get_repo_issues = AsyncMock(return_value=[])
    github.search_issues = AsyncMock(return_value={"items": []})
    async with empty_database() as db:
        await DiscoveryService(db=db, github_client=github).run_discovery_sync(force_refresh=True, page_limit=1)

    assert await stored_titles(empty_database) == []


async def test_saved_samples_are_removed_at_start_up_without_losing_work(empty_database, monkeypatch):
    async with empty_database() as db:
        repository = Repository(owner="zulip", name="zulip", full_name="zulip/zulip", html_url="https://github.com/zulip/zulip")
        db.add(repository)
        await db.flush()

        def issue(github_id, title, **fields):
            row = Issue(id=uuid.uuid4().hex, repository_id=repository.id, github_id=github_id, issue_number=github_id % 100000,
                        title=title, html_url="https://github.com/zulip/zulip/issues/1", state="open", is_eligible=True, **fields)
            db.add(row)
            return row

        issue(SAMPLE_ID, SAMPLE_TITLE)
        started = issue(6420284633, "Make Redis DB index configurable via REDIS_DB setting")
        issue(6420284634, "A real title that a later scan wrote over the sample")
        issue(123456, "An ordinary issue from GitHub")
        await db.flush()
        db.add(Task(issue_id=started.id, workflow_state="COLLABORATIVE_WORK"))
        await db.commit()
        started_id = started.id

    await start_up_on(monkeypatch, empty_database)
    await start_up_on(monkeypatch, empty_database)

    assert await stored_titles(empty_database) == [
        "A real title that a later scan wrote over the sample",
        "An ordinary issue from GitHub",
        "Make Redis DB index configurable via REDIS_DB setting",
    ]
    async with empty_database() as db:
        kept = await db.get(Issue, started_id)
        assert kept.is_eligible is False and "sample" in kept.ineligibility_reason.lower()
        assert (await db.execute(select(Task).where(Task.issue_id == started_id))).scalars().first() is not None

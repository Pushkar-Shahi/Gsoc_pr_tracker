"""Regression tests: scans never destroy people's work, and an unchecked issue is never called free."""

import uuid
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from httpx import ASGITransport, AsyncClient

from app.api.v1 import issues as issues_api
from app.core.security import generate_session_token
from app.db.database import get_session_factory
from app.main import app
from app.models.models import Issue, Repository, Task
from app.services import background_worker
from app.services.discovery_service import DiscoveryService, retire_issue
from app.services.github_client import GitHubClient, LinkedPrCheckError

LONG_AGO = datetime.utcnow() - timedelta(days=30)


async def add_issue(db, with_task=False, **fields):
    name = f"scan-{uuid.uuid4().hex[:10]}"
    repository = Repository(owner="scan", name=name, full_name=f"scan/{name}", html_url=f"https://github.com/scan/{name}")
    db.add(repository)
    await db.flush()
    values = dict(github_id=uuid.uuid4().int % 10**12, issue_number=1, title=name, state="open", is_eligible=True,
                  html_url=f"https://github.com/scan/{name}/issues/1", last_verified_at=LONG_AGO)
    values.update(fields)
    issue = Issue(repository_id=repository.id, **values)
    db.add(issue)
    await db.flush()
    if with_task:
        db.add(Task(issue_id=issue.id, workflow_state="COLLABORATIVE_WORK"))
    await db.commit()
    return issue.id


async def test_scan_cleanup_removes_only_old_issues_that_the_scanner_added():
    factory = await get_session_factory()
    async with factory() as db:
        old = await add_issue(db)
        kept = [
            await add_issue(db, last_verified_at=datetime.utcnow()),
            await add_issue(db, imported_by_user=True),
            await add_issue(db, with_task=True),
            await add_issue(db, tenant_id="some-private-org"),
            await add_issue(db, bounty_amount=50.0),
        ]
        just_seen = await add_issue(db)
        await DiscoveryService(db=db, github_client=MagicMock())._remove_stale_issues([just_seen])
        db.expire_all()
        assert await db.get(Issue, old) is None
        for issue_id in [*kept, just_seen]:
            assert await db.get(Issue, issue_id) is not None


@pytest.mark.parametrize("fields,with_task,deleted", [
    ({}, False, True),
    ({}, True, False),
    ({"imported_by_user": True}, False, False),
])
async def test_an_issue_that_is_no_longer_free_keeps_peoples_work(fields, with_task, deleted):
    factory = await get_session_factory()
    async with factory() as db:
        issue_id = await add_issue(db, with_task=with_task, **fields)
        assert await retire_issue(db, await db.get(Issue, issue_id), "Assigned on GitHub") is deleted
        await db.commit()
        db.expire_all()
        issue = await db.get(Issue, issue_id)
        if deleted:
            assert issue is None
        else:
            assert issue.is_eligible is False and issue.ineligibility_reason == "Assigned on GitHub"


async def test_reconciliation_keeps_the_task_when_the_contributor_gets_assigned(monkeypatch):
    factory = await get_session_factory()
    async with factory() as db:
        mine = await add_issue(db, with_task=True)
    github = AsyncMock(spec=GitHubClient)

    async def get_issue(owner, repo, number):
        return {"state": "open", "assignees": [{"login": "me"}]} if owner == "scan" else None

    github.get_issue.side_effect = get_issue
    monkeypatch.setattr(background_worker, "GitHubClient", lambda **kwargs: github)
    await background_worker.reconcile_inbox_issues_upstream(factory, max_issues=None, purge=True)
    async with factory() as db:
        issue = await db.get(Issue, mine)
        assert issue is not None and issue.is_eligible is False
        from sqlalchemy import select
        assert (await db.execute(select(Task).where(Task.issue_id == mine))).scalars().first() is not None


async def test_loading_the_list_never_deletes_peoples_work():
    factory = await get_session_factory()
    async with factory() as db:
        mine = await add_issue(db, with_task=True, assignees=[{"login": "me"}])
        title = (await db.get(Issue, mine)).title
    headers = {"Authorization": f"Bearer {generate_session_token('admin')}"}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        res = await client.get("/api/v1/issues", headers=headers, params={"query": title, "availability": "all",
                                                                          "unassigned_only": False})
        assert res.status_code == 200, res.text
        assert res.json()["items"] == []
    async with factory() as db:
        assert await db.get(Issue, mine) is not None


def github_answering(monkeypatch, answer):
    async def get(self, url, **kwargs):
        status, body, headers = answer(str(url))
        return httpx.Response(status, json=body, headers=headers, request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx.AsyncClient, "get", get)


async def test_a_check_that_could_not_run_is_not_an_empty_result(monkeypatch):
    github_answering(monkeypatch, lambda url: (403, {"message": "rate limited"}, {"x-ratelimit-remaining": "0"}))
    with pytest.raises(LinkedPrCheckError):
        await GitHubClient(token="t").get_issue_linked_prs("o", "r", 5)


async def test_a_successful_check_with_nothing_found_is_empty(monkeypatch):
    def answer(url):
        if "timeline" in url:
            return 200, [], {}
        return 404, {}, {}

    github_answering(monkeypatch, answer)
    assert await GitHubClient(token="t").get_issue_linked_prs("o", "r", 5) == []


async def test_search_and_general_limits_are_counted_separately(monkeypatch):
    searches = []

    def answer(url):
        if "timeline" in url:
            return 200, [], {"x-ratelimit-remaining": "4000", "x-ratelimit-resource": "core"}
        if "search/issues" in url:
            searches.append(url)
            return 200, {"items": []}, {"x-ratelimit-remaining": "9", "x-ratelimit-resource": "search"}
        return 404, {}, {}

    github_answering(monkeypatch, answer)
    client = GitHubClient(token="t")
    await client.get_issue_linked_prs("o", "r", 5)
    await client.get_issue_linked_prs("o", "r", 6)
    assert client.rate_limit_remaining == 4000
    assert len(searches) == 2, "a small search allowance must not switch the search off"


async def test_scan_does_not_add_issues_it_could_not_check():
    factory = await get_session_factory()
    async with factory() as db:
        repo_name = f"scan/unchecked-{uuid.uuid4().hex[:8]}"
        number = uuid.uuid4().int % 10**9
        github = MagicMock()
        github.token = None
        github.rate_limit_remaining = 5000
        github.rate_limit_limit = 5000
        github.get_repo_issues = AsyncMock(return_value=[])
        github.get_repository = AsyncMock(return_value={"stargazers_count": 5, "license": {"spdx_id": "MIT"}})
        github.search_issues = AsyncMock(return_value={"items": [{
            "id": number, "number": 1, "title": "Unchecked", "body": "", "state": "open", "labels": [], "assignees": [],
            "html_url": f"https://github.com/{repo_name}/issues/1",
            "repository_url": f"https://api.github.com/repos/{repo_name}",
        }]})
        github.get_issue_linked_prs = AsyncMock(side_effect=LinkedPrCheckError("limit"))
        await DiscoveryService(db=db, github_client=github).run_discovery_sync(force_refresh=True, page_limit=1)
        from sqlalchemy import select
        assert (await db.execute(select(Issue).where(Issue.github_id == number))).scalars().first() is None


async def test_checking_one_issue_says_when_github_could_not_be_asked(monkeypatch):
    factory = await get_session_factory()
    async with factory() as db:
        issue_id = await add_issue(db)
    monkeypatch.setattr(issues_api.GitHubClient, "get_issue_linked_prs",
                        AsyncMock(side_effect=LinkedPrCheckError("limit")))
    headers = {"Authorization": f"Bearer {generate_session_token('admin')}"}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        res = await client.get(f"/api/v1/issues/{issue_id}/live-availability", headers=headers)
    assert res.status_code == 503, res.text
    async with factory() as db:
        assert (await db.get(Issue, issue_id)).last_verified_at == LONG_AGO

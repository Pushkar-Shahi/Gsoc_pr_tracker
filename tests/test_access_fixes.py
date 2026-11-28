"""Regression tests: an ordinary user cannot change shared data, other people's work, server settings or their plan."""

import hashlib
import hmac
import uuid
from unittest.mock import AsyncMock

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.api.v1 import auth, tasks, tracker
from app.core.config import settings
from app.core.security import generate_session_token
from app.db.database import get_session_factory
from app.main import app
from app.models.models import Issue, PlatformSettings, Repository, Task
from app.services.github_client import GitHubClient

API = "/api/v1"
ADMIN = {"Authorization": f"Bearer {generate_session_token('admin')}"}


@pytest.fixture
async def client(monkeypatch):
    monkeypatch.setattr(auth, "trigger_login_discovery_scan", lambda: None)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


async def new_user(client):
    email = f"u-{uuid.uuid4().hex[:12]}@example.invalid"
    res = await client.post(f"{API}/auth/signup", json={"email": email, "password": "test-password-1"})
    assert res.status_code == 200, res.text
    headers = {"Authorization": f"Bearer {res.json()['token']}"}
    me = (await client.get(f"{API}/auth/me", headers=headers)).json()
    return headers, me


async def new_issue():
    factory = await get_session_factory()
    async with factory() as db:
        name = f"acc-{uuid.uuid4().hex[:10]}"
        repository = Repository(owner="acc", name=name, full_name=f"acc/{name}", html_url=f"https://github.com/acc/{name}",
                                license_spdx="MIT", primary_language="Python")
        db.add(repository)
        await db.flush()
        issue = Issue(repository_id=repository.id, github_id=uuid.uuid4().int % 10**12, issue_number=1, title=name,
                      html_url=f"https://github.com/acc/{name}/issues/1", state="open", is_eligible=True,
                      license_status="VERIFIED_OSI")
        db.add(issue)
        await db.commit()
        return issue.id, name


async def new_task(me, issue_id=None, **fields):
    issue_id = issue_id or (await new_issue())[0]
    factory = await get_session_factory()
    async with factory() as db:
        task = Task(issue_id=issue_id, tenant_id=me["tenant_id"], user_id=me["id"], **fields)
        db.add(task)
        await db.commit()
        return task.id


async def row(model, key):
    factory = await get_session_factory()
    async with factory() as db:
        return await db.get(model, key)


def offline_github(monkeypatch, module):
    github = AsyncMock(spec=GitHubClient)
    github.token = "test-token"
    github.get_issue.return_value = None
    github.post_issue_comment.return_value = {"success": True, "comment_id": 1}
    monkeypatch.setattr(module, "get_github_client", AsyncMock(return_value=github))
    return github


# ---------------------------------------------------------------------------
# Server settings
# ---------------------------------------------------------------------------

async def test_ordinary_user_cannot_change_server_settings(client):
    headers, _ = await new_user(client)
    await client.get(f"{API}/settings", headers=ADMIN)
    before = await row(PlatformSettings, 1)

    res = await client.put(f"{API}/settings", headers=headers, json={"github_token": "ghp_attacker"})
    assert res.status_code == 403

    marker = f"/tmp/{uuid.uuid4().hex}"
    res = await client.put(f"{API}/settings", headers=headers, json={
        "github_username": "attacker", "workspace_root": marker, "antigravity_app_path": marker,
        "auto_publish_pr": True, "skills_profile": ["cobol"],
        "discovery_filters": {"_admin_runtime": {"upi_vpa": "attacker@bank"}},
    })
    assert res.status_code == 200, res.text
    assert res.json()["skills_profile"] == ["cobol"], "their own preferences are still saved"

    after = await row(PlatformSettings, 1)
    for field in ("github_token", "github_username", "workspace_root", "antigravity_app_path", "auto_publish_pr",
                  "skills_profile", "discovery_filters"):
        assert getattr(after, field) == getattr(before, field), field


async def test_admin_can_still_change_server_settings(client):
    marker = f"admin-{uuid.uuid4().hex[:8]}"
    res = await client.put(f"{API}/settings", headers=ADMIN, json={"github_username": marker})
    assert res.status_code == 200, res.text
    assert (await row(PlatformSettings, 1)).github_username == marker


async def test_ordinary_user_cannot_post_comments_with_the_server_token(client, monkeypatch):
    headers, me = await new_user(client)
    task_id = await new_task(me, workflow_state="ASSIGNMENT_REQUEST_REQUIRED")
    github = offline_github(monkeypatch, tasks)
    res = await client.post(f"{API}/tasks/{task_id}/assignment/approve", headers=headers,
                            json={"approved_comment": "spam"})
    assert res.status_code == 403
    github.post_issue_comment.assert_not_called()


# ---------------------------------------------------------------------------
# Other people's tasks
# ---------------------------------------------------------------------------

async def test_users_only_remove_their_own_tracked_items(client):
    alice_headers, alice = await new_user(client)
    mallory_headers, mallory = await new_user(client)
    theirs = await new_task(alice)
    mine = await new_task(mallory)

    assert (await client.delete(f"{API}/tracker/{theirs}", headers=mallory_headers)).status_code == 404
    res = await client.delete(f"{API}/tracker/all", headers=mallory_headers)
    assert res.status_code == 200 and res.json()["removed"] == 1
    assert await row(Task, theirs) is not None
    assert await row(Task, mine) is None
    assert (await client.delete(f"{API}/tracker/{theirs}", headers=alice_headers)).status_code == 200


async def test_tracker_totals_and_sync_cover_only_your_organization(client, monkeypatch):
    _, alice = await new_user(client)
    headers, mallory = await new_user(client)
    await new_task(alice)
    await new_task(mallory)
    github = offline_github(monkeypatch, tracker)

    assert (await client.get(f"{API}/tracker/stats", headers=headers)).json()["total_tracked"] == 1
    res = await client.post(f"{API}/tracker/sync-all", headers=headers)
    assert res.status_code == 200, res.text
    assert github.get_issue.await_count == 1


# ---------------------------------------------------------------------------
# Shared issues
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("method,path", [
    ("delete", "/issues/{issue}"),
    ("post", "/issues/clear-inbox"),
    ("post", "/issues/reconcile?purge=true"),
])
async def test_only_admins_remove_shared_issues(client, method, path):
    headers, _ = await new_user(client)
    issue_id, _ = await new_issue()
    res = await getattr(client, method)(f"{API}{path.format(issue=issue_id)}", headers=headers)
    assert res.status_code == 403, res.text
    assert await row(Issue, issue_id) is not None


async def test_hiding_an_issue_affects_only_the_person_who_hid_it(client):
    alice_headers, alice = await new_user(client)
    mallory_headers, mallory = await new_user(client)
    issue_id, title = await new_issue()
    alices_task = await new_task(alice, issue_id, workflow_state="COLLABORATIVE_WORK")
    own_task = await new_task(mallory, issue_id, workflow_state="COLLABORATIVE_WORK")

    async def listed(headers):
        res = await client.get(f"{API}/issues", headers=headers, params={"query": title})
        assert res.status_code == 200, res.text
        return [item["id"] for item in res.json()["items"]], res.json()["total"]

    assert await listed(mallory_headers) == ([issue_id], 1)
    res = await client.post(f"{API}/issues/{issue_id}/complete", headers=mallory_headers)
    assert res.status_code == 200, res.text

    assert await listed(mallory_headers) == ([], 0)
    assert await listed(alice_headers) == ([issue_id], 1)
    assert (await row(Issue, issue_id)).state == "open"
    assert (await row(Task, alices_task)).workflow_state == "COLLABORATIVE_WORK"
    assert (await row(Task, own_task)).workflow_state == "COMPLETED"

    await client.put(f"{API}/settings", headers=mallory_headers, json={"discovery_filters": {"languages": ["Go"]}})
    assert await listed(mallory_headers) == ([], 0), "saving settings must not bring hidden issues back"


# ---------------------------------------------------------------------------
# Plans
# ---------------------------------------------------------------------------

async def test_ordinary_user_cannot_upgrade_for_free(client):
    headers, _ = await new_user(client)
    res = await client.post(f"{API}/billing/simulate-tier", headers=headers, json={"tier": "enterprise"})
    assert res.status_code == 403
    summary = (await client.get(f"{API}/billing/subscription", headers=headers)).json()
    assert summary["tier"] != "enterprise"


async def test_payment_events_need_a_real_stripe_signature(client):
    body = b'{"id": "evt_x", "type": "poc.unknown", "data": {"object": {}}}'
    bare = hmac.new(settings.STRIPE_WEBHOOK_SECRET.encode(), body, hashlib.sha256).hexdigest()
    for signature in (bare, f"v1={bare}"):
        res = await client.post(f"{API}/billing/webhook", content=body, headers={"stripe-signature": signature})
        assert res.status_code == 400, "a signature without a timestamp could be replayed forever"

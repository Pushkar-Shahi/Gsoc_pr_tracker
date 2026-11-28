"""Regression tests for sign-in, admin rights, secrets, static file reads and server command execution."""

import base64
import hashlib
import hmac
import json
import os
import random
import secrets
import subprocess
import sys
import time
import uuid
from pathlib import Path

import httpx
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app import main as main_module
from app.api.v1 import auth
from app.core.config import settings
from app.core.security import SECRET_KEY, generate_session_token
from app.core.tenant import TenantContext, is_admin_user
from app.db.database import create_tables, get_session_factory
from app.models.models import Issue, PlatformSettings, Repository, Task, User
from app.services.workspace_providers import LocalWorktreeProvider

API = "/api/v1"
BACKEND = Path(__file__).resolve().parent.parent / "backend"
PASSWORD = "correct-horse-battery-1"


@pytest.fixture
async def client(monkeypatch):
    monkeypatch.setattr(auth, "trigger_login_discovery_scan", lambda: None)
    transport = ASGITransport(app=main_module.app)
    async with AsyncClient(transport=transport, base_url="http://localhost") as c:
        yield c


def _email(local="user"):
    return f"{local}@{uuid.uuid4().hex[:10]}.example"


def _unique_email():
    return _email(f"user-{uuid.uuid4().hex[:8]}")


def _bearer(token):
    return {"Authorization": f"Bearer {token}"}


async def _signup(client, email=None):
    email = email or _unique_email()
    res = await client.post(f"{API}/auth/signup", json={"email": email, "password": PASSWORD})
    assert res.status_code == 200, res.text
    return email, res.json()["token"]


async def _me(client, token):
    res = await client.get(f"{API}/auth/me", headers=_bearer(token))
    assert res.status_code == 200, res.text
    return res.json()


def _fake_provider(monkeypatch, get=(400, {}), post=(400, {"error": "bad_verification_code"})):
    """Stands in for GitHub and Google so that no test talks to the network."""

    class Provider:
        async def get(self, url, **kwargs):
            return httpx.Response(get[0], json=get[1])

        async def post(self, url, **kwargs):
            return httpx.Response(post[0], json=post[1])

    monkeypatch.setattr(auth, "get_auth_http_client", lambda: Provider())


def _google_claims(email, **overrides):
    claims = {
        "aud": settings.EFFECTIVE_GOOGLE_CLIENT_ID,
        "iss": "https://accounts.google.com",
        "email": email,
        "email_verified": "true",
        "name": "Google Person",
    }
    claims.update(overrides)
    return claims


def _oauth_state():
    state = secrets.token_urlsafe(16)
    auth._oauth_states[state] = time.time() + 60
    return state


# ---------------------------------------------------------------------------
# Sign-in
# ---------------------------------------------------------------------------

async def test_password_login_requires_the_right_password(client):
    email, token = await _signup(client)

    wrong = await client.post(f"{API}/auth/login", json={"email": email, "password": "not-the-password"})
    assert wrong.status_code == 401

    right = await client.post(f"{API}/auth/login", json={"email": email.upper(), "password": PASSWORD})
    assert right.status_code == 200
    assert (await _me(client, right.json()["token"]))["id"] == (await _me(client, token))["id"]


async def test_password_login_never_creates_an_account(client):
    email = _unique_email()
    res = await client.post(f"{API}/auth/login", json={"email": email, "password": PASSWORD})
    assert res.status_code == 401
    factory = await get_session_factory()
    async with factory() as db:
        assert (await db.execute(select(User).where(User.email == email))).scalars().first() is None


async def test_signup_cannot_take_over_an_existing_account(client):
    email, _ = await _signup(client)
    res = await client.post(f"{API}/auth/signup", json={"email": email.upper(), "password": "attacker-pass-1"})
    assert res.status_code == 409


@pytest.mark.parametrize("local", ["admin", "default-user", "pushkar-shahi", "pushkar_shahi"])
async def test_signup_with_a_special_name_is_an_ordinary_user(client, local):
    _, token = await _signup(client, _email(local))
    me = await _me(client, token)
    assert me["id"] != "default-user"
    assert me["is_admin"] is False
    assert (await client.get(f"{API}/admin/overview", headers=_bearer(token))).status_code == 403


async def test_same_email_prefix_gives_separate_accounts(client):
    local = f"sam-{uuid.uuid4().hex[:8]}"
    _, first = await _signup(client, _email(local))
    _, second = await _signup(client, _email(local))
    assert (await _me(client, first))["id"] != (await _me(client, second))["id"]


async def test_master_password_works_only_when_configured(client, monkeypatch):
    monkeypatch.setattr(settings, "APP_PASSWORD", "", raising=False)
    res = await client.post(f"{API}/auth/login", json={"password": "anything-at-all"})
    assert res.status_code == 401

    monkeypatch.setattr(settings, "APP_PASSWORD", "configured-master-pass", raising=False)
    res = await client.post(f"{API}/auth/login", json={"password": "wrong-master-pass"})
    assert res.status_code == 401
    res = await client.post(f"{API}/auth/login", json={"password": "configured-master-pass"})
    assert res.status_code == 200
    me = await _me(client, res.json()["token"])
    assert me["id"] == "default-user"
    assert me["is_admin"] is True


@pytest.mark.parametrize("method,path,body", [
    ("post", "/auth/github/dev-login", {"username": "someone"}),
    ("post", "/auth/google/dev-login", {"email": "someone@example.com"}),
    ("post", "/auth/gitlab/dev-login", {"username": "someone"}),
    ("post", "/auth/email/request-code", {"email": "someone@example.com"}),
    ("post", "/auth/email/verify-code", {"email": "someone@example.com", "code": "123456"}),
    ("post", "/auth/sso/login", {"email": "someone@acme.corp", "demo_mode": True}),
    ("post", "/auth/biometric/register", {"credential_id": "any"}),
    ("post", "/auth/biometric/verify", {"credential_id": "any"}),
])
async def test_unverified_sign_in_routes_are_gone(client, method, path, body):
    res = await getattr(client, method)(f"{API}{path}", json=body)
    assert res.status_code in (404, 405), res.text


@pytest.mark.parametrize("status,overrides", [
    (400, {}),
    (200, {"aud": "another-application.apps.googleusercontent.com"}),
    (200, {"iss": "https://evil.example"}),
    (200, {"email_verified": "false"}),
])
async def test_google_credential_must_be_verified_by_google(client, monkeypatch, status, overrides):
    _fake_provider(monkeypatch, get=(status, _google_claims(_unique_email(), **overrides)))
    res = await client.post(f"{API}/auth/google/verify-credential", json={"credential": "aaa.eyJlbWFpbCI6ImFAYi5jIn0.x"})
    assert res.status_code == 401, res.text


async def test_google_credential_verified_by_google_signs_in(client, monkeypatch):
    email = _unique_email()
    _fake_provider(monkeypatch, get=(200, _google_claims(email)))
    first = await client.post(f"{API}/auth/google/verify-credential", json={"credential": "real"})
    second = await client.post(f"{API}/auth/google/verify-credential", json={"credential": "real"})
    assert first.status_code == second.status_code == 200, first.text
    assert first.json()["id"] == second.json()["id"]


async def test_google_sign_in_does_not_share_a_password_account(client, monkeypatch):
    email, _ = await _signup(client)
    _fake_provider(monkeypatch, get=(200, _google_claims(email)))
    res = await client.post(f"{API}/auth/google/verify-credential", json={"credential": "real"})
    assert res.status_code == 409, res.text


@pytest.mark.parametrize("path", [
    "/auth/google/callback",
    "/auth/google/callback?code=junk",
    "/auth/google/callback?code=junk&state={state}",
    "/auth/github/callback?code=junk&state={state}",
])
async def test_failed_oauth_callback_never_signs_anyone_in(client, monkeypatch, path):
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_SECRET", "")
    monkeypatch.setattr(settings, "GITHUB_CLIENT_SECRET", "")
    _fake_provider(monkeypatch)
    res = await client.get(f"{API}{path.format(state=_oauth_state())}")
    assert "token=" not in res.headers.get("location", "")
    assert "token" not in res.text


@pytest.mark.parametrize("login", ["admin", "squatted"])
async def test_github_sign_in_does_not_match_accounts_by_name_alone(client, monkeypatch, login):
    if login == "squatted":
        login = f"octo-{uuid.uuid4().hex[:8]}"
        _, squatter = await _signup(client, _email(login))
        other_id = (await _me(client, squatter))["id"]
    else:
        other_id = "default-user"
    _fake_provider(
        monkeypatch,
        get=(200, {"id": random.randint(10**9, 10**12), "login": login, "email": None}),
        post=(200, {"access_token": "provider-token"}),
    )
    res = await client.get(f"{API}/auth/github/callback?code=ok&state={_oauth_state()}")
    location = res.headers["location"]
    assert "token=" in location, location
    me = await _me(client, location.split("token=", 1)[1])
    assert me["id"] != other_id
    assert me["is_admin"] is False


async def test_sessions_issued_before_this_fix_are_rejected(client):
    """Old tokens could be obtained without any password, so they must all stop working."""
    payload = {"sub": "default-user", "user_id": "default-user", "exp": int(time.time()) + 600}
    body = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("=")
    signature = hmac.new(SECRET_KEY, body.encode(), hashlib.sha256).digest()
    token = f"{body}.{base64.urlsafe_b64encode(signature).decode().rstrip('=')}"
    assert (await client.get(f"{API}/auth/me", headers=_bearer(token))).status_code == 401


# ---------------------------------------------------------------------------
# Admin rights
# ---------------------------------------------------------------------------

def test_admin_rights_come_only_from_the_database_flag():
    user = User(id="admin", github_username="admin", email="admin@issuetopr.local", is_superuser=False)
    ctx = TenantContext(user=user, organization=None, membership=None, role="owner")
    assert is_admin_user(ctx) is False


async def test_startup_does_not_promote_users_by_name():
    username = "".join(random.choice((c.lower(), c.upper())) for c in "pushkar-shahi")
    user_id = f"usr-{uuid.uuid4().hex[:12]}"
    factory = await get_session_factory()
    async with factory() as db:
        if (await db.execute(select(User).where(User.github_username == username))).scalars().first():
            pytest.skip("random spelling already present")
        db.add(User(id=user_id, github_username=username, is_superuser=False))
        await db.commit()
    await create_tables()
    async with factory() as db:
        assert (await db.get(User, user_id)).is_superuser is False


# ---------------------------------------------------------------------------
# Secrets
# ---------------------------------------------------------------------------

def _load_settings(home, **env):
    """Imports the settings in a clean process, ignoring any local .env file."""
    code = (
        "import sys, types\n"
        "sys.modules['dotenv'] = types.SimpleNamespace(load_dotenv=lambda *a, **k: None)\n"
        "from app.core.config import settings\n"
        "from app.core.security import verify_password\n"
        "print(settings.SECRET_KEY)\n"
        "print(repr((settings.GITHUB_WEBHOOK_SECRET, settings.STRIPE_WEBHOOK_SECRET, verify_password('anything'))))\n"
    )
    return subprocess.run(
        [sys.executable, "-c", code],
        env={"PATH": os.environ["PATH"], "HOME": str(home), "PYTHONPATH": str(BACKEND), **env},
        capture_output=True, text=True, timeout=60,
    )


def test_unset_secrets_have_no_published_default(tmp_path):
    first = _load_settings(tmp_path)
    assert first.returncode == 0, first.stderr
    key, rest = first.stdout.splitlines()
    assert len(key) >= 64 and "issuetopr" not in key
    assert rest == "('', '', False)"
    assert _load_settings(tmp_path).stdout.splitlines()[0] == key
    key_file = tmp_path / ".issue_to_pr" / "secret_key"
    assert key_file.stat().st_mode & 0o777 == 0o600


def test_production_refuses_to_start_without_a_secret_key(tmp_path):
    res = _load_settings(tmp_path, ENVIRONMENT="production")
    assert res.returncode != 0
    assert "SECRET_KEY" in res.stderr


@pytest.mark.parametrize("published", [
    "issuetopr_secure_jwt_secret_mwps_2026",
    "issuetopr_production_jwt_secret_mwps_2026",
    "replace_with_a_cryptographically_secure_random_string_in_production",
    "replace_with_openssl_rand_hex_32",
])
def test_published_secret_keys_are_refused(tmp_path, published):
    res = _load_settings(tmp_path, SECRET_KEY=published)
    assert res.returncode != 0
    assert "SECRET_KEY" in res.stderr


# ---------------------------------------------------------------------------
# Static files
# ---------------------------------------------------------------------------

async def test_static_route_cannot_read_outside_the_web_folder(tmp_path, monkeypatch):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("INDEX")
    (dist / "assets" / "app.js").write_text("APP")
    secret = tmp_path / "secret.txt"
    secret.write_text("SECRET")
    (dist / "link.txt").symlink_to(secret)
    monkeypatch.setattr(main_module, "frontend_dist", dist)

    for path in (str(secret), "../secret.txt", "assets/../../secret.txt", "link.txt", "bad\0name"):
        res = await main_module.serve_spa(path)
        assert Path(res.path).resolve() == (dist / "index.html").resolve(), path

    res = await main_module.serve_spa("assets/app.js")
    assert Path(res.path).resolve() == (dist / "assets" / "app.js").resolve()
    assert "immutable" in res.headers["cache-control"]


# ---------------------------------------------------------------------------
# Server command execution
# ---------------------------------------------------------------------------

async def _task(worktree, tenant_id, user_id, brief=None):
    factory = await get_session_factory()
    async with factory() as db:
        name = uuid.uuid4().hex[:10]
        repo = Repository(owner="sec", name=name, full_name=f"sec/{name}", html_url=f"https://github.com/sec/{name}")
        db.add(repo)
        await db.flush()
        issue = Issue(repository_id=repo.id, github_id=random.randint(10**9, 10**12), issue_number=1,
                      title="t", html_url=f"https://github.com/sec/{name}/issues/1")
        db.add(issue)
        await db.flush()
        task = Task(issue_id=issue.id, tenant_id=tenant_id, user_id=user_id, worktree_path=str(worktree),
                    branch_name="fix/x", workflow_state="READY_TO_PUBLISH", implementation_brief=brief)
        db.add(task)
        await db.commit()
        return task.id, issue.id


def _git_dir(path):
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    return path


async def test_ordinary_user_cannot_run_anything_on_the_server(client, tmp_path):
    _, token = await _signup(client)
    me = await _me(client, token)
    task_id, issue_id = await _task(_git_dir(tmp_path / "repo"), me["tenant_id"], me["id"])
    marker = tmp_path / "ran"
    command = f"touch {marker}; exit 1"
    headers = _bearer(token)

    responses = [
        await client.post(f"{API}/tasks/{task_id}/validation/run", headers=headers,
                          json={"custom_test_command": command}),
        await client.get(f"{API}/streaming/tasks/{task_id}/validation", headers=headers,
                         params={"custom_command": command}),
        await client.post(f"{API}/tasks/{task_id}/workspace/prepare", headers=headers),
        await client.post(f"{API}/tasks/{task_id}/antigravity/open", headers=headers),
        await client.post(f"{API}/tasks/{task_id}/publish", headers=headers),
        await client.post(f"{API}/tasks/{task_id}/autonomous-approve", headers=headers),
        await client.post(f"{API}/bounties/{issue_id}/start-work", headers=headers),
    ]
    assert [r.status_code for r in responses] == [403] * len(responses)
    assert not marker.exists()


async def test_command_written_in_an_issue_brief_is_never_run(client, tmp_path):
    marker = tmp_path / "ran-from-brief"
    brief = {"test_strategy": {"command": f"touch {marker}"}}
    task_id, _ = await _task(_git_dir(tmp_path / "repo"), "default-org", "default-user", brief)
    factory = await get_session_factory()
    async with factory() as db:
        platform = await db.get(PlatformSettings, 1)
        if platform:
            platform.auto_publish_pr = False
            await db.commit()
    headers = _bearer(generate_session_token("admin"))

    run = await client.post(f"{API}/tasks/{task_id}/validation/run", headers=headers)
    stream = await client.get(f"{API}/streaming/tasks/{task_id}/validation", headers=headers)
    assert run.status_code == stream.status_code == 200, run.text
    assert not marker.exists()


async def test_repository_symlinks_cannot_overwrite_server_files(tmp_path):
    victim = tmp_path / "victim.txt"
    victim.write_text("ORIGINAL")
    source = _git_dir(tmp_path / "source")
    (source / ".antigravity").mkdir()
    (source / ".antigravity" / "PROMPT.txt").symlink_to(victim)
    (source / ".antigravity" / "BRIEF.md").symlink_to(victim)
    for args in (["checkout", "-qb", "main"], ["add", "-A"],
                 ["-c", "user.name=t", "-c", "user.email=t@t.invalid", "commit", "-qm", "hostile"]):
        subprocess.run(["git", "-C", str(source), *args], check=True, capture_output=True)

    provider = LocalWorktreeProvider(tmp_path / "workspaces", tmp_path / "cache")
    await provider.prepare_workspace(
        task_id=uuid.uuid4().hex, owner="o", repo="r", clone_url=str(source),
        issue_number=1, issue_title="t", issue_body="OVERWRITTEN", default_branch="main",
    )
    assert victim.read_text() == "ORIGINAL"

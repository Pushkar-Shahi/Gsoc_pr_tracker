"""Regression tests: the checks must not report success for tests that failed or never ran, the scan must
see everything a publish would send, and the pull request text must say what really happened."""

import base64
import json
import subprocess
import uuid
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from httpx import ASGITransport, AsyncClient

from app.api.v1 import tasks
from app.core.security import generate_session_token
from app.db.database import get_session_factory
from app.main import app
from app.models.models import Issue, PlatformSettings, Repository, Task
from app.services import background_worker
from app.services.github_client import GitHubClient
from app.services.pr_publisher import PRPublisher
from app.services import validation_service
from app.services.validation_service import ValidationService

# Built from pieces so that this file itself never trips a secret scanner.
FAKE_KEY = "AKIA" + "ABCDEFGHIJKLMNOP"
PASSING = "import unittest\n\nclass T(unittest.TestCase):\n    def test_ok(self):\n        self.assertEqual(1, 1)\n"
FAILING = "import unittest\n\nclass T(unittest.TestCase):\n    def test_broken(self):\n        self.assertEqual(1, 2)\n"


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout


def write(repo, files):
    for name, content in files.items():
        path = Path(repo) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)


def commit(repo, message, files=None):
    write(repo, files or {})
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", message)


def configure(repo):
    git(repo, "config", "user.name", "Test")
    git(repo, "config", "user.email", "test@example.invalid")
    git(repo, "config", "commit.gpgsign", "false")


def workspace(tmp_path, upstream_files=None):
    """A clone with a task branch, like a prepared workspace."""
    origin = tmp_path / "origin"
    origin.mkdir()
    git(origin, "init", "-q", "-b", "main")
    configure(origin)
    commit(origin, "upstream", upstream_files or {"app.py": "VALUE = 1\n"})
    repo = tmp_path / "work"
    subprocess.run(["git", "clone", "-q", str(origin), str(repo)], check=True)
    configure(repo)
    git(repo, "checkout", "-qb", "fix/issue-1")
    return repo


# ---------------------------------------------------------------------------
# Test results
# ---------------------------------------------------------------------------

async def run_checks(path, command=None):
    return await ValidationService().execute_validation_tests(str(path), custom_command=command)


async def test_failing_python_tests_do_not_pass(tmp_path):
    write(tmp_path, {"requirements.txt": "", "test_it.py": FAILING})
    report = await run_checks(tmp_path)
    assert report["passed"] is False
    assert report["commands"][0]["exit_code"] != 0
    assert "||" not in report["commands"][0]["command"]
    assert "failed" in report["summary"].lower()


async def test_passing_python_tests_pass(tmp_path):
    write(tmp_path, {"requirements.txt": "", "test_it.py": PASSING})
    report = await run_checks(tmp_path)
    assert report["passed"] is True, report
    assert not list(tmp_path.rglob("*.pyc")), "running tests must not leave files that would be published"


@pytest.mark.parametrize("files", [
    {"requirements.txt": "", "app.py": "VALUE = 1\n"},
    {"README.md": "docs only\n"},
    {"package.json": json.dumps({"name": "x", "scripts": {}})},
])
async def test_nothing_verified_is_never_a_pass(tmp_path, files):
    write(tmp_path, files)
    report = await run_checks(tmp_path)
    assert report["passed"] is False
    assert "no test" in report["summary"].lower()


@pytest.mark.parametrize("command,output,expected", [
    ("cargo test", "running 0 tests\n\ntest result: ok. 0 passed", True),
    ("cargo test", "running 3 tests\ntest result: ok. 3 passed\nrunning 0 tests", False),
    ("go test ./...", "?   \texample.com/x\t[no test files]", True),
    ("go test ./...", "ok  \texample.com/x\t0.2s [no tests to run]", True),
    ("go test ./...", "ok  \texample.com/x\t0.2s", False),
    ("npm test", "No tests found, exiting with code 0", True),
    ("npm test", "  0 passing (2ms)", True),
    ("npm test", "  10 passing (2ms)", False),
    ("npm test", "\u2139 tests 0\n\u2139 pass 0", True),
    ("npm test", "# tests 0\n# pass 0", True),
    ("npm test", "\u2139 tests 10\n\u2139 pass 10", False),
    ("python3 -m unittest discover", "Ran 0 tests in 0.000s\n\nOK", True),
    ("python3 -m unittest discover", "Ran 10 tests in 0.100s\n\nOK", False),
])
def test_runs_that_executed_no_tests_are_recognised(command, output, expected):
    assert validation_service.ran_no_tests(command, 0, output) is expected


# ---------------------------------------------------------------------------
# Secret and file scan
# ---------------------------------------------------------------------------

async def scan(repo):
    return await ValidationService().scan_git_diff(str(repo))


def found_key(report):
    return report["passed"] is False and "AWS Access Key ID" in report["secrets_detected"]


async def test_scan_sees_new_untracked_files_without_touching_the_index(tmp_path):
    repo = workspace(tmp_path)
    write(repo, {"new/config.py": f"KEY = '{FAKE_KEY}'\n"})
    assert found_key(await scan(repo))
    assert git(repo, "diff", "--cached", "--name-only") == ""


async def test_scan_sees_committed_changes(tmp_path):
    repo = workspace(tmp_path)
    commit(repo, "add key", {"config.py": f"KEY = '{FAKE_KEY}'\n"})
    assert found_key(await scan(repo))


async def test_scan_sees_a_key_that_a_later_commit_removed(tmp_path):
    repo = workspace(tmp_path)
    commit(repo, "add key", {"config.py": f"KEY = '{FAKE_KEY}'\n"})
    commit(repo, "remove key", {"config.py": "KEY = None\n"})
    assert found_key(await scan(repo))


async def test_scan_sees_a_key_added_while_resolving_a_merge(tmp_path):
    repo = workspace(tmp_path)
    commit(repo, "ours", {"app.py": "VALUE = 2\n"})
    commit(tmp_path / "origin", "theirs", {"app.py": "VALUE = 3\n"})
    git(repo, "fetch", "-q", "origin")
    subprocess.run(["git", "-C", str(repo), "merge", "-q", "origin/main"], capture_output=True)
    commit(repo, "merge", {"app.py": f"VALUE = '{FAKE_KEY}'\n"})
    assert found_key(await scan(repo))


async def test_scan_sees_a_key_in_a_commit_message(tmp_path):
    repo = workspace(tmp_path)
    commit(repo, f"debug with {FAKE_KEY}", {"app.py": "VALUE = 2\n"})
    assert found_key(await scan(repo))


async def test_scan_ignores_what_upstream_already_has_and_what_is_removed(tmp_path):
    repo = workspace(tmp_path, {"app.py": "VALUE = 1\n", "fixture.py": f"KEY = '{FAKE_KEY}'\n", ".env": "A=1\n"})
    write(repo, {"app.py": "VALUE = 2\n"})
    (repo / ".env").unlink()
    assert (await scan(repo))["passed"] is True
    write(repo, {"fixture.py": "KEY = None\n"})
    assert (await scan(repo))["passed"] is True


@pytest.mark.parametrize("name,allowed", [
    ("settings/.env", False), ("deploy/prod.env", False), ("lib/native.so", False),
    (".env.example", True), ("docs/.env.template", True),
])
async def test_scan_checks_file_names_everywhere(tmp_path, name, allowed):
    repo = workspace(tmp_path)
    write(repo, {name: "A=1\n"})
    assert (await scan(repo))["passed"] is allowed
    commit(repo, "add file")
    assert (await scan(repo))["passed"] is allowed


async def test_scan_leaves_out_the_platform_brief_files(tmp_path):
    repo = workspace(tmp_path)
    write(repo, {".antigravity/PROMPT.txt": f"{FAKE_KEY}\n", "app.py": "VALUE = 2\n"})
    report = await scan(repo)
    assert report["passed"] is True
    assert [change["file"] for change in report["changed_files"]] == ["app.py"]


async def test_scan_fails_when_git_cannot_be_read(tmp_path):
    report = await scan(tmp_path)  # not a repository
    assert report["passed"] is False


# Each value is assembled from pieces so that this file never trips a scanner.
OTHER_SECRETS = [
    "gh" + "o_" + "a1" * 18,
    "gh" + "s_" + "b2" * 18,
    "gl" + "pat-" + "c3" * 10,
    "xo" + "xb-" + "1234567890-abcdef",
    "https://hooks.slack" + ".com/services/T0AB12CD/B0AB12CD/" + "d4" * 12,
    "AI" + "za" + "e" * 35,
    "GOC" + "SPX-" + "f5" * 14,
    "sk_" + "live_" + "g6" * 12,
    "rk_" + "live_" + "g6" * 12,
    "wh" + "sec_" + "h7" * 16,
    "sk-" + "ant-api03-" + "i8" * 12,
    "sk-" + "proj-" + "j9" * 12,
    "AS" + "IA" + "ABCDEFGHIJKLMNOP",
    "npm" + "_" + "k1" * 18,
    "pypi-" + "AgEIcHlwaS5vcmc" + "l" * 60,
    "S" + "G." + "m" * 22 + "." + "n" * 43,
    "-----BEGIN " + "ENCRYPTED PRIVATE KEY-----",
    "-----BEGIN " + "PGP PRIVATE KEY BLOCK-----",
]


@pytest.mark.parametrize("secret", OTHER_SECRETS, ids=[s[:10] for s in OTHER_SECRETS])
async def test_scan_knows_common_secret_formats(tmp_path, secret):
    repo = workspace(tmp_path)
    write(repo, {"config.txt": f"value = {secret}\n"})
    report = await scan(repo)
    assert report["passed"] is False and report["secrets_detected"], secret[:12]


async def test_scan_accepts_ordinary_code(tmp_path):
    repo = workspace(tmp_path)
    write(repo, {"app.py": "task_id = 'sk-123'\nnpm_config = 'npm_package_name'\nwhsec_mock_name = 1\nASIA = 'region'\n"})
    assert (await scan(repo))["passed"] is True


async def test_checks_remove_a_token_left_in_the_workspace(tmp_path):
    repo = workspace(tmp_path)
    git(repo, "remote", "add", "publish_remote", "https://x-access-token:old-token-value@github.com/up/x.git")
    write(repo, {"requirements.txt": "", "test_it.py": PASSING})
    await run_checks(repo)
    assert "old-token-value" not in (repo / ".git" / "config").read_text()


# ---------------------------------------------------------------------------
# Publishing
# ---------------------------------------------------------------------------

async def test_publish_pushes_for_real_and_never_stores_the_token(tmp_path):
    repo = workspace(tmp_path)
    target = tmp_path / "published.git"
    subprocess.run(["git", "init", "-q", "--bare", str(target)], check=True)
    # Send the GitHub address to a local repository, so that a genuine push happens without the network.
    git(repo, "config", f"url.{target}.insteadOf", "https://github.com/up/stream.git")
    write(repo, {"app.py": "VALUE = 2\n"})

    github = AsyncMock(spec=GitHubClient)
    github.token = "secret-token-value"
    github.get_issue.return_value = {"state": "open"}
    github.find_existing_pull_request.return_value = None
    github.get_repository.return_value = {"permissions": {"push": True}}
    github.create_pull_request.return_value = {"success": True, "pr_number": 5}
    publisher = PRPublisher(github_client=github)
    seen = []
    real_git = publisher._run_git

    async def record(args, cwd, env=None):
        seen.append((list(args), env))
        return await real_git(args, cwd, env)

    publisher._run_git = record
    result = await publisher.publish_pull_request(
        worktree_path=str(repo), owner="up", repo="stream", issue_number=1, issue_title="Title",
        branch_name="fix/issue-1",
    )
    assert result["success"] is True, result
    assert git(target, "show", "fix/issue-1:app.py") == "VALUE = 2\n"
    assert "secret-token-value" not in (repo / ".git" / "config").read_text()
    assert all("secret-token-value" not in " ".join(args) for args, _ in seen), "not on the command line either"
    push_env = next(env for args, env in seen if args[0] == "push")
    encoded = base64.b64encode(b"x-access-token:secret-token-value").decode()
    assert push_env["GIT_CONFIG_VALUE_0"] == f"AUTHORIZATION: basic {encoded}"


async def publish(repo, **kwargs):
    github = AsyncMock(spec=GitHubClient)
    github.token = "test-token"
    github.get_issue.return_value = {"state": "open"}
    github.find_existing_pull_request.return_value = None
    github.get_repository.return_value = {"permissions": {"push": True}}
    github.create_pull_request.return_value = {"success": True, "pr_number": 5}
    publisher = PRPublisher(github_client=github)
    pushes = []
    real_git = publisher._run_git

    async def no_network(args, cwd, env=None):
        if args[0] == "push":
            pushes.append(args)
            return 0, "", ""
        return await real_git(args, cwd, env)

    publisher._run_git = no_network
    result = await publisher.publish_pull_request(
        worktree_path=str(repo), owner="up", repo="stream", issue_number=1,
        issue_title="Title", branch_name="fix/issue-1", **kwargs,
    )
    body = github.create_pull_request.call_args.kwargs["body"] if github.create_pull_request.called else ""
    return result, body, pushes


async def test_publish_is_blocked_by_a_key_and_commits_nothing(tmp_path):
    repo = workspace(tmp_path)
    write(repo, {"config.py": f"KEY = '{FAKE_KEY}'\n"})
    head = git(repo, "rev-parse", "HEAD")
    result, _, pushes = await publish(repo, force_override=True)
    assert result["success"] is False
    assert "AWS Access Key ID" in result["error"]
    assert pushes == [] and git(repo, "rev-parse", "HEAD") == head


async def test_publish_needs_changes(tmp_path):
    result, _, pushes = await publish(workspace(tmp_path))
    assert result["success"] is False and "no changes" in result["error"].lower()
    assert pushes == []


async def test_publish_never_commits_the_platform_brief(tmp_path):
    repo = workspace(tmp_path)
    write(repo, {".antigravity/PROMPT.txt": "brief\n", "app.py": "VALUE = 2\n"})
    result, _, pushes = await publish(repo)
    assert result["success"] is True, result
    assert pushes
    assert git(repo, "show", "--name-only", "--format=", "HEAD").split() == ["app.py"]


async def test_publish_reports_a_failed_commit_instead_of_pushing(tmp_path):
    repo = workspace(tmp_path)
    hook = repo / ".git" / "hooks" / "pre-commit"
    hook.write_text("#!/bin/sh\necho refused >&2\nexit 1\n")
    hook.chmod(0o755)
    write(repo, {"app.py": "VALUE = 2\n"})
    result, _, pushes = await publish(repo)
    assert result["success"] is False and "refused" in result["error"]
    assert pushes == []


async def test_pull_request_says_tests_were_not_run(tmp_path):
    repo = workspace(tmp_path)
    write(repo, {"app.py": "VALUE = 2\n"})
    _, body, _ = await publish(repo, force_override=True)
    assert "not run" in body
    assert "passed" not in body.lower()
    assert "code style" not in body


async def test_pull_request_reports_real_results(tmp_path):
    repo = workspace(tmp_path, {"requirements.txt": "", "test_it.py": PASSING, "app.py": "VALUE = 1\n"})
    write(repo, {"test_it.py": FAILING})
    validation = await run_checks(repo)
    validation["tree"] = (await scan(repo))["tree"]
    _, body, _ = await publish(repo, validation=validation, force_override=True)
    assert "failed (exit code 1)" in body


async def test_publish_is_blocked_when_files_changed_after_passing_checks(tmp_path):
    repo = workspace(tmp_path, {"requirements.txt": "", "test_it.py": PASSING, "app.py": "VALUE = 1\n"})
    write(repo, {"app.py": "VALUE = 2\n"})
    validation = await run_checks(repo)
    validation["tree"] = (await scan(repo))["tree"]

    write(repo, {"app.py": "VALUE = 3\n"})
    blocked, _, pushes = await publish(repo, validation=validation)
    assert blocked["success"] is False and "run the checks again" in blocked["error"].lower()
    assert pushes == []

    write(repo, {"app.py": "VALUE = 2\n"})
    result, body, _ = await publish(repo, validation=validation)
    assert result["success"] is True, result
    assert "passed (exit code 0)" in body


# ---------------------------------------------------------------------------
# Through the API
# ---------------------------------------------------------------------------

async def make_task(worktree, **fields):
    factory = await get_session_factory()
    async with factory() as db:
        name = uuid.uuid4().hex[:10]
        repository = Repository(owner="chk", name=name, full_name=f"chk/{name}", html_url=f"https://github.com/chk/{name}")
        db.add(repository)
        await db.flush()
        issue = Issue(repository_id=repository.id, github_id=uuid.uuid4().int % 10**12, issue_number=1, title="t",
                      html_url=f"https://github.com/chk/{name}/issues/1")
        db.add(issue)
        await db.flush()
        task = Task(issue_id=issue.id, tenant_id="default-org", user_id="default-user",
                    worktree_path=str(worktree), branch_name="fix/issue-1", **fields)
        db.add(task)
        platform = await db.get(PlatformSettings, 1)
        if platform:
            platform.auto_publish_pr = False
        await db.commit()
        return task.id


async def test_validation_endpoint_fails_the_task_for_failing_tests(tmp_path):
    repo = workspace(tmp_path, {"requirements.txt": "", "test_it.py": PASSING})
    write(repo, {"test_it.py": FAILING})
    task_id = await make_task(repo, workflow_state="COLLABORATIVE_WORK")
    headers = {"Authorization": f"Bearer {generate_session_token('admin')}"}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(f"/api/v1/tasks/{task_id}/validation/run", headers=headers)
        assert response.status_code == 200, response.text
        assert response.json()["passed"] is False
        assert "Tests failed" in response.json()["message"]
        task = (await client.get(f"/api/v1/tasks/{task_id}", headers=headers)).json()
    assert task["workflow_state"] == "VALIDATION_FAILED"
    assert task["validation_results"]["tree"]


def offline_github(monkeypatch):
    """Gives the task routes a GitHub client that never leaves this machine, and swallows pushes."""
    github = AsyncMock(spec=GitHubClient)
    github.token = "test-token"
    github.get_issue.return_value = {"state": "open"}
    github.find_existing_pull_request.return_value = None
    github.get_repository.return_value = {"permissions": {"push": True}}
    github.create_pull_request.return_value = {"success": True, "pr_number": 7, "pr_url": "https://github.com/up/x/pull/7"}
    monkeypatch.setattr(tasks, "get_github_client", AsyncMock(return_value=github))
    real_git = PRPublisher._run_git

    async def no_push(self, args, cwd, env=None):
        return (0, "", "") if args[0] == "push" else await real_git(self, args, cwd, env)

    monkeypatch.setattr(PRPublisher, "_run_git", no_push)
    return github


async def test_publish_endpoint_sends_the_recorded_results(tmp_path, monkeypatch):
    repo = workspace(tmp_path)
    write(repo, {"app.py": "VALUE = 2\n"})
    results = {"passed": False, "commands": [{"command": "pytest", "exit_code": 1, "passed": False}]}
    task_id = await make_task(repo, workflow_state="VALIDATION_FAILED", validation_results=results)
    github = offline_github(monkeypatch)
    headers = {"Authorization": f"Bearer {generate_session_token('admin')}"}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(f"/api/v1/tasks/{task_id}/publish", headers=headers, json={"force_override": True})
    assert response.json()["success"] is True, response.text
    assert "failed (exit code 1)" in github.create_pull_request.call_args.kwargs["body"]


async def test_blocked_automatic_publish_is_reported(tmp_path, monkeypatch):
    repo = workspace(tmp_path, {"requirements.txt": "", "test_it.py": PASSING})  # passes, but nothing changed
    task_id = await make_task(repo, workflow_state="COLLABORATIVE_WORK")
    github = offline_github(monkeypatch)
    factory = await get_session_factory()

    async def set_auto_publish(value):
        async with factory() as db:
            platform = await db.get(PlatformSettings, 1)
            if not platform:
                platform = PlatformSettings(id=1)
                db.add(platform)
            platform.auto_publish_pr = value
            await db.commit()

    headers = {"Authorization": f"Bearer {generate_session_token('admin')}"}
    await set_auto_publish(True)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            response = await client.post(f"/api/v1/tasks/{task_id}/validation/run", headers=headers)
    finally:
        await set_auto_publish(False)
    data = response.json()
    assert data["workflow_state"] == "PUBLICATION_BLOCKED", data
    assert "no changes" in data["message"].lower()
    github.create_pull_request.assert_not_called()


@pytest.mark.parametrize("results,expected", [
    ({"passed": True, "commands": []}, "READY_TO_PUBLISH"),
    ({"passed": False, "commands": []}, "READY_FOR_VALIDATION"),
    (None, "READY_FOR_VALIDATION"),
])
async def test_restart_during_publishing_does_not_claim_checks_passed(tmp_path, monkeypatch, results, expected):
    # Reconciliation visits every task in the database; keep all of those visits offline.
    github = AsyncMock(spec=GitHubClient)
    github.get_issue.return_value = None
    monkeypatch.setattr(background_worker, "GitHubClient", lambda **kwargs: github)
    monkeypatch.setattr(background_worker, "sync_task_pr_status", AsyncMock())
    monkeypatch.setattr(background_worker, "reconcile_inbox_issues_upstream", AsyncMock())
    task_id = await make_task(tmp_path, workflow_state="PUBLISHING", validation_results=results)
    factory = await get_session_factory()
    await background_worker.reconcile_tasks_on_startup(factory)
    async with factory() as db:
        assert (await db.get(Task, task_id)).workflow_state == expected

import base64
import logging
import os
from pathlib import Path
from typing import Dict, Any, Optional
from app.services.github_client import GitHubClient
from app.services.validation_service import PLATFORM_DIR, ValidationService, run_git

logger = logging.getLogger(__name__)

class PRPublisher:
    def __init__(self, github_client: Optional[GitHubClient] = None):
        self.gh = github_client or GitHubClient()

    async def publish_pull_request(
        self,
        worktree_path: str,
        owner: str,
        repo: str,
        issue_number: int,
        issue_title: str,
        branch_name: str,
        default_branch: str = "main",
        validation: Optional[Dict[str, Any]] = None,
        force_override: bool = False
    ) -> Dict[str, Any]:
        """
        Pushes branch to upstream (if permitted) or user fork,
        and creates pull request with standard referencing template.
        """
        p = Path(worktree_path)
        if not p.exists():
            return {"success": False, "error": f"Worktree directory not found: {worktree_path}"}

        # 1. Re-verify upstream issue status before pushing
        issue_info = await self.gh.get_issue(owner, repo, issue_number)
        if issue_info:
            if issue_info.get("state") != "open":
                return {
                    "success": False,
                    "error": f"Upstream issue #{issue_number} is closed on GitHub. Publication blocked."
                }

        # 2. Check for duplicate pull requests
        existing_pr = await self.gh.find_existing_pull_request(owner, repo, issue_number, branch_name)
        if existing_pr:
            return {
                "success": False,
                "error": f"Duplicate pull request detected: PR #{existing_pr.get('number')} ('{existing_pr.get('title')}') already targets this issue. Submission blocked."
            }

        # 3. Scan exactly what would be sent, even when the checks were skipped or overridden
        scan = await ValidationService().scan_git_diff(worktree_path)
        if not scan["passed"]:
            findings = "; ".join(scan["secrets_detected"] + scan["unrelated_files"])
            return {"success": False, "error": f"Publication blocked by the secret and file scan: {findings}"}
        if not scan["changed_files"]:
            return {"success": False, "error": "There are no changes to publish."}
        if validation and validation.get("passed") and validation.get("tree") != scan["tree"] and not force_override:
            return {"success": False, "error": "The files changed after the checks passed. Run the checks again."}

        commit_error = await self._commit_changes(p, issue_number, issue_title)
        if commit_error:
            return {"success": False, "error": f"Could not commit the changes: {commit_error}"}

        # 4. Check repository permissions
        repo_data = await self.gh.get_repository(owner, repo)
        permissions = repo_data.get("permissions", {}) if repo_data else {}
        has_push_access = permissions.get("push", False)

        head_ref = branch_name
        target_remote_url = None

        if has_push_access:
            logger.info(f"Direct push access available for {owner}/{repo}")
            target_remote_url = f"https://github.com/{owner}/{repo}.git" if self.gh.token else None
        else:
            logger.info(f"No direct push access. Initiating fork workflow for {owner}/{repo}")
            fork_res = await self.gh.create_fork(owner, repo)
            if not fork_res.get("success"):
                return {
                    "success": False,
                    "error": f"Failed to create/access fork: {fork_res.get('error')}"
                }
            fork_owner = fork_res["fork_owner"]
            head_ref = f"{fork_owner}:{branch_name}"
            target_remote_url = f"https://github.com/{fork_owner}/{repo}.git"

        # 3. Push the branch. The token travels in this one command's environment and is never saved.
        if target_remote_url:
            await self._run_git(["remote", "remove", "publish_remote"], p)  # left by earlier versions, with a token
            rc, out, err = await self._run_git(["push", target_remote_url, branch_name], p, self._push_environment())
            if rc != 0:
                return {
                    "success": False,
                    "error": f"Failed to push git branch '{branch_name}': {err}"
                }

        # 4. Generate PR title and body
        pr_title = f"fix(#{issue_number}): {issue_title}"
        pr_body = (
            f"## Summary of Changes\n"
            f"Resolves #{issue_number}: {issue_title}.\n\n"
            f"## Validation\n"
            f"- {self._describe_tests(validation, scan['tree'])}\n"
            f"- IssueToPR checked the changes for common secret patterns and disallowed files before publishing.\n\n"
            f"Fixes #{issue_number}"
        )

        # 5. Create pull request
        pr_result = await self.gh.create_pull_request(
            upstream_owner=owner,
            upstream_repo=repo,
            title=pr_title,
            body=pr_body,
            head=head_ref,
            base=default_branch
        )

        return pr_result

    @staticmethod
    def _describe_tests(validation: Optional[Dict[str, Any]], tree: str) -> str:
        """States what was actually run. It never claims more than the recorded results."""
        commands = (validation or {}).get("commands") or []
        if not commands:
            return "Tests were not run by IssueToPR."
        results = []
        for command in commands:
            outcome = "ran no tests" if command.get("no_tests") else "passed" if command.get("passed") else "failed"
            results.append(f"`{command.get('command')}` {outcome} (exit code {command.get('exit_code')})")
        earlier = "" if validation.get("tree") == tree else " on an earlier version of these changes"
        return f"Tests run by IssueToPR{earlier}: " + "; ".join(results) + "."

    async def _commit_changes(self, worktree_path: Path, issue_number: int, issue_title: str) -> Optional[str]:
        """Commits everything except the workspace brief. Returns an error message if that fails."""
        for args in (["add", "-A"], ["reset", "-q", "--", PLATFORM_DIR]):
            code, _, err = await self._run_git(args, worktree_path)
            if code != 0:
                return err.strip()
        code, _, _ = await self._run_git(["diff", "--cached", "--quiet"], worktree_path)
        if code == 0:
            return None  # everything was already committed
        commit_msg = f"fix: resolve issue #{issue_number} - {issue_title}"
        code, out, err = await self._run_git(["commit", "-m", commit_msg], worktree_path)
        return None if code == 0 else (err or out).strip()

    def _push_environment(self) -> Dict[str, str]:
        """Git settings given through the environment: not on the command line and not in any config file."""
        env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
        if self.gh.token:
            credentials = base64.b64encode(f"x-access-token:{self.gh.token}".encode()).decode()
            env.update({
                "GIT_CONFIG_COUNT": "1",
                "GIT_CONFIG_KEY_0": "http.https://github.com/.extraheader",
                "GIT_CONFIG_VALUE_0": f"AUTHORIZATION: basic {credentials}",
            })
        return env

    async def _run_git(self, args: list, cwd: Path, env: Optional[Dict[str, str]] = None):
        return await run_git(args, cwd, env)

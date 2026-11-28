import asyncio
import json
import logging
import os
import re
import shutil
import tempfile
from pathlib import Path
from typing import Dict, Any, List, Optional, Tuple

from app.services.sandbox_executor import SandboxedExecutionEngine

logger = logging.getLogger(__name__)

# The workspace brief and prompt live here. They are for the contributor and are never published.
PLATFORM_DIR = ".antigravity"
TEMPLATE_SUFFIXES = (".example", ".sample", ".template")
PYTHON_MARKERS = ("pyproject.toml", "setup.py", "requirements.txt", "pytest.ini", "tox.ini")
DIFF_FLAGS = ["--no-color", "--no-ext-diff", "--no-textconv", "--text", "--no-renames"]


async def run_git(args: List[str], cwd: Path, env: Optional[Dict[str, str]] = None) -> Tuple[int, str, str]:
    proc = await asyncio.create_subprocess_exec(
        "git", *args,
        cwd=str(cwd),
        env=env,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE
    )
    stdout, stderr = await proc.communicate()
    return proc.returncode, stdout.decode("utf-8", errors="replace"), stderr.decode("utf-8", errors="replace")


async def _git(cwd: Path, *args: str, env: Optional[Dict[str, str]] = None) -> str:
    code, out, err = await run_git(list(args), cwd, env)
    if code != 0:
        raise RuntimeError(f"git {args[0]} failed: {err.strip()}")
    return out


def _name_status(output: str) -> List[Tuple[str, str]]:
    """Reads `--name-status -z` output into (status, path) pairs."""
    tokens = [token.strip("\n") for token in output.split("\0")]
    tokens = [token for token in tokens if token]
    return list(zip(tokens[::2], tokens[1::2]))


def _added_lines(patch: str) -> List[str]:
    return [
        line for line in patch.split("\n")
        if line.startswith("+") and not line.startswith(("+++ b/", "+++ /dev/null"))
    ]


async def pending_changes(worktree: Path) -> Dict[str, Any]:
    """
    Everything a publish would send: commits that origin does not have, plus uncommitted and new files.
    Works on a temporary index, so the contributor's own staging area is left alone.
    """
    has_commit = (await run_git(["rev-parse", "--verify", "-q", "HEAD"], worktree))[0] == 0
    with tempfile.TemporaryDirectory() as scratch:
        env = {**os.environ, "GIT_INDEX_FILE": str(Path(scratch) / "index")}
        if has_commit:
            await _git(worktree, "read-tree", "HEAD", env=env)
        await _git(worktree, "add", "-A", env=env)
        await _git(worktree, "reset", "-q", "--", PLATFORM_DIR, env=env)
        uncommitted = await _git(worktree, "diff", "--cached", *DIFF_FLAGS, env=env)
        names = _name_status(await _git(worktree, "diff", "--cached", "--name-status", "--no-renames", "-z", env=env))
        # Identifies the exact file contents, so a publish can tell whether they changed after the checks.
        tree = (await _git(worktree, "write-tree", env=env)).strip()

    commits = messages = ""
    if has_commit:
        # Every commit is read, not only the end result: a key removed later is still in the pushed history.
        unpublished = ["HEAD", "--not", "--remotes=origin"]
        commits = await _git(worktree, "log", "-p", "--cc", "--format=", *DIFF_FLAGS, *unpublished)
        messages = await _git(worktree, "log", "--format=%B", *unpublished)
        names += _name_status(await _git(
            worktree, "log", "--cc", "--name-status", "--no-renames", "--format=", "-z", *unpublished
        ))

    files: Dict[str, List[str]] = {}
    for status, path in names:
        files.setdefault(path, []).append(status)
    return {
        "added": "\n".join(_added_lines(uncommitted) + _added_lines(commits) + [messages]),
        "files": files,
        "tree": tree,
        "preview": (uncommitted + commits)[:5000],
    }


def detect_test_command(project: Path) -> Optional[str]:
    """The one command that runs this project's tests, or None when there is nothing to run."""
    if (
        any((project / marker).exists() for marker in PYTHON_MARKERS)
        or any(project.glob("test_*.py"))
        or any(project.glob("tests/**/test_*.py"))
    ):
        if shutil.which("pytest"):
            return "pytest -q --tb=short"
        return "python3 -m unittest discover -s . -p '*test*.py'"
    if (project / "package.json").exists():
        try:
            scripts = json.loads((project / "package.json").read_text(encoding="utf-8")).get("scripts") or {}
        except (OSError, ValueError, AttributeError):
            return "npm test"  # let npm report the broken file
        return "npm test" if scripts.get("test") else None
    if (project / "Cargo.toml").exists():
        return "cargo test"
    if (project / "go.mod").exists():
        return "go test ./..."
    return None


def ran_no_tests(command: str, exit_code: int, output: str) -> bool:
    """True when a test command finished without executing a single test."""
    if "unittest" in command:
        return bool(re.search(r"^Ran 0 tests|NO TESTS RAN", output, re.M))
    if "pytest" in command:
        return exit_code == 5
    if command.startswith("cargo test"):
        return not re.search(r"^running [1-9]\d* tests?", output, re.M)
    if command.startswith("go test"):
        return not re.search(r"^ok\s(?!.*\[no tests to run\])", output, re.M)
    if command.startswith("npm "):
        # The last alternative is Node's own runner, which exits successfully when it finds nothing.
        pattern = r"no tests? (files? )?found|^\s*0 passing|^(?:#|\u2139) tests 0\s*$"
        return bool(re.search(pattern, output, re.I | re.M))
    return False


class ValidationService:
    # Secret scanning patterns
    SECRET_PATTERNS = [
        (r'-----BEGIN[A-Z ]*PRIVATE KEY( BLOCK)?-----', "Private cryptographic key"),
        (r'(?i)ghp_[a-zA-Z0-9]{36,}', "GitHub Personal Access Token"),
        (r'(?i)github_pat_[a-zA-Z0-9]{22}_[a-zA-Z0-9]{59}', "GitHub Fine-Grained Token"),
        (r'(?i)AKIA[0-9A-Z]{16}', "AWS Access Key ID"),
        (r'(?i)aws_secret_access_key\s*=\s*[a-zA-Z0-9/+=]{40}', "AWS Secret Access Key"),
        (r'(?i)eyJ[a-zA-Z0-9_-]{10,}\.eyJ[a-zA-Z0-9_-]{10,}\.[a-zA-Z0-9_-]{10,}', "JSON Web Token (JWT)"),
        (r'(?i)sk-[a-zA-Z0-9]{32,}', "OpenAI or Model Provider Secret Key"),
        (r'sk-(?:proj|svcacct)-[A-Za-z0-9_-]{20,}', "OpenAI Project Key"),
        (r'sk-ant-[A-Za-z0-9_-]{20,}', "Anthropic API Key"),
        (r'gh[ousr]_[A-Za-z0-9]{36,}', "GitHub App or OAuth Token"),
        (r'glpat-[A-Za-z0-9_-]{20,}', "GitLab Access Token"),
        (r'xox[abprs]-[A-Za-z0-9-]{10,}', "Slack Token"),
        (r'https://hooks\.slack\.com/services/T[A-Z0-9]+/B[A-Z0-9]+/[A-Za-z0-9]{20,}', "Slack Webhook URL"),
        (r'AIza[0-9A-Za-z_-]{35}', "Google API Key"),
        (r'GOCSPX-[A-Za-z0-9_-]{28,}', "Google OAuth Client Secret"),
        (r'(?:sk|rk)_live_[0-9A-Za-z]{24,}', "Stripe Live Key"),
        (r'whsec_[A-Za-z0-9]{32,}', "Stripe Webhook Secret"),
        (r'ASIA[0-9A-Z]{16}', "AWS Temporary Access Key"),
        (r'npm_[A-Za-z0-9]{36}', "npm Access Token"),
        (r'pypi-AgEIcHlwaS5vcmc[A-Za-z0-9_-]{50,}', "PyPI Upload Token"),
        (r'SG\.[A-Za-z0-9_-]{22}\.[A-Za-z0-9_-]{43}', "SendGrid API Key"),
    ]

    UNWANTED_EXTENSIONS = [".pyc", ".pyo", ".pyd", ".so", ".dylib", ".dll", ".class", ".exe", ".env"]

    async def scan_git_diff(self, worktree_path: str) -> Dict[str, Any]:
        """Scans everything a publish would send for secrets and files that should not be shared."""
        p = Path(worktree_path)
        try:
            # Without this, git would silently work on whatever repository surrounds the folder.
            if not (p / ".git").exists():
                raise RuntimeError(f"Not a git workspace: {worktree_path}")
            changes = await pending_changes(p)
        except (OSError, RuntimeError) as error:
            # A scan that could not run must never count as a clean one.
            return {
                "passed": False,
                "error": str(error),
                "changed_files_count": 0,
                "changed_files": [],
                "secrets_detected": [],
                "unrelated_files": [f"The scan could not run: {error}"],
                "tree": None,
                "diff_preview": ""
            }

        secrets_detected = [
            description for pattern, description in self.SECRET_PATTERNS if re.search(pattern, changes["added"])
        ]

        unrelated_files = []
        for path, statuses in changes["files"].items():
            if all(set(status) == {"D"} for status in statuses):
                continue  # removing a file shares nothing
            name = Path(path).name.lower()
            if Path(path).parts[0] == PLATFORM_DIR:
                unrelated_files.append(f"Workspace brief committed by mistake: {path}")
            elif not name.endswith(TEMPLATE_SUFFIXES) and (
                Path(path).suffix.lower() in self.UNWANTED_EXTENSIONS or name.startswith(".env")
            ):
                unrelated_files.append(f"Disallowed artifact or environment file: {path}")

        changed_files = [{"status": statuses[0], "file": path} for path, statuses in changes["files"].items()]
        return {
            "passed": not secrets_detected and not unrelated_files,
            "changed_files_count": len(changed_files),
            "changed_files": changed_files,
            "secrets_detected": secrets_detected,
            "unrelated_files": unrelated_files,
            "tree": changes["tree"],
            "diff_preview": changes["preview"] or "No changes detected."
        }

    async def execute_validation_tests(
        self,
        worktree_path: str,
        custom_command: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Executes the project's tests in the worktree and records the exact command, output and exit
        code. Skipped or unrun tests are never reported as passed.
        """
        p = Path(worktree_path)
        if not p.exists():
            return {
                "passed": False,
                "status": "FAILED",
                "summary": "Workspace directory not found.",
                "commands": []
            }

        command = (custom_command or "").strip() or detect_test_command(p)
        if not command:
            return {
                "passed": False,
                "status": "NO_TESTS",
                "summary": "No test command was found, so nothing was verified.",
                "commands": []
            }

        # An earlier publish may have saved a token in this workspace; remove it before repository code runs.
        if (p / ".git").exists():
            await run_git(["remote", "remove", "publish_remote"], p)
        result = await SandboxedExecutionEngine.execute_command(cmd_str=command, cwd=p, timeout_sec=120.0)
        no_tests = ran_no_tests(command, result["exit_code"], f"{result['stdout']}\n{result['stderr']}")
        passed = result["passed"] and not no_tests
        if no_tests:
            status, summary = "NO_TESTS", f"No tests ran, so nothing was verified: {command}"
        elif passed:
            status, summary = "PASSED", f"Tests passed: {command}"
        else:
            status, summary = "FAILED", f"Tests failed with exit code {result['exit_code']}: {command}"

        return {
            "passed": passed,
            "status": status,
            "summary": summary,
            "commands": [{
                "command": command,
                "exit_code": result["exit_code"],
                "passed": passed,
                "no_tests": no_tests,
                # The end of the output is where test runners explain failures.
                "stdout": result["stdout"][-8000:],
                "stderr": result["stderr"][-8000:],
                "sandbox_mode": result.get("sandbox_mode", "isolated")
            }]
        }

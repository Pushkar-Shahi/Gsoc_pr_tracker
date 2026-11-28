import httpx
import logging
import re
import json
from typing import Optional, Dict, Any, List
from datetime import datetime, timezone
from app.core.config import settings

logger = logging.getLogger(__name__)

class LinkedPrCheckError(RuntimeError):
    """GitHub could not be asked whether a pull request exists. This is not the same as "there is none"."""


class GitHubClient:
    def __init__(self, token: Optional[str] = None):
        self.token = token or settings.GITHUB_TOKEN
        self.base_url = settings.GITHUB_API_BASE
        self.search_remaining: Optional[int] = None
        self.rate_limit_remaining = 60
        self.rate_limit_limit = 60
        self.rate_limit_reset = None

    def _get_headers(self) -> Dict[str, str]:
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": settings.GITHUB_API_VERSION,
            "User-Agent": "Issue-to-PR-Platform/1.0"
        }
        if self.token and self.token.strip():
            headers["Authorization"] = f"Bearer {self.token.strip()}"
        return headers

    def _update_rate_limits(self, response: httpx.Response):
        if "x-ratelimit-remaining" in response.headers:
            try:
                remaining = int(response.headers["x-ratelimit-remaining"])
                # GitHub counts search, GraphQL and everything else separately.
                resource = response.headers.get("x-ratelimit-resource", "core")
                if resource == "search":
                    self.search_remaining = remaining
                if resource != "core":
                    return
                self.rate_limit_remaining = remaining
                self.rate_limit_limit = int(response.headers.get("x-ratelimit-limit", 60))
                reset_ts = int(response.headers.get("x-ratelimit-reset", 0))
                if reset_ts:
                    self.rate_limit_reset = datetime.fromtimestamp(reset_ts, timezone.utc).replace(tzinfo=None)
            except Exception as e:
                logger.debug(f"Failed to parse rate limit headers: {e}")

    async def get_authenticated_user(self) -> Optional[Dict[str, Any]]:
        """Fetch authenticated user profile if token provided."""
        if not self.token:
            return None
        async with httpx.AsyncClient(timeout=10.0) as client:
            try:
                resp = await client.get(f"{self.base_url}/user", headers=self._get_headers())
                self._update_rate_limits(resp)
                if resp.status_code == 200:
                    return resp.json()
                logger.warning(f"Failed to fetch authenticated user: {resp.status_code} {resp.text}")
                return None
            except Exception as e:
                logger.error(f"Error fetching user: {e}")
                return None

    async def search_issues(
        self,
        query: str,
        page: int = 1,
        per_page: int = 30,
        sort: str = "updated",
        order: str = "desc"
    ) -> Dict[str, Any]:
        """Search public open unassigned issues across GitHub."""
        async with httpx.AsyncClient(timeout=15.0) as client:
            params = {
                "q": query,
                "page": page,
                "per_page": per_page,
                "sort": sort,
                "order": order
            }
            try:
                resp = await client.get(
                    f"{self.base_url}/search/issues",
                    headers=self._get_headers(),
                    params=params
                )
                self._update_rate_limits(resp)
                
                if resp.status_code == 200:
                    return resp.json()
                elif resp.status_code in (403, 429):
                    logger.warning(f"GitHub search rate limit exceeded: {resp.text}")
                    return {"total_count": 0, "items": [], "rate_limited": True}
                else:
                    logger.error(f"Search API returned error {resp.status_code}: {resp.text}")
                    return {"total_count": 0, "items": [], "error": resp.text}
            except Exception as e:
                logger.error(f"Exception during search_issues: {e}")
                return {"total_count": 0, "items": [], "error": str(e)}

    async def get_repository(self, owner: str, repo: str) -> Optional[Dict[str, Any]]:
        """Fetch repository details, stars, license, permissions."""
        async with httpx.AsyncClient(timeout=10.0) as client:
            try:
                resp = await client.get(
                    f"{self.base_url}/repos/{owner}/{repo}",
                    headers=self._get_headers()
                )
                self._update_rate_limits(resp)
                if resp.status_code == 200:
                    return resp.json()
                return None
            except Exception as e:
                logger.error(f"Error fetching repo {owner}/{repo}: {e}")
                return None

    async def get_repo_issues(
        self,
        owner: str,
        repo: str,
        state: str = "open",
        assignee: Optional[str] = None,
        per_page: int = 30
    ) -> List[Dict[str, Any]]:
        """Fetch open non-PR issues directly from a target repository."""
        async with httpx.AsyncClient(timeout=10.0) as client:
            try:
                params = {"state": state, "per_page": per_page}
                if assignee is not None:
                    params["assignee"] = assignee
                resp = await client.get(
                    f"{self.base_url}/repos/{owner}/{repo}/issues",
                    params=params,
                    headers=self._get_headers()
                )
                self._update_rate_limits(resp)
                if resp.status_code == 200:
                    data = resp.json()
                    # Filter out pull requests
                    return [item for item in data if isinstance(item, dict) and "pull_request" not in item]
                return []
            except Exception as e:
                logger.error(f"Error fetching repo issues for {owner}/{repo}: {e}")
                return []

    async def get_issue(self, owner: str, repo: str, issue_number: int) -> Optional[Dict[str, Any]]:
        """Fetch single issue with up-to-date assignees and state."""
        async with httpx.AsyncClient(timeout=10.0) as client:
            try:
                resp = await client.get(
                    f"{self.base_url}/repos/{owner}/{repo}/issues/{issue_number}",
                    headers=self._get_headers()
                )
                self._update_rate_limits(resp)
                if resp.status_code == 200:
                    return resp.json()
                return None
            except Exception as e:
                logger.error(f"Error fetching issue #{issue_number}: {e}")
                return None

    @staticmethod
    def _extract_json_array_after(text: str, field_name: str) -> List[Dict[str, Any]]:
        """Extract JSON array from embedded GitHub payload `"<field_name>":{"nodes":[...]}` safely."""
        results: List[Dict[str, Any]] = []
        pattern = re.compile(rf'"{re.escape(field_name)}"\s*:\s*\{{\s*"nodes"\s*:\s*')
        decoder = json.JSONDecoder()
        for match in pattern.finditer(text):
            idx = match.end()
            while idx < len(text) and text[idx].isspace():
                idx += 1
            if idx < len(text) and text[idx] == "[":
                try:
                    parsed, _ = decoder.raw_decode(text, idx)
                    if isinstance(parsed, list):
                        results.extend(n for n in parsed if isinstance(n, dict))
                except Exception as ex:
                    logger.debug(f"Error decoding {field_name}: {ex}")
        return results

    @staticmethod
    def _pr_ref_matches_issue(item: Dict[str, Any], issue_number: int) -> bool:
        """Verify search-API PR result explicitly references `#<issue_number>` to avoid bare-number false positives."""
        haystack = f"{item.get('title') or ''}\n{item.get('body') or ''}"
        return bool(re.search(rf"(?:^|[^\w])#{issue_number}\b", haystack))

    async def get_issues_linked_prs_batch(
        self,
        issues: List[tuple],
    ) -> Dict[tuple, List[Dict[str, Any]]]:
        """
        Batch-checks open linked / cross-referenced PRs for multiple `(owner, repo, issue_number)`
        tuples via GitHub GraphQL when an API token is available.
        """
        results: Dict[tuple, List[Dict[str, Any]]] = {}
        if not self.token or not self.token.strip() or not issues:
            return results

        headers = {**self._get_headers(), "Content-Type": "application/json"}
        chunk_size = 20
        async with httpx.AsyncClient(timeout=15.0) as client:
            for start in range(0, len(issues), chunk_size):
                chunk = issues[start:start + chunk_size]
                aliases = []
                for idx, (owner, repo, num) in enumerate(chunk):
                    safe_owner = json.dumps(owner)
                    safe_repo = json.dumps(repo)
                    aliases.append(
                        f'q{idx}: repository(owner: {safe_owner}, name: {safe_repo}) {{ '
                        f'issue(number: {int(num)}) {{ '
                        f'closedByPullRequestsReferences(first: 10, includeClosedPrs: false) {{ '
                        f'nodes {{ number title url state createdAt author {{ login }} }} }} '
                        f'timelineItems(last: 25, itemTypes: [CROSS_REFERENCED_EVENT, CONNECTED_EVENT]) {{ '
                        f'nodes {{ ... on CrossReferencedEvent {{ source {{ ... on PullRequest {{ '
                        f'number title url state createdAt author {{ login }} }} }} }} '
                        f'... on ConnectedEvent {{ subject {{ ... on PullRequest {{ '
                        f'number title url state createdAt author {{ login }} }} }} }} }} }} '
                        f'}} }}'
                    )
                query = "query { " + " ".join(aliases) + " }"
                try:
                    resp = await client.post(
                        f"{self.base_url}/graphql",
                        headers=headers,
                        json={"query": query},
                    )
                    self._update_rate_limits(resp)
                    if resp.status_code != 200:
                        logger.warning(f"GraphQL batch PR check returned {resp.status_code}")
                        continue
                    payload = resp.json().get("data") or {}
                    for idx, key in enumerate(chunk):
                        owner, repo, _ = key
                        repo_data = payload.get(f"q{idx}")
                        if not isinstance(repo_data, dict):
                            continue
                        issue_data = repo_data.get("issue")
                        if not isinstance(issue_data, dict):
                            continue
                        linked_prs: Dict[int, Dict[str, Any]] = {}
                        closing_nodes = (issue_data.get("closedByPullRequestsReferences") or {}).get("nodes") or []
                        timeline_nodes = (issue_data.get("timelineItems") or {}).get("nodes") or []

                        candidates = list(closing_nodes)
                        for tn in timeline_nodes:
                            if not isinstance(tn, dict):
                                continue
                            src = tn.get("source") or tn.get("subject")
                            if isinstance(src, dict) and src.get("number"):
                                candidates.append(src)

                        for pr in candidates:
                            if not isinstance(pr, dict):
                                continue
                            if (pr.get("state") or "").upper() != "OPEN":
                                continue
                            num = pr.get("number")
                            if num:
                                author_obj = pr.get("author")
                                linked_prs[num] = {
                                    "number": num,
                                    "title": pr.get("title", f"PR #{num}"),
                                    "html_url": pr.get("url", f"https://github.com/{owner}/{repo}/pull/{num}"),
                                    "author": author_obj.get("login", "contributor") if isinstance(author_obj, dict) else "contributor",
                                    "author_avatar": None,
                                    "state": "open",
                                    "created_at": pr.get("createdAt"),
                                    "updated_at": None,
                                }
                        results[key] = list(linked_prs.values())
                except Exception as exc:
                    logger.debug(f"GraphQL batch linked PR error: {exc}")
        return results

    async def get_issue_linked_prs(self, owner: str, repo: str, issue_number: int) -> List[Dict[str, Any]]:
        """
        Probes for active/open pull requests that link to or attempt to close this issue.
        Checks GitHub's REST Timeline API, embedded webpage PR metadata, and targeted PR search.
        """
        linked_prs: Dict[int, Dict[str, Any]] = {}
        # Only the timeline and the search can show that there is no pull request. The web page can only find one.
        checked = False

        async with httpx.AsyncClient(timeout=10.0, follow_redirects=True) as client:
            # 1. Inspect REST Timeline API events (per_page=100 avoids missing recent PRs on active issues)
            try:
                timeline_url = f"{self.base_url}/repos/{owner}/{repo}/issues/{issue_number}/timeline"
                resp = await client.get(
                    timeline_url,
                    params={"per_page": 100},
                    headers={**self._get_headers(), "Accept": "application/vnd.github+json"}
                )
                self._update_rate_limits(resp)
                if resp.status_code == 200:
                    events = resp.json()
                    if isinstance(events, list):
                        checked = True
                        for ev in events:
                            event_type = ev.get("event")
                            if event_type in ("cross-referenced", "connected"):
                                source = ev.get("source") or {}
                                issue_ref = source.get("issue") or ev.get("subject")
                                if issue_ref and isinstance(issue_ref, dict) and "pull_request" in issue_ref:
                                    pr_num = issue_ref.get("number")
                                    pr_state = (issue_ref.get("state") or "open").lower()
                                    if pr_num and pr_state == "open":
                                        author_info = issue_ref.get("user") or {}
                                        linked_prs[pr_num] = {
                                            "number": pr_num,
                                            "title": issue_ref.get("title", ""),
                                            "html_url": issue_ref.get("html_url", f"https://github.com/{owner}/{repo}/pull/{pr_num}"),
                                            "author": author_info.get("login", "unknown"),
                                            "author_avatar": author_info.get("avatar_url"),
                                            "state": "open",
                                            "created_at": issue_ref.get("created_at"),
                                            "updated_at": issue_ref.get("updated_at")
                                        }
                if linked_prs:
                    return list(linked_prs.values())
            except Exception as e:
                logger.debug(f"Timeline check error for {owner}/{repo}#{issue_number}: {e}")

            # 2. Fast token-independent inspection of embedded webpage JSON (closedByPullRequestsReferences & linkedPullRequests)
            try:
                issue_url = f"https://github.com/{owner}/{repo}/issues/{issue_number}"
                web_resp = await client.get(
                    issue_url,
                    headers={"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"}
                )
                if web_resp.status_code == 200:
                    text = web_resp.text
                    for field_name in ("closedByPullRequestsReferences", "linkedPullRequests"):
                        for n in self._extract_json_array_after(text, field_name):
                            if n.get("state", "").upper() == "OPEN":
                                num = n.get("number")
                                if num and num not in linked_prs:
                                    author_obj = n.get("author") or n.get("owner")
                                    linked_prs[num] = {
                                        "number": num,
                                        "title": n.get("title", f"PR #{num}"),
                                        "html_url": n.get("url", f"https://github.com/{owner}/{repo}/pull/{num}"),
                                        "author": author_obj.get("login", "contributor") if isinstance(author_obj, dict) else "contributor",
                                        "author_avatar": None,
                                        "state": "open",
                                        "created_at": n.get("createdAt"),
                                        "updated_at": None
                                    }
                    if linked_prs:
                        return list(linked_prs.values())
            except Exception as e:
                logger.debug(f"Web inspection error for {owner}/{repo}#{issue_number}: {e}")

            # 3. Targeted search fallback for unlinked PRs mentioning `#issue_number`
            if self.search_remaining is None or self.search_remaining > 0:
                try:
                    search_query = f"repo:{owner}/{repo} is:pr is:open #{issue_number}"
                    search_resp = await client.get(
                        f"{self.base_url}/search/issues",
                        headers=self._get_headers(),
                        params={"q": search_query, "per_page": 10}
                    )
                    self._update_rate_limits(search_resp)
                    if search_resp.status_code == 200:
                        search_data = search_resp.json()
                        items = search_data.get("items", [])
                        if isinstance(items, list):
                            checked = True
                            for item in items:
                                pr_num = item.get("number")
                                if (
                                    pr_num
                                    and pr_num != issue_number
                                    and item.get("state", "").lower() == "open"
                                    and self._pr_ref_matches_issue(item, issue_number)
                                ):
                                    author_info = item.get("user") or {}
                                    linked_prs[pr_num] = {
                                        "number": pr_num,
                                        "title": item.get("title", ""),
                                        "html_url": item.get("html_url", f"https://github.com/{owner}/{repo}/pull/{pr_num}"),
                                        "author": author_info.get("login", "unknown"),
                                        "author_avatar": author_info.get("avatar_url"),
                                        "state": "open",
                                        "created_at": item.get("created_at"),
                                        "updated_at": item.get("updated_at")
                                    }
                except Exception as e:
                    logger.debug(f"PR search fallback error for {owner}/{repo}#{issue_number}: {e}")

        if not linked_prs and not checked:
            raise LinkedPrCheckError(f"Could not check pull requests for {owner}/{repo}#{issue_number}")
        return list(linked_prs.values())

    async def get_file_content(self, owner: str, repo: str, path: str) -> Optional[str]:
        """Fetch text content of a repository file (e.g. CONTRIBUTING.md, README.md)."""
        async with httpx.AsyncClient(timeout=10.0) as client:
            try:
                resp = await client.get(
                    f"{self.base_url}/repos/{owner}/{repo}/contents/{path}",
                    headers={**self._get_headers(), "Accept": "application/vnd.github.raw+json"}
                )
                self._update_rate_limits(resp)
                if resp.status_code == 200:
                    return resp.text
                return None
            except Exception as e:
                logger.debug(f"Could not read {path} from {owner}/{repo}: {e}")
                return None

    async def post_issue_comment(self, owner: str, repo: str, issue_number: int, comment_body: str) -> Dict[str, Any]:
        """Post an assignment request comment to an issue after explicit user approval."""
        if not self.token:
            return {"success": False, "error": "GitHub Personal Access Token is required to post comments."}
        
        async with httpx.AsyncClient(timeout=10.0) as client:
            try:
                resp = await client.post(
                    f"{self.base_url}/repos/{owner}/{repo}/issues/{issue_number}/comments",
                    headers=self._get_headers(),
                    json={"body": comment_body}
                )
                self._update_rate_limits(resp)
                if resp.status_code == 201:
                    data = resp.json()
                    return {"success": True, "comment_id": str(data.get("id")), "html_url": data.get("html_url")}
                return {"success": False, "status_code": resp.status_code, "error": resp.text}
            except Exception as e:
                return {"success": False, "error": str(e)}

    async def create_fork(self, owner: str, repo: str) -> Dict[str, Any]:
        """Create a user fork of the repository if no direct write access exists."""
        if not self.token:
            return {"success": False, "error": "GitHub Token required to fork repository."}
        
        async with httpx.AsyncClient(timeout=15.0) as client:
            try:
                resp = await client.post(
                    f"{self.base_url}/repos/{owner}/{repo}/forks",
                    headers=self._get_headers()
                )
                self._update_rate_limits(resp)
                if resp.status_code in (200, 202):
                    fork_data = resp.json()
                    return {
                        "success": True,
                        "fork_owner": fork_data["owner"]["login"],
                        "fork_url": fork_data["clone_url"],
                        "html_url": fork_data["html_url"]
                    }
                return {"success": False, "error": resp.text}
            except Exception as e:
                return {"success": False, "error": str(e)}

    async def create_pull_request(
        self,
        upstream_owner: str,
        upstream_repo: str,
        title: str,
        body: str,
        head: str,
        base: str
    ) -> Dict[str, Any]:
        """Create a pull request against upstream repository."""
        if not self.token:
            return {"success": False, "error": "GitHub Token required to create a pull request."}
        
        async with httpx.AsyncClient(timeout=15.0) as client:
            try:
                payload = {
                    "title": title,
                    "body": body,
                    "head": head,
                    "base": base
                }
                resp = await client.post(
                    f"{self.base_url}/repos/{upstream_owner}/{upstream_repo}/pulls",
                    headers=self._get_headers(),
                    json=payload
                )
                self._update_rate_limits(resp)
                if resp.status_code == 201:
                    pr_data = resp.json()
                    return {
                        "success": True,
                        "pr_number": pr_data.get("number"),
                        "pr_url": pr_data.get("html_url"),
                        "state": pr_data.get("state")
                    }
                return {"success": False, "status_code": resp.status_code, "error": resp.text}
            except Exception as e:
                return {"success": False, "error": str(e)}

    async def get_pull_request(self, owner: str, repo: str, pr_number: int) -> Optional[Dict[str, Any]]:
        """Fetch real-time pull request state, merge status, and head commit SHA."""
        async with httpx.AsyncClient(timeout=10.0) as client:
            try:
                resp = await client.get(
                    f"{self.base_url}/repos/{owner}/{repo}/pulls/{pr_number}",
                    headers=self._get_headers()
                )
                self._update_rate_limits(resp)
                if resp.status_code == 200:
                    return resp.json()
                return None
            except Exception as e:
                logger.error(f"Error fetching PR #{pr_number} from {owner}/{repo}: {e}")
                return None

    async def get_pull_request_reviews(self, owner: str, repo: str, pr_number: int) -> List[Dict[str, Any]]:
        """Fetch maintainer review states and feedback comments for a PR."""
        async with httpx.AsyncClient(timeout=10.0) as client:
            try:
                resp = await client.get(
                    f"{self.base_url}/repos/{owner}/{repo}/pulls/{pr_number}/reviews",
                    headers=self._get_headers()
                )
                self._update_rate_limits(resp)
                if resp.status_code == 200:
                    return resp.json()
                return []
            except Exception as e:
                logger.error(f"Error fetching reviews for PR #{pr_number}: {e}")
                return []

    async def get_commit_check_runs(self, owner: str, repo: str, ref: str) -> Dict[str, Any]:
        """Fetch CI check runs for a commit ref to assess build / test status."""
        async with httpx.AsyncClient(timeout=10.0) as client:
            try:
                resp = await client.get(
                    f"{self.base_url}/repos/{owner}/{repo}/commits/{ref}/check-runs",
                    headers=self._get_headers()
                )
                self._update_rate_limits(resp)
                if resp.status_code == 200:
                    data = resp.json()
                    check_runs = data.get("check_runs", [])
                    if not check_runs:
                        return {"status": "none", "total": 0, "runs": []}

                    # Determine aggregate status
                    conclusions = [r.get("conclusion") for r in check_runs]
                    statuses = [r.get("status") for r in check_runs]

                    if any(c in ("failure", "timed_out", "action_required") for c in conclusions):
                        overall = "failure"
                    elif any(s in ("queued", "in_progress") for s in statuses):
                        overall = "pending"
                    elif all(c in ("success", "neutral", "skipped") for c in conclusions):
                        overall = "success"
                    else:
                        overall = "pending"

                    return {
                        "status": overall,
                        "total": len(check_runs),
                        "runs": [
                            {
                                "name": r.get("name"),
                                "status": r.get("status"),
                                "conclusion": r.get("conclusion"),
                                "html_url": r.get("html_url")
                            }
                            for r in check_runs
                        ]
                    }
                return {"status": "unknown", "total": 0, "runs": []}
            except Exception as e:
                logger.error(f"Error fetching check runs for ref {ref}: {e}")
                return {"status": "error", "total": 0, "error": str(e), "runs": []}

    async def find_existing_pull_request(
        self,
        owner: str,
        repo: str,
        issue_number: int,
        branch_name: Optional[str] = None
    ) -> Optional[Dict[str, Any]]:
        """
        Detects pre-existing or newly opened pull requests that would make submission duplicative.
        Checks for references to the issue or matching branch name.
        """
        async with httpx.AsyncClient(timeout=10.0) as client:
            try:
                resp = await client.get(
                    f"{self.base_url}/repos/{owner}/{repo}/pulls",
                    headers=self._get_headers(),
                    params={"state": "open", "per_page": 50}
                )
                self._update_rate_limits(resp)
                if resp.status_code == 200:
                    pulls = resp.json()
                    issue_ref_patterns = [
                        f"#{issue_number}",
                        f"fixes #{issue_number}",
                        f"closes #{issue_number}",
                        f"resolves #{issue_number}"
                    ]
                    for pr in pulls:
                        pr_title = (pr.get("title") or "").lower()
                        pr_body = (pr.get("body") or "").lower()
                        pr_head_ref = pr.get("head", {}).get("ref", "")

                        # Check branch match
                        if branch_name and pr_head_ref == branch_name:
                            return pr

                        # Check issue number reference in title or body
                        for pat in issue_ref_patterns:
                            if pat in pr_title or pat in pr_body:
                                return pr

                return None
            except Exception as e:
                logger.error(f"Error checking duplicate PRs in {owner}/{repo}: {e}")
                return None

    async def list_user_private_repos(self, per_page: int = 30) -> List[Dict[str, Any]]:
        """Lists private repositories accessible to the authenticated GitHub token."""
        if not self.token:
            return []
        async with httpx.AsyncClient(timeout=12.0) as client:
            try:
                resp = await client.get(
                    f"{self.base_url}/user/repos",
                    headers=self._get_headers(),
                    params={
                        "visibility": "private",
                        "affiliation": "owner,collaborator,organization_member",
                        "sort": "updated",
                        "per_page": per_page,
                    },
                )
                self._update_rate_limits(resp)
                if resp.status_code == 200:
                    data = resp.json()
                    return [r for r in data if isinstance(r, dict) and r.get("private")]
                logger.warning(f"Failed listing user private repos: {resp.status_code}")
                return []
            except Exception as e:
                logger.error(f"Error listing user private repos: {e}")
                return []

    async def list_org_private_repos(self, org_name: str, per_page: int = 30) -> List[Dict[str, Any]]:
        """Lists private repositories within a GitHub Organization."""
        if not self.token or not org_name:
            return []
        async with httpx.AsyncClient(timeout=12.0) as client:
            try:
                resp = await client.get(
                    f"{self.base_url}/orgs/{org_name}/repos",
                    headers=self._get_headers(),
                    params={"type": "private", "sort": "updated", "per_page": per_page},
                )
                self._update_rate_limits(resp)
                if resp.status_code == 200:
                    data = resp.json()
                    return [r for r in data if isinstance(r, dict)]
                logger.warning(f"Failed listing org private repos for {org_name}: {resp.status_code}")
                return []
            except Exception as e:
                logger.error(f"Error listing org private repos for {org_name}: {e}")
                return []

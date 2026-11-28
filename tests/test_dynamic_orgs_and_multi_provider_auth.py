import pytest
from httpx import AsyncClient, ASGITransport
from app.main import app
from app.core.security import generate_session_token


@pytest.mark.asyncio
async def test_dynamic_organizations_list():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # Use valid token
        token = generate_session_token(subject="admin-test", claims={"role": "owner", "tier": "pro"})
        headers = {"Authorization": f"Bearer {token}"}

        resp = await client.get("/api/v1/issues/organizations", headers=headers)
        assert resp.status_code == 200
        data = resp.json()
        assert "total_orgs" in data
        assert "organizations" in data
        assert data["total_orgs"] >= 4

        # Check target organizations exist
        org_ids = [org["id"] for org in data["organizations"]]
        assert "zulip" in org_ids
        assert "learningequality" in org_ids
        assert "rocketchat" in org_ids
        assert "circuitverse" in org_ids
        assert "wikimedia" in org_ids


@pytest.mark.asyncio
async def test_non_admin_does_not_see_default_organizations():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # Non-admin user token
        token = generate_session_token(subject="user-standard-456", claims={"role": "member", "tier": "starter"})
        headers = {"Authorization": f"Bearer {token}"}

        resp = await client.get("/api/v1/issues/organizations", headers=headers)
        assert resp.status_code == 200
        data = resp.json()
        assert "total_orgs" in data
        assert "organizations" in data

        # Verify legacy other showcase organizations are excluded
        org_ids = [org["id"] for org in data["organizations"]]
        for legacy_id in ["numfocus", "psf", "deepchem", "kornia"]:
            assert legacy_id not in org_ids

        # Verify the 5 target orgs are visible in the panel
        for target_id in ["zulip", "learningequality", "rocketchat", "circuitverse", "wikimedia"]:
            assert target_id in org_ids

        # Attempt to filter by legacy other org yields 0 results
        issues_resp = await client.get("/api/v1/issues?gsoc_org=kornia", headers=headers)
        assert issues_resp.status_code == 200
        issues_data = issues_resp.json()
        assert issues_data["total"] == 0
        assert len(issues_data["items"]) == 0


@pytest.mark.asyncio
async def test_add_organization_by_url():
    from unittest.mock import patch, MagicMock, AsyncMock
    with patch("app.api.v1.issues.GitHubClient") as mock_gh_cls:
        mock_gh = MagicMock()
        mock_gh.get_repository = AsyncMock(return_value={
            "owner": {"login": "pallets"},
            "name": "click",
            "full_name": "pallets/click",
            "language": "Python",
            "stargazers_count": 15000,
            "open_issues_count": 100,
            "license": {"spdx_id": "BSD-3-Clause"},
            "html_url": "https://github.com/pallets/click",
            "default_branch": "main",
            "archived": False
        })
        mock_gh.get_repo_issues = AsyncMock(return_value=[])
        mock_gh.search_issues = AsyncMock(return_value={"items": []})
        mock_gh.get_issue_linked_prs = AsyncMock(return_value=[])
        mock_gh_cls.return_value = mock_gh

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            token = generate_session_token(subject="admin-test", claims={"role": "owner", "tier": "pro"})
            headers = {"Authorization": f"Bearer {token}"}

            # Add organization by issue tab URL
            resp = await client.post(
                "/api/v1/issues/add-org-by-url",
                headers=headers,
                json={"url": "https://github.com/pallets/click/issues", "custom_name": "Click CLI"}
            )
            assert resp.status_code == 200
            data = resp.json()
            assert data["success"] is True
            assert data["owner"] == "pallets"
            assert data["repo"] == "click"
            assert "issues_imported" in data

import asyncio
import json
import logging
import secrets
import time
import uuid
from typing import Optional, Dict, Any, Tuple
import httpx
from fastapi import APIRouter, HTTPException, Header, Depends, status, Request
from pydantic import BaseModel
from starlette.responses import RedirectResponse
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import settings
from app.core.security import (
    check_password, decode_session_token, generate_session_token, hash_password, verify_password
)
from app.db.database import get_db
from app.models.models import User, Organization, Membership
from app.services.billing_service import BillingService
from app.services.background_worker import trigger_login_discovery_scan

router = APIRouter(prefix="/auth", tags=["auth"])

# OAuth In-Memory State Storage
_oauth_states: Dict[str, float] = {}
_oauth_meta: Dict[str, Dict[str, Any]] = {}

# Reusable HTTP/2 AsyncClient with Connection Pooling for sub-100ms OAuth handshakes
_shared_http_client: Optional[httpx.AsyncClient] = None

def get_auth_http_client() -> httpx.AsyncClient:
    global _shared_http_client
    if _shared_http_client is None or _shared_http_client.is_closed:
        _shared_http_client = httpx.AsyncClient(
            http2=False,
            timeout=httpx.Timeout(10.0, connect=5.0),
            limits=httpx.Limits(max_keepalive_connections=30, max_connections=60, keepalive_expiry=120.0)
        )
    return _shared_http_client

def _extract_base_url(request: Request) -> str:
    """Extract public or forwarded base URL from incoming request."""
    proto = request.headers.get("x-forwarded-proto") or request.url.scheme
    host = request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.netloc
    if host:
        return f"{proto}://{host}".rstrip("/")
    return f"{request.url.scheme}://{request.url.netloc}".rstrip("/")

class LoginRequest(BaseModel):
    password: str
    email: Optional[str] = None

class SignupRequest(BaseModel):
    email: str
    password: str
    name: Optional[str] = None

class LoginResponse(BaseModel):
    token: str
    token_type: str = "bearer"
    authenticated: bool = True

class AuthStatusResponse(BaseModel):
    authenticated: bool
    user: str = "admin"
    username: Optional[str] = None
    id: Optional[str] = None
    tenant_id: Optional[str] = None
    role: Optional[str] = None
    tier: Optional[str] = None

logger = logging.getLogger(__name__)

async def _provision_user_and_token(
    db: AsyncSession,
    gh_id: Optional[int],
    gh_username: str,
    email: Optional[str] = None,
    name: Optional[str] = None,
    avatar_url: Optional[str] = None,
    *,
    user: Optional[User] = None,
    password_hash: Optional[str] = None
) -> Tuple[str, User, str, str, str]:
    """
    Upserts the user behind an identity the caller has already verified, finds or creates their
    workspace and issues a session token. Callers that already hold the account pass `user`.
    Accounts are matched by provider id or verified email, never by a name alone.
    """
    email = (email or "").lower().strip() or None

    if user is None and password_hash is None:
        if gh_id:
            user = (await db.execute(select(User).where(User.github_id == gh_id))).scalar_one_or_none()
        if user is None and email:
            by_email = select(User).where(func.lower(User.email) == email).order_by(User.created_at)
            user = (await db.execute(by_email)).scalars().first()
        if user is None and gh_id:
            # An organization invite leaves a placeholder under the GitHub username; only that may be claimed.
            login = gh_username.lower()
            invited = select(User).where(
                func.lower(User.github_username) == login,
                func.lower(User.email).in_([f"{login}@platform.dev", f"{login}@users.noreply.github.com"]),
                User.github_id.is_(None),
                User.password_hash.is_(None),
            )
            user = (await db.execute(invited)).scalars().first()
            if user:
                user.github_id = gh_id
        if user is not None and user.password_hash:
            # The email on a password account was never verified, so it must not be shared with another sign-in.
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This email already has a password account. Sign in with your password."
            )

    if user:
        if email and not user.email:
            user.email = email
        if avatar_url and not user.avatar_url:
            user.avatar_url = avatar_url
        if name and not user.name:
            user.name = name
    else:
        username = gh_username
        taken = select(User.id).where(func.lower(User.github_username) == username.lower())
        if (await db.execute(taken)).first():
            username = f"{username}-{uuid.uuid4().hex[:6]}"
        user = User(
            id=f"usr-{uuid.uuid4().hex[:12]}",
            github_id=gh_id,
            github_username=username,
            email=email or f"{username.lower()}@platform.dev",
            name=name or username,
            password_hash=password_hash,
            avatar_url=avatar_url or f"https://github.com/{gh_username}.png"
        )
        db.add(user)
        await db.flush()

    is_owner = user.id == "default-user"

    # Look up or create the personal organization workspace
    mem_stmt = (
        select(Membership)
        .options(selectinload(Membership.organization))
        .where(Membership.user_id == user.id)
        .order_by(Membership.created_at)
    )
    memberships = (await db.execute(mem_stmt)).scalars().all()
    membership = next(
        (m for m in memberships if is_owner and m.org_id == "default-org"),
        memberships[0] if memberships else None
    )

    if not membership:
        o_id = "default-org" if is_owner else f"org-{uuid.uuid4().hex[:12]}"
        org = (await db.execute(select(Organization).where(Organization.id == o_id))).scalar_one_or_none()
        if not org:
            org = Organization(
                id=o_id,
                name="Personal Workspace" if is_owner else f"{user.github_username}'s Workspace",
                slug="default-org" if is_owner else f"org-{user.github_username.lower()}-{uuid.uuid4().hex[:6]}",
                is_personal=True,
                billing_tier="pro" if is_owner else getattr(settings, "DEFAULT_ORG_TIER", "pro")
            )
            db.add(org)
            await db.flush()

        membership = Membership(
            id=f"mem-{uuid.uuid4().hex[:8]}",
            user_id=user.id,
            org_id=org.id,
            role="owner"
        )
        db.add(membership)
        await db.flush()
        if (
            not is_owner
            and not getattr(settings, "FREE_BETA_MODE", False)
            and settings.FREE_TRIAL_DAYS > 0
        ):
            await BillingService.provision_reverse_free_trial(org.id, user.id, db)
        tenant_id = org.id
        tier = org.billing_tier
    else:
        tenant_id = membership.org_id
        synced_org, sub = await BillingService.sync_trial_expiration(tenant_id, db)
        if (
            not is_owner
            and not getattr(settings, "FREE_BETA_MODE", False)
            and settings.FREE_TRIAL_DAYS > 0
            and synced_org is not None
            and synced_org.is_personal
            and synced_org.billing_tier == "pro"
            and sub is None
        ):
            await BillingService.provision_reverse_free_trial(tenant_id, user.id, db)
        active_org = synced_org or membership.organization
        if is_owner and active_org is not None and active_org.is_personal and active_org.billing_tier == "starter":
            active_org.billing_tier = "pro"
            if sub is not None and sub.status == "canceled":
                sub.status = "active"
                sub.plan_tier = "pro"
        tier = active_org.billing_tier if (active_org and active_org.billing_tier) else "pro"

    await db.commit()

    claims = {
        "user_id": user.id,
        "username": user.github_username,
        "tenant_id": tenant_id,
        "role": membership.role,
        "tier": tier
    }
    session_token = generate_session_token(subject=user.id, claims=claims)
    trigger_login_discovery_scan()
    return session_token, user, tenant_id, membership.role, tier

@router.post("/signup", response_model=LoginResponse)
async def signup(req: SignupRequest, db: AsyncSession = Depends(get_db)):
    """Registers a new user with email and password and returns a tenant-aware session token."""
    email = req.email.strip().lower()
    if not email or "@" not in email:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="A valid email is required.")
    if len(req.password) < 6:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Password must be at least 6 characters.")
    if (await db.execute(select(User.id).where(func.lower(User.email) == email))).first():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists. Sign in instead."
        )

    username = email.split("@")[0].replace("+", "_").replace(".", "_")
    name = req.name or username.replace("_", " ").title()
    avatar_url = f"https://api.dicebear.com/7.x/initials/svg?seed={username}&backgroundColor=ea4335,4285f4,34a853,fbbc05"

    token, user, tenant_id, role, tier = await _provision_user_and_token(
        db=db,
        gh_id=None,
        gh_username=username,
        email=email,
        name=name,
        avatar_url=avatar_url,
        password_hash=await asyncio.to_thread(hash_password, req.password)
    )
    return LoginResponse(token=token)

@router.post("/login", response_model=LoginResponse)
async def login(req: LoginRequest, db: AsyncSession = Depends(get_db)):
    """Signs in with the configured master password (owner account) or with an email and its password."""
    denied = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Incorrect password. Access denied."
    )
    if verify_password(req.password):
        user = await db.get(User, "default-user")
        if not user:
            user = User(id="default-user", github_username="admin", name="Admin User", is_superuser=True)
            db.add(user)
            await db.flush()
    else:
        email = (req.email or "").strip().lower()
        if not email:
            raise denied
        stmt = select(User).where(func.lower(User.email) == email, User.password_hash.is_not(None))
        user = (await db.execute(stmt)).scalars().first()
        if not user or not await asyncio.to_thread(check_password, req.password, user.password_hash):
            raise denied

    token, *_ = await _provision_user_and_token(db=db, gh_id=None, gh_username=user.github_username, user=user)
    return LoginResponse(token=token)

@router.get("/github/login")
async def github_login(request: Request, format: Optional[str] = None):
    """Initiates GitHub OAuth 2.0 authorization code flow."""
    now = time.time()
    for s in [k for k, exp in _oauth_states.items() if exp < now]:
        _oauth_states.pop(s, None)
        _oauth_meta.pop(s, None)

    state = secrets.token_urlsafe(32)
    _oauth_states[state] = now + 600

    base_url = _extract_base_url(request)
    if "trycloudflare.com" in base_url or ("localhost" not in base_url and "127.0.0.1" not in base_url):
        redirect_uri = f"{base_url}/api/v1/auth/github/callback"
        frontend_callback = f"{base_url}/"
    else:
        redirect_uri = settings.GITHUB_REDIRECT_URI
        frontend_callback = settings.FRONTEND_AUTH_CALLBACK_URL

    _oauth_meta[state] = {
        "redirect_uri": redirect_uri,
        "frontend_callback": frontend_callback
    }

    if not settings.GITHUB_CLIENT_ID:
        err_msg = "GitHub OAuth App is not configured. Please set GITHUB_CLIENT_ID and GITHUB_CLIENT_SECRET in your .env file."
        if format == "json":
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=err_msg)
        return RedirectResponse(
            url=f"{frontend_callback}?error={err_msg.replace(' ', '%20')}",
            status_code=302
        )

    client_id = settings.GITHUB_CLIENT_ID
    auth_url = (
        f"https://github.com/login/oauth/authorize?"
        f"client_id={client_id}&redirect_uri={redirect_uri}&scope=read:user,user:email,repo&state={state}"
    )

    if format == "json":
        return {"authorization_url": auth_url, "state": state}
    return RedirectResponse(url=auth_url, status_code=302)

@router.get("/github/callback")
async def github_callback(
    request: Request,
    code: Optional[str] = None,
    state: Optional[str] = None,
    db: AsyncSession = Depends(get_db)
):
    """Exchanges GitHub OAuth code for access token, upserts user and workspace, and issues session token."""
    if not code:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Missing authorization code")
    if not state or state not in _oauth_states or _oauth_states[state] < time.time():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid or expired OAuth state parameter")

    _oauth_states.pop(state, None)
    meta = _oauth_meta.pop(state, {})
    redirect_uri = meta.get("redirect_uri") or settings.GITHUB_REDIRECT_URI
    frontend_callback = meta.get("frontend_callback") or settings.FRONTEND_AUTH_CALLBACK_URL

    token_url = "https://github.com/login/oauth/access_token"
    client = get_auth_http_client()
    token_resp = await client.post(
        token_url,
        json={
            "client_id": settings.GITHUB_CLIENT_ID,
            "client_secret": settings.GITHUB_CLIENT_SECRET,
            "code": code,
            "redirect_uri": redirect_uri
        },
        headers={"Accept": "application/json"}
    )
    token_data = token_resp.json()
    access_token = token_data.get("access_token")
    if not access_token:
        error_msg = token_data.get("error_description") or token_data.get("error") or "Failed to retrieve access token from GitHub"
        from urllib.parse import quote_plus
        return RedirectResponse(url=f"{frontend_callback}?error={quote_plus(error_msg)}", status_code=302)

    user_resp = await client.get(
        "https://api.github.com/user",
        headers={"Authorization": f"Bearer {access_token}", "Accept": "application/json"}
    )
    gh_user = user_resp.json()

    gh_id = gh_user.get("id")
    if not gh_id:
        return RedirectResponse(url=f"{frontend_callback}?error=GitHub+did+not+return+a+user+profile", status_code=302)
    gh_username = gh_user.get("login") or f"user_{gh_id}"
    email = gh_user.get("email")
    name = gh_user.get("name") or gh_username
    avatar_url = gh_user.get("avatar_url")

    try:
        session_token, user, tenant_id, role, tier = await _provision_user_and_token(
            db=db,
            gh_id=gh_id,
            gh_username=gh_username,
            email=email,
            name=name,
            avatar_url=avatar_url
        )
        redirect_target = f"{frontend_callback}?token={session_token}"
        return RedirectResponse(url=redirect_target, status_code=302)
    except Exception as e:
        logger.error(f"GitHub callback error in user provisioning: {e}", exc_info=True)
        import urllib.parse
        err_msg = urllib.parse.quote_plus(f"GitHub sign-in error: {e}")
        return RedirectResponse(url=f"{frontend_callback}?error={err_msg}", status_code=302)

# ==============================================================================
# Google OAuth
# ==============================================================================

def _resolve_google_credentials() -> Tuple[str, str]:
    """
    Intelligently resolves Google Client ID and Client Secret, auto-repairing
    in case they were swapped or the secret (GOCSPX-*) was entered into the ID field.
    """
    return settings.EFFECTIVE_GOOGLE_CLIENT_ID, settings.EFFECTIVE_GOOGLE_CLIENT_SECRET

@router.get("/google/login")
async def google_login(request: Request, format: Optional[str] = None):
    """Initiates Google OAuth 2.0 authorization code flow."""
    now = time.time()
    for s in [k for k, exp in _oauth_states.items() if exp < now]:
        _oauth_states.pop(s, None)
        _oauth_meta.pop(s, None)

    state = secrets.token_urlsafe(32)
    _oauth_states[state] = now + 600

    base_url = _extract_base_url(request)
    if "trycloudflare.com" in base_url or ("localhost" not in base_url and "127.0.0.1" not in base_url):
        redirect_uri = f"{base_url}/api/v1/auth/google/callback"
        frontend_callback = f"{base_url}/"
    else:
        redirect_uri = settings.GOOGLE_REDIRECT_URI
        frontend_callback = settings.FRONTEND_AUTH_CALLBACK_URL

    _oauth_meta[state] = {
        "redirect_uri": redirect_uri,
        "frontend_callback": frontend_callback
    }

    client_id, _ = _resolve_google_credentials()
    auth_url = (
        f"https://accounts.google.com/o/oauth2/v2/auth?"
        f"client_id={client_id}&redirect_uri={redirect_uri}&response_type=code&"
        f"scope=openid%20email%20profile&state={state}&access_type=offline&prompt=select_account"
    )

    if format == "json":
        return {"authorization_url": auth_url, "state": state}
    return RedirectResponse(url=auth_url, status_code=302)

@router.get("/google/callback")
async def google_callback(
    request: Request,
    code: Optional[str] = None,
    state: Optional[str] = None,
    db: AsyncSession = Depends(get_db)
):
    """Exchanges Google authorization code for token, fetches user info, and issues session token."""
    if not state or _oauth_states.get(state, 0) < time.time():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid or expired OAuth state parameter")

    _oauth_states.pop(state, None)
    meta = _oauth_meta.pop(state, {})
    redirect_uri = meta.get("redirect_uri") or settings.GOOGLE_REDIRECT_URI
    frontend_callback = meta.get("frontend_callback") or settings.FRONTEND_AUTH_CALLBACK_URL

    email = None
    name = None
    avatar_url = None

    client_id, client_secret = _resolve_google_credentials()

    # If live client_secret is available, exchange code with Google
    if code and client_secret:
        try:
            client = get_auth_http_client()
            token_resp = await client.post(
                "https://oauth2.googleapis.com/token",
                data={
                    "client_id": client_id,
                    "client_secret": client_secret,
                    "code": code,
                    "grant_type": "authorization_code",
                    "redirect_uri": redirect_uri
                }
            )
            token_data = token_resp.json()
            access_token = token_data.get("access_token")
            if access_token:
                user_resp = await client.get(
                    "https://www.googleapis.com/oauth2/v3/userinfo",
                    headers={"Authorization": f"Bearer {access_token}"}
                )
                google_user = user_resp.json()
                if str(google_user.get("email_verified")).lower() == "true":
                    email = google_user.get("email")
                name = google_user.get("name")
                avatar_url = google_user.get("picture")
            else:
                logger.warning(f"Google token response error: {token_data}")
        except Exception as e:
            logger.warning(f"Google live token exchange attempt note: {e}")

    if not email:
        return RedirectResponse(url=f"{frontend_callback}?error=Google+sign-in+could+not+be+verified", status_code=302)

    username = email.split("@")[0].replace("+", "_").replace(".", "_")
    name = name or username.replace("_", " ").title()
    avatar_url = avatar_url or f"https://api.dicebear.com/7.x/initials/svg?seed={username}&backgroundColor=ea4335,4285f4,34a853,fbbc05"

    try:
        session_token, user, tenant_id, role, tier = await _provision_user_and_token(
            db=db,
            gh_id=None,
            gh_username=username,
            email=email,
            name=name,
            avatar_url=avatar_url
        )
        redirect_target = f"{frontend_callback}?token={session_token}"
        return RedirectResponse(url=redirect_target, status_code=302)
    except Exception as e:
        logger.error(f"Google callback error in user provisioning: {e}", exc_info=True)
        import urllib.parse
        err_msg = urllib.parse.quote_plus(f"Google sign-in error: {e}")
        return RedirectResponse(url=f"{frontend_callback}?error={err_msg}", status_code=302)

class GoogleCredentialRequest(BaseModel):
    credential: str

@router.post("/google/verify-credential")
async def verify_google_credential(
    req: GoogleCredentialRequest,
    db: AsyncSession = Depends(get_db)
):
    """
    Verifies a Google Identity Services ID token with Google, checks that it was issued for this
    application and a verified email, provisions the user and returns a platform session token.
    """
    credential = (req.credential or "").strip()
    if not credential:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Missing Google credential token")

    try:
        client = get_auth_http_client()
        resp = await client.get("https://oauth2.googleapis.com/tokeninfo", params={"id_token": credential})
        google_data = resp.json() if resp.status_code == 200 else {}
    except (httpx.HTTPError, json.JSONDecodeError) as e:
        logger.warning(f"Google tokeninfo query failed: {e}")
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Google sign-in is unavailable. Try again.")

    if (
        google_data.get("aud") != settings.EFFECTIVE_GOOGLE_CLIENT_ID
        or google_data.get("iss") not in ("accounts.google.com", "https://accounts.google.com")
        or str(google_data.get("email_verified")).lower() != "true"
        or not google_data.get("email")
    ):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Google could not verify this sign-in.")

    email = google_data.get("email").strip().lower()
    name = google_data.get("name") or google_data.get("given_name") or email.split("@")[0]
    username = email.split("@")[0].replace("+", "_").replace(".", "_")
    avatar_url = google_data.get("picture") or f"https://api.dicebear.com/7.x/initials/svg?seed={username}&backgroundColor=ea4335,4285f4,34a853,fbbc05"

    session_token, user, tenant_id, role, tier = await _provision_user_and_token(
        db=db,
        gh_id=None,
        gh_username=username,
        email=email,
        name=name,
        avatar_url=avatar_url
    )

    return {
        "token": session_token,
        "token_type": "bearer",
        "authenticated": True,
        "user": user.github_username,
        "username": user.github_username,
        "id": user.id,
        "tenant_id": tenant_id,
        "role": role,
        "tier": tier,
        "avatar_url": user.avatar_url,
        "provider": "google"
    }

# ==============================================================================
# GitLab OAuth
# ==============================================================================

@router.get("/gitlab/login")
async def gitlab_login(format: Optional[str] = None):
    """Initiates GitLab OAuth 2.0 flow."""
    now = time.time()
    for s in [k for k, exp in _oauth_states.items() if exp < now]:
        _oauth_states.pop(s, None)

    state = secrets.token_urlsafe(32)
    _oauth_states[state] = now + 600

    client_id = settings.GITLAB_CLIENT_ID or "mock_gitlab_client_id"
    redirect_uri = settings.GITLAB_REDIRECT_URI
    auth_url = (
        f"https://gitlab.com/oauth/authorize?"
        f"client_id={client_id}&redirect_uri={redirect_uri}&response_type=code&"
        f"scope=read_user%20openid%20profile%20email&state={state}"
    )

    if format == "json":
        return {"authorization_url": auth_url, "state": state}
    return RedirectResponse(url=auth_url, status_code=302)

@router.get("/gitlab/callback")
async def gitlab_callback(
    code: Optional[str] = None,
    state: Optional[str] = None,
    db: AsyncSession = Depends(get_db)
):
    """Exchanges GitLab authorization code for user data."""
    if not code:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Missing authorization code")
    if not state or state not in _oauth_states or _oauth_states[state] < time.time():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid or expired OAuth state parameter")

    _oauth_states.pop(state, None)

    async with httpx.AsyncClient() as client:
        token_resp = await client.post(
            "https://gitlab.com/oauth/token",
            data={
                "client_id": settings.GITLAB_CLIENT_ID,
                "client_secret": settings.GITLAB_CLIENT_SECRET,
                "code": code,
                "grant_type": "authorization_code",
                "redirect_uri": settings.GITLAB_REDIRECT_URI
            }
        )
        token_data = token_resp.json()
        access_token = token_data.get("access_token")
        if not access_token:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Failed to retrieve access token from GitLab")

        user_resp = await client.get(
            "https://gitlab.com/api/v4/user",
            headers={"Authorization": f"Bearer {access_token}"}
        )
        gl_user = user_resp.json()

    if not gl_user.get("id"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="GitLab did not return a user profile")

    gl_username = gl_user.get("username") or f"gitlab_{gl_user.get('id', 'user')}"
    email = gl_user.get("email") or f"{gl_username}@users.noreply.gitlab.com"
    name = gl_user.get("name") or gl_username
    avatar_url = gl_user.get("avatar_url") or f"https://gitlab.com/uploads/-/system/user/avatar/{gl_user.get('id')}/avatar.png"

    session_token, user, tenant_id, role, tier = await _provision_user_and_token(
        db=db,
        gh_id=None,
        gh_username=f"gl_{gl_username}",
        email=email,
        name=name,
        avatar_url=avatar_url
    )

    redirect_target = f"{settings.FRONTEND_AUTH_CALLBACK_URL}?token={session_token}"
    return RedirectResponse(url=redirect_target, status_code=302)

@router.get("/me")
async def check_auth(
    authorization: Optional[str] = Header(None),
    db: AsyncSession = Depends(get_db)
):
    """Checks whether the currently provided token is valid and returns user profile with claims."""
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid authentication header."
        )
    token = authorization.split("Bearer ", 1)[1].strip()
    payload = decode_session_token(token)
    if not payload:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session expired or invalid. Please re-enter your password."
        )

    user_claim = payload.get("username") or payload.get("sub", "admin")
    user_id = payload.get("user_id") or payload.get("sub", "default-user")
    tenant_id = payload.get("tenant_id") or "default-org"
    role = payload.get("role", "owner")
    tier = payload.get("tier", "starter")

    # Same legacy alias as get_current_tenant; the rights themselves come from the database flag.
    lookup_id = "default-user" if user_id in ("admin", "admin-test") else user_id
    u = await db.get(User, lookup_id)
    is_admin = bool(u and u.is_superuser)

    return {
        "authenticated": True,
        "user": user_claim,
        "username": user_claim,
        "id": user_id,
        "tenant_id": tenant_id,
        "role": role,
        "tier": tier,
        "is_admin": is_admin
    }

@router.post("/logout")
async def logout():
    """Client-side token invalidation."""
    return {"status": "logged_out"}

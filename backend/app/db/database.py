import logging
from sqlalchemy import inspect, text
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker
from sqlalchemy.orm import declarative_base
from app.core.config import settings

logger = logging.getLogger(__name__)

Base = declarative_base()

# Configure engine with robust fallback
engine = None
AsyncSessionLocal = None

async def init_engine():
    global engine, AsyncSessionLocal
    candidate = create_async_engine(settings.DATABASE_URL, echo=False, future=True, pool_pre_ping=True)
    safe_url = candidate.url.render_as_string(hide_password=True)
    try:
        async with candidate.connect() as conn:
            await conn.execute(text("SELECT 1"))
    except Exception as error:
        # Fail loudly: quietly switching to another database would look like all data had been lost.
        await candidate.dispose()
        raise RuntimeError(
            f"Could not connect to the database at {safe_url} ({type(error).__name__}). Start it, or set "
            "DATABASE_URL (for a local file: sqlite+aiosqlite:////absolute/path/app.db)."
        ) from error

    engine = candidate
    logger.info(f"Connected to database at {safe_url}")
    AsyncSessionLocal = async_sessionmaker(
        bind=engine,
        class_=AsyncSession,
        expire_on_commit=False
    )
    return engine

async def get_session_factory():
    global AsyncSessionLocal
    if AsyncSessionLocal is None:
        await init_engine()
    return AsyncSessionLocal

async def get_db():
    factory = await get_session_factory()
    async with factory() as session:
        try:
            yield session
        finally:
            await session.close()

# Columns added after a table was first released: (table, column, PostgreSQL type, SQLite type).
ADDED_COLUMNS = [
    ("users", "password_hash", "VARCHAR(255)", "VARCHAR(255)"),
    ("tasks", "pr_review_status", "VARCHAR(64)", "VARCHAR(64)"),
    ("tasks", "pr_review_comments", "JSON DEFAULT '[]'::json", "TEXT"),
    ("tasks", "pr_merged", "BOOLEAN DEFAULT FALSE", "BOOLEAN DEFAULT FALSE"),
    ("tasks", "blocked_reason", "TEXT", "TEXT"),
    ("issues", "has_open_pr", "BOOLEAN DEFAULT FALSE", "BOOLEAN DEFAULT FALSE"),
    ("issues", "linked_pr_count", "INTEGER DEFAULT 0", "INTEGER DEFAULT 0"),
    ("issues", "linked_prs", "JSON DEFAULT '[]'::json", "TEXT"),
    ("issues", "is_reserved", "BOOLEAN DEFAULT FALSE", "BOOLEAN DEFAULT FALSE"),
    ("issues", "reservation_reason", "VARCHAR(512)", "VARCHAR(512)"),
    ("issues", "availability_status", "VARCHAR(32) DEFAULT 'AVAILABLE'", "VARCHAR(32) DEFAULT 'AVAILABLE'"),
    ("repositories", "tenant_id", "VARCHAR(36)", "VARCHAR(36)"),
    ("repositories", "user_id", "VARCHAR(36)", "VARCHAR(36)"),
    ("issues", "tenant_id", "VARCHAR(36)", "VARCHAR(36)"),
    ("issues", "user_id", "VARCHAR(36)", "VARCHAR(36)"),
    ("tasks", "tenant_id", "VARCHAR(36)", "VARCHAR(36)"),
    ("tasks", "user_id", "VARCHAR(36)", "VARCHAR(36)"),
    ("audit_logs", "tenant_id", "VARCHAR(36)", "VARCHAR(36)"),
    ("audit_logs", "user_id", "VARCHAR(36)", "VARCHAR(36)"),
    ("repositories", "is_gsoc", "BOOLEAN DEFAULT FALSE", "BOOLEAN DEFAULT FALSE"),
    ("repositories", "gsoc_org_name", "VARCHAR(255)", "VARCHAR(255)"),
    ("organizations", "sso_provider", "VARCHAR(64)", "VARCHAR(64)"),
    ("organizations", "sso_metadata_url", "VARCHAR(1024)", "VARCHAR(1024)"),
    ("organizations", "sso_entity_id", "VARCHAR(512)", "VARCHAR(512)"),
    ("organizations", "sso_enforced", "BOOLEAN DEFAULT FALSE", "BOOLEAN DEFAULT FALSE"),
    ("organizations", "sso_config", "JSON DEFAULT '{}'::json", "TEXT"),
    ("issues", "bounty_amount", "DOUBLE PRECISION DEFAULT 0.0", "REAL DEFAULT 0.0"),
    ("issues", "bounty_currency", "VARCHAR(16) DEFAULT 'USD'", "VARCHAR(16) DEFAULT 'USD'"),
    ("issues", "bounty_platform", "VARCHAR(64)", "VARCHAR(64)"),
    ("issues", "bounty_url", "VARCHAR(1024)", "VARCHAR(1024)"),
    ("issues", "bounty_status", "VARCHAR(32) DEFAULT 'NONE'", "VARCHAR(32) DEFAULT 'NONE'"),
    ("repositories", "is_private", "BOOLEAN DEFAULT FALSE", "BOOLEAN DEFAULT FALSE"),
    ("organization_settings", "triage_policy", "JSON DEFAULT '{}'::json", "TEXT"),
    ("runner_jobs", "priority", "INTEGER DEFAULT 10", "INTEGER DEFAULT 10"),
    ("user_settings", "hidden_issue_ids", "JSON DEFAULT '[]'::json", "TEXT"),
    ("issues", "imported_by_user", "BOOLEAN DEFAULT FALSE", "BOOLEAN DEFAULT FALSE"),
]


def _add_missing_columns(connection):
    inspector = inspect(connection)
    postgres = connection.dialect.name == "postgresql"
    for table, column, pg_type, sqlite_type in ADDED_COLUMNS:
        if column not in {existing["name"] for existing in inspector.get_columns(table)}:
            column_type = pg_type if postgres else sqlite_type
            connection.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {column_type}"))


async def _seed_owner_workspace(conn, true: str):
    """Creates the owner account, its workspace and membership once, and keeps the owner an administrator."""
    async def exists(query: str) -> bool:
        return (await conn.execute(text(query))).first() is not None

    if not await exists("SELECT 1 FROM users WHERE id = 'default-user' OR github_username = 'admin'"):
        await conn.execute(text(
            "INSERT INTO users (id, github_username, name, email, is_active, is_superuser, created_at, updated_at) "
            f"VALUES ('default-user', 'admin', 'Admin User', 'admin@example.com', {true}, {true}, "
            "CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
        ))
    # The seeded owner account keeps superuser access; everyone else is promoted from the admin console
    await conn.execute(text(f"UPDATE users SET is_superuser = {true} WHERE id = 'default-user'"))

    if not await exists("SELECT 1 FROM organizations WHERE id = 'default-org' OR slug = 'default-org'"):
        tier = getattr(settings, "DEFAULT_ORG_TIER", "pro")
        await conn.execute(text(
            "INSERT INTO organizations (id, name, slug, is_personal, billing_tier, created_at, updated_at) "
            f"VALUES ('default-org', 'Personal Workspace', 'default-org', {true}, :tier, "
            "CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
        ), {"tier": tier})

    # A membership needs both of its parents, which an older database may hold under other ids.
    if (
        await exists("SELECT 1 FROM users WHERE id = 'default-user'")
        and await exists("SELECT 1 FROM organizations WHERE id = 'default-org'")
    ):
        if not await exists("SELECT 1 FROM memberships WHERE user_id = 'default-user' AND org_id = 'default-org'"):
            await conn.execute(text(
                "INSERT INTO memberships (id, user_id, org_id, role, created_at, updated_at) "
                "VALUES ('default-membership', 'default-user', 'default-org', 'owner', "
                "CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
            ))
        for table in ("tasks", "audit_logs"):
            await conn.execute(text(
                f"UPDATE {table} SET tenant_id = 'default-org', user_id = 'default-user' WHERE tenant_id IS NULL"
            ))


async def create_tables():
    global engine
    if engine is None:
        await init_engine()
    # Ensure all models are imported into Base.metadata
    from app.models.models import (
        User, Organization, Membership, Repository, Issue, Task,
        DiscoveryCheckpoint, AuditLog, PlatformSettings,
        UserSettings, OrganizationSettings, Runner, RunnerJob,
        BillingCustomer, Subscription, UsageMeter, UpiPaymentRequest, WebhookSubscription
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        is_pg = conn.dialect.name == "postgresql"
        await conn.run_sync(_add_missing_columns)

        if is_pg:
            await conn.execute(text("ALTER TABLE runners ALTER COLUMN registration_token TYPE TEXT;"))
        for tbl in ("repositories", "issues", "tasks", "audit_logs"):
            await conn.execute(text(f"CREATE INDEX IF NOT EXISTS idx_{tbl}_tenant_id ON {tbl}(tenant_id);"))
            await conn.execute(text(f"CREATE INDEX IF NOT EXISTS idx_{tbl}_user_id ON {tbl}(user_id);"))

        # Backfill existing repositories in DB matching GSoC organizations
        from app.core.gsoc_orgs import GSOC_ORGS_MAP
        backfill = text(
            "UPDATE repositories SET is_gsoc = TRUE, gsoc_org_name = :org "
            "WHERE (LOWER(owner) = :key OR LOWER(name) = :key) AND (is_gsoc IS NULL OR is_gsoc = FALSE)"
        )
        for owner_key, org_name in GSOC_ORGS_MAP.items():
            await conn.execute(backfill, {"org": org_name, "key": owner_key.lower()})

        await _seed_owner_workspace(conn, "TRUE" if is_pg else "1")

    logger.info("Database tables verified and initialized.")

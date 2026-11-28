import os
import sys
from pathlib import Path
import pytest

# Ensure backend directory is in sys.path
backend_path = Path(__file__).resolve().parent.parent / "backend"
if str(backend_path) not in sys.path:
    sys.path.insert(0, str(backend_path))

# Deliberately not DATABASE_URL, which may point at real data. CI sets TEST_DATABASE_URL.
test_db_url = os.getenv("TEST_DATABASE_URL") or f"postgresql+asyncpg://{os.getenv('USER', 'postgres')}@localhost:5432/issuetopr_test"
os.environ["DATABASE_URL"] = test_db_url

# The app ships no default secrets, so the suite supplies its own.
os.environ["APP_PASSWORD"] = "test-only-master-password"
os.environ["GITHUB_WEBHOOK_SECRET"] = "test_github_webhook_secret_hmac_2026"
os.environ["STRIPE_WEBHOOK_SECRET"] = "whsec_mock_stripe_webhook_secret_2026"
os.environ["UPI_VPA"] = "test-payee@upi"
os.environ["UPI_PAYEE_NAME"] = "Test Payee"
os.environ["UPI_QR_IMAGE_PATH"] = "/test-upi-qr.png"

from app.core.config import settings
settings.DATABASE_URL = test_db_url

from app.db.database import create_tables, init_engine

@pytest.fixture(autouse=True, scope="session")
async def setup_test_db():
    await init_engine()
    await create_tables()
    yield

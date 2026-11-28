"""Regression test: nobody's payment details are built into the public code."""

import os
import subprocess
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent / "backend"
NAMES = ("UPI_VPA", "UPI_PAYEE_NAME", "UPI_QR_IMAGE_PATH")


def test_payment_details_come_only_from_the_environment():
    # A fresh interpreter with no .env loading shows exactly what the code itself supplies.
    code = (
        "import sys, types; sys.modules['dotenv'] = types.SimpleNamespace(load_dotenv=lambda *a, **k: None)\n"
        "from app.core.config import settings\n"
        f"print([getattr(settings, name) for name in {NAMES!r}])"
    )
    env = {key: value for key, value in os.environ.items() if key not in NAMES}
    env["PYTHONPATH"] = str(BACKEND)
    result = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip().splitlines()[-1] == "['', '', '']"

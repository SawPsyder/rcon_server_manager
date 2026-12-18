"""Make ``app`` importable and keep tests off the developer's real data dir."""

import os
import sys
import tempfile
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.config import Settings  # noqa: E402

# Tests that clear variables should never pick up credentials from a local .env.
Settings.model_config["env_file"] = None

# Never touch a real database or data dir from a test run
_test_dir = tempfile.TemporaryDirectory(prefix="ssm-tests-")
_TMP = Path(_test_dir.name)
os.environ["DATA_DIR"] = str(_TMP)
os.environ["DATABASE_URL"] = f"sqlite:///{(_TMP / 'test.db').as_posix()}"
os.environ["ADMIN_PASSWORD"] = "test-admin-password"
os.environ["SECRET_KEY"] = "test-secret-key"
os.environ["ENCRYPTION_KEY"] = ""

# Optional integrations must be OFF by default in tests. setdefault is no use
# here - it cannot override an already-exported value, and an exported SMTP or
# Turnstile var would make the suite talk to a live relay or to Cloudflare.
# Clear them outright.
for _optional in (
    "SMTP_HOST",
    "SMTP_USER",
    "SMTP_PASSWORD",
    "SMTP_FROM",
    "TURNSTILE_SITE_KEY",
    "TURNSTILE_SECRET",
    "STEAM_WEB_API_KEY",
    "STEAM_API_KEY",
    "PUBLIC_BASE_URL",
    "CLIENT_IP_HEADER",
    "TRUSTED_PROXY_IPS",  # legacy name; keep cleared so old shells cannot re-enable it
):
    os.environ.pop(_optional, None)

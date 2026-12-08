"""Deterministic isolated test settings."""

import base64
import os

os.environ["CARE4_MASTER_KEY_V1"] = base64.urlsafe_b64encode(b"T" * 32).decode("ascii")
os.environ["DJANGO_SECRET_KEY"] = "synthetic-test-secret-not-for-runtime"  # nosec B105  # noqa: S105

from .base import *  # noqa: E402,F403

DEBUG = False
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
TEST_ROOT = DATA_ROOT / "test-runtime"  # noqa: F405
DATABASES["default"]["NAME"] = TEST_ROOT / "test.sqlite3"  # noqa: F405
VAULT_ROOT = TEST_ROOT / "vault"
EXPORT_ROOT = TEST_ROOT / "exports"
REPORT_ROOT = TEST_ROOT / "reports"
TMP_ROOT = TEST_ROOT / "tmp"

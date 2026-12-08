"""Isolated loopback settings for the synthetic customer demonstration."""

from __future__ import annotations

from pathlib import Path

from care4.config import ConfigurationError

from .development import *  # noqa: F403

if CARE4_OPERATIONAL_MODE != "DEMO":  # noqa: F405
    raise ConfigurationError("The customer demonstration requires CARE4 DEMO mode")

_EXPECTED_CUSTOMER_DATA_ROOT = Path(BASE_DIR) / ".care4" / "customer-demo"  # noqa: F405
if Path(DATA_ROOT) != _EXPECTED_CUSTOMER_DATA_ROOT:  # noqa: F405
    raise ConfigurationError(
        "The customer demonstration requires the dedicated .care4/customer-demo data root"
    )

CARE4_CUSTOMER_DEMO = True
ROUTINE_RECORDING_ENABLED = True
SESSION_COOKIE_NAME = "care4_customer_demo_session"
CSRF_COOKIE_NAME = "care4_customer_demo_csrf"
SESSION_COOKIE_SECURE = False
CSRF_COOKIE_SECURE = False
LOGIN_REDIRECT_URL = "customer_demo_hub"
ROOT_URLCONF = "care4.customer_demo_urls"

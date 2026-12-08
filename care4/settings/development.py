"""Loopback-only local development and synthetic-demo settings."""

from __future__ import annotations

import os

from care4.config import ConfigurationError

from .base import *  # noqa: F403

_loopback_port_text = os.environ.get("CARE4_LOOPBACK_PORT", "8000")
if not _loopback_port_text.isascii() or not _loopback_port_text.isdecimal():
    raise ConfigurationError("CARE4_LOOPBACK_PORT must be a decimal TCP port")
CARE4_LOOPBACK_PORT = int(_loopback_port_text)
if not 1 <= CARE4_LOOPBACK_PORT <= 65_535:
    raise ConfigurationError("CARE4_LOOPBACK_PORT must be between 1 and 65535")

# This settings module is used only for Django's loopback HTTP server. Trust only
# the exact active loopback port; the same-origin referrer policy below preserves
# a tuple origin for same-origin forms while an opaque ``null`` origin stays denied.
ALLOWED_HOSTS = ["127.0.0.1", "localhost"]
CARE4_LOOPBACK_INTERVIEW_LOGIN = True
CSRF_TRUSTED_ORIGINS = [
    f"http://127.0.0.1:{CARE4_LOOPBACK_PORT}",
    f"http://localhost:{CARE4_LOOPBACK_PORT}",
]
CSRF_COOKIE_SECURE = False
SESSION_COOKIE_SECURE = False
SECURE_REFERRER_POLICY = "same-origin"

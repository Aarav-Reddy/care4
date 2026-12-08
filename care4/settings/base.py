"""Shared settings with privacy-preserving defaults."""

from __future__ import annotations

import os
from pathlib import Path

from care4.config import (
    ConfigurationError,
    get_value,
    parse_bool,
    parse_env_file,
    safe_data_root,
    validate_mode,
)

BASE_DIR = Path(__file__).resolve().parents[2]
DATA_ROOT = safe_data_root(BASE_DIR, os.environ.get("CARE4_DATA_ROOT"))
SECRETS_FILE = DATA_ROOT / "secrets.env"
MASTER_REWRAP_PENDING_FILE = DATA_ROOT / "secrets.env.rewrap-pending"
if MASTER_REWRAP_PENDING_FILE.exists() and not parse_bool(
    os.environ.get("CARE4_MASTER_REWRAP_RECOVERY"), default=False
):
    raise ConfigurationError(
        "A master-key rewrap is pending. Normal startup is blocked; resume the "
        "rewrap-tenant-keys operator command with the same exact key material."
    )
LOCAL_VALUES = parse_env_file(SECRETS_FILE)

SECRET_KEY = get_value(LOCAL_VALUES, "DJANGO_SECRET_KEY", "care4-not-configured")
DEBUG = parse_bool(get_value(LOCAL_VALUES, "CARE4_DEBUG"), default=False)
ALLOWED_HOSTS = ["127.0.0.1", "localhost", "[::1]"]
CARE4_OPERATIONAL_MODE = validate_mode(get_value(LOCAL_VALUES, "CARE4_OPERATIONAL_MODE", "DEMO"))
CARE4_MASTER_KEY_V1 = get_value(LOCAL_VALUES, "CARE4_MASTER_KEY_V1")
CARE4_MASTER_KEY_VERSION = 1
CARE4_BUILD_ID = get_value(LOCAL_VALUES, "CARE4_BUILD_ID", "care4-local-uncommitted")
ROUTINE_RECORDING_ENABLED = parse_bool(
    get_value(LOCAL_VALUES, "CARE4_ROUTINE_RECORDING_ENABLED"), default=False
)
SAMPLE_VOICE_REVIEW_ENABLED = parse_bool(
    get_value(LOCAL_VALUES, "CARE4_SAMPLE_VOICE_REVIEW_ENABLED"), default=False
)
MAX_ROUTINE_UPLOAD_BYTES = 15 * 1024 * 1024
VAULT_ROOT = DATA_ROOT / "vault"
EXPORT_ROOT = DATA_ROOT / "exports"
REPORT_ROOT = DATA_ROOT / "reports"
TMP_ROOT = DATA_ROOT / "tmp"
DATA_UPLOAD_MAX_MEMORY_SIZE = MAX_ROUTINE_UPLOAD_BYTES + 64 * 1024
FILE_UPLOAD_MAX_MEMORY_SIZE = MAX_ROUTINE_UPLOAD_BYTES
FILE_UPLOAD_HANDLERS = ["django.core.files.uploadhandler.MemoryFileUploadHandler"]

INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "apps.core",
    "apps.organizations",
    "apps.governance",
    "apps.care_profiles",
    "apps.simulations",
    "apps.workforce",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "care4.middleware.ActiveOrganizationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "care4.middleware.SecurityHeadersMiddleware",
]

ROOT_URLCONF = "care4.urls"
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "care4.middleware.operational_mode",
            ]
        },
    }
]
WSGI_APPLICATION = "care4.wsgi.application"
ASGI_APPLICATION = "care4.asgi.application"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": DATA_ROOT / "db.sqlite3",
        "OPTIONS": {"timeout": 20},
    }
}

AUTH_USER_MODEL = "organizations.User"
AUTHENTICATION_BACKENDS = [
    "apps.core.interview_login.InterviewCandidateBackend",
    "django.contrib.auth.backends.ModelBackend",
]
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]
PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.Argon2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
]

LANGUAGE_CODE = "en"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = DATA_ROOT / "static"
STATICFILES_DIRS = [BASE_DIR / "static"]
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "dashboard"
LOGOUT_REDIRECT_URL = "login"
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Strict"
SESSION_COOKIE_AGE = 8 * 60 * 60
SESSION_SAVE_EVERY_REQUEST = True
CSRF_COOKIE_HTTPONLY = True
CSRF_COOKIE_SAMESITE = "Strict"
X_FRAME_OPTIONS = "DENY"
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "no-referrer"
SECURE_CROSS_ORIGIN_OPENER_POLICY = "same-origin"
SECURE_SSL_REDIRECT = False

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"safe_json": {"()": "care4.logging.SafeJsonFormatter"}},
    "filters": {"redaction": {"()": "care4.logging.RedactionFilter"}},
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "safe_json",
            "filters": ["redaction"],
        }
    },
    "loggers": {
        "care4": {"handlers": ["console"], "level": "INFO", "propagate": False},
        "django.request": {"handlers": ["console"], "level": "WARNING", "propagate": False},
    },
}

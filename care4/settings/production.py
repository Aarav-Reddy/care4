"""Fail-closed production settings; deployment evidence is not yet satisfied."""

from care4.config import (
    ConfigurationError,
    decode_master_key,
    get_value,
    validate_django_secret,
)

from .base import *  # noqa: F403

DEBUG = False
required_host = get_value(LOCAL_VALUES, "CARE4_ALLOWED_HOST")  # noqa: F405
# This fail-closed guard compares an unsafe literal; it never binds a listener.
if not required_host or required_host in {"*", "0.0.0.0"}:  # noqa: S104  # nosec B104
    raise ConfigurationError("Production requires a specific CARE4_ALLOWED_HOST")
SECRET_KEY = validate_django_secret(SECRET_KEY)  # noqa: F405
decode_master_key(CARE4_MASTER_KEY_V1)  # noqa: F405
ALLOWED_HOSTS = [required_host]
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
SECURE_SSL_REDIRECT = True
SECURE_HSTS_SECONDS = 31_536_000
SECURE_HSTS_INCLUDE_SUBDOMAINS = True
SECURE_HSTS_PRELOAD = True

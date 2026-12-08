"""Django system checks for operational safety invariants."""

from __future__ import annotations

from pathlib import Path

from django.conf import settings
from django.core.checks import Error, Tags, register

from care4.config import ConfigurationError, decode_master_key


@register(Tags.security)
def care4_security_checks(app_configs: object, **kwargs: object) -> list[Error]:
    errors: list[Error] = []
    # This fail-closed guard compares an unsafe literal; it never binds a listener.
    if "*" in settings.ALLOWED_HOSTS or "0.0.0.0" in settings.ALLOWED_HOSTS:  # noqa: S104  # nosec B104
        errors.append(Error("Wildcard or all-interface host is not permitted", id="care4.E001"))
    try:
        decode_master_key(settings.CARE4_MASTER_KEY_V1)
    except ConfigurationError as exc:
        errors.append(Error(str(exc), id="care4.E002"))
    root = Path(settings.DATA_ROOT)
    if root.exists() and root.is_symlink():
        errors.append(Error("Data root must not be a symlink", id="care4.E003"))
    return errors

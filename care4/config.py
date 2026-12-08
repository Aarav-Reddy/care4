"""Strict, non-executing configuration helpers."""

from __future__ import annotations

import base64
import binascii
import os
import stat
from pathlib import Path

from care4.safe_files import (
    SafeFileError,
    SafeFileMissingError,
    read_bounded_regular_file,
)


class ConfigurationError(RuntimeError):
    """Raised when security-sensitive configuration is invalid."""


ALLOWED_MODES = frozenset({"DEMO", "TRAINING", "SHADOW"})
PROHIBITED_MODES = frozenset({"HIRING_DECISION", "AUTO_REJECT", "AUTO_ASSIGN", "CLINICAL"})
DEMO_RUNTIME_MARKER = b'{"purpose":"CARE4_SYNTHETIC_INTERVIEW_DEMO","schema_version":"1.0"}\n'
DEMO_RUNTIME_MARKER_NAME = "synthetic-interview-demo.json"


def parse_env_file(path: Path) -> dict[str, str]:
    """Parse a small KEY=VALUE file without shell execution or interpolation."""
    try:
        raw = read_bounded_regular_file(
            trusted_root=path.parent,
            relative_path=path.name,
            maximum_bytes=32_768,
            purpose="Configuration file",
        )
    except SafeFileMissingError:
        return {}
    except SafeFileError as exc:
        raise ConfigurationError("Configuration file is unavailable or unsafe") from exc
    result: dict[str, str] = {}
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ConfigurationError("Configuration file is not valid UTF-8") from exc
    for number, source_line in enumerate(text.splitlines(), start=1):
        line = source_line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            raise ConfigurationError(f"Malformed configuration line {number}")
        key, value = line.split("=", 1)
        key = key.strip()
        if not key or not key.replace("_", "").isalnum() or not key[0].isalpha():
            raise ConfigurationError(f"Invalid configuration key on line {number}")
        if key in result:
            raise ConfigurationError(f"Duplicate configuration key: {key}")
        if "\x00" in value:
            raise ConfigurationError(f"NUL byte in configuration value: {key}")
        result[key] = value.strip()
    return result


def get_value(values: dict[str, str], key: str, default: str | None = None) -> str | None:
    """Return an explicit process value before a secrets-file value."""
    return os.environ.get(key, values.get(key, default))


def parse_bool(value: str | None, *, default: bool = False) -> bool:
    if value is None:
        return default
    normalized = value.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise ConfigurationError("Boolean configuration must be true/false, yes/no, on/off, or 1/0")


def validate_mode(value: str | None) -> str:
    mode = (value or "DEMO").strip().upper()
    if mode not in ALLOWED_MODES:
        if mode in PROHIBITED_MODES:
            raise ConfigurationError(f"Operational mode {mode!r} is prohibited")
        raise ConfigurationError(
            f"Unsupported operational mode {mode!r}; allowed: {', '.join(sorted(ALLOWED_MODES))}"
        )
    return mode


def decode_master_key(encoded: str | None) -> bytes:
    """Decode and structurally validate the version-one 32-byte master key."""
    if not encoded:
        raise ConfigurationError("CARE4_MASTER_KEY_V1 is missing")
    try:
        decoded = base64.b64decode(encoded.encode("ascii"), altchars=b"-_", validate=True)
    except (UnicodeEncodeError, binascii.Error, ValueError) as exc:
        raise ConfigurationError("CARE4_MASTER_KEY_V1 is not valid URL-safe base64") from exc
    if len(decoded) != 32:
        raise ConfigurationError("CARE4_MASTER_KEY_V1 must decode to exactly 32 bytes")
    return decoded


def validate_django_secret(value: str | None) -> str:
    """Require structurally credible secret material before production startup."""
    if value is None or len(value) < 50:
        raise ConfigurationError("DJANGO_SECRET_KEY must contain at least 50 characters")
    if value.strip() != value or any(ord(character) < 0x20 for character in value):
        raise ConfigurationError("DJANGO_SECRET_KEY contains unsafe whitespace or control data")
    return value


def safe_data_root(repository_root: Path, configured: str | None) -> Path:
    if configured:
        root = Path(configured)
    else:
        legacy_root = repository_root / ".care4"
        interview_root = legacy_root / "interview-demo"
        if interview_root.exists():
            try:
                root_metadata = interview_root.lstat()
            except OSError as exc:
                raise ConfigurationError(
                    "The default interview data root cannot be inspected safely"
                ) from exc
            if stat.S_ISLNK(root_metadata.st_mode) or not stat.S_ISDIR(root_metadata.st_mode):
                raise ConfigurationError(
                    "The default interview data root must be a regular directory"
                )
            try:
                marker = read_bounded_regular_file(
                    trusted_root=interview_root,
                    relative_path=DEMO_RUNTIME_MARKER_NAME,
                    maximum_bytes=512,
                    purpose="Synthetic interview runtime marker",
                )
            except (SafeFileError, SafeFileMissingError) as exc:
                raise ConfigurationError(
                    "The default interview data root lacks a valid ownership marker"
                ) from exc
            if marker != DEMO_RUNTIME_MARKER:
                raise ConfigurationError(
                    "The default interview data root ownership marker is invalid"
                )
            root = interview_root
        else:
            root = legacy_root
    root = root.expanduser()
    if not root.is_absolute():
        root = repository_root / root
    if root.exists() and root.is_symlink():
        raise ConfigurationError("CARE4 data root must not be a symlink")
    resolved_parent = root.parent.resolve()
    candidate = resolved_parent / root.name
    try:
        candidate.relative_to(repository_root.resolve())
    except ValueError as exc:
        raise ConfigurationError("CARE4 data root must remain inside the repository") from exc
    return candidate

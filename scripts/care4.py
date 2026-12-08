#!/usr/bin/env python3
"""Cross-platform, standard-library-first operator entry point for Care4."""

from __future__ import annotations

import argparse
import base64
import binascii
import errno
import getpass
import hashlib
import hmac
import ipaddress
import json
import os
import platform
import re
import secrets
import shlex
import shutil
import signal
import socket
import sqlite3
import stat

# Security: subprocesses are fixed local executables and shell execution is never used.
import subprocess  # noqa: S404  # nosec B404
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from types import FrameType
from typing import Any, NoReturn, cast

sys.dont_write_bytecode = True

REPOSITORY_ROOT = Path(__file__).absolute().parent.parent
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))

from care4.config import DEMO_RUNTIME_MARKER  # noqa: E402
from care4.runtime_support import (  # noqa: E402
    RUNTIME_SUPPORT_POLICY,
    is_supported_python,
    python_candidate_commands,
)
from care4.safe_files import (  # noqa: E402
    SafeFileError,
    SafeFileMissingError,
    read_bounded_regular_file,
)

SCRIPT_PATH = REPOSITORY_ROOT / "scripts" / "care4.py"
MANAGE_PATH = REPOSITORY_ROOT / "manage.py"
LOCK_PATH = REPOSITORY_ROOT / "requirements.lock.txt"
VENV_ROOT = REPOSITORY_ROOT / ".venv"
DATA_ROOT = REPOSITORY_ROOT / ".care4"
LEGACY_DATA_ROOT = DATA_ROOT
DEFAULT_INTERVIEW_DATA_ROOT = LEGACY_DATA_ROOT / "interview-demo"
DEFAULT_CUSTOMER_DEMO_DATA_ROOT = LEGACY_DATA_ROOT / "customer-demo"
SECRETS_PATH = DATA_ROOT / "secrets.env"
MASTER_REWRAP_PENDING_PATH = DATA_ROOT / "secrets.env.rewrap-pending"
CREDENTIALS_PATH = DATA_ROOT / "bootstrap-credentials.txt"
VAULT_ROOT = DATA_ROOT / "vault"
EXPORT_ROOT = DATA_ROOT / "exports"
REPORT_ROOT = DATA_ROOT / "reports"
TMP_ROOT = DATA_ROOT / "tmp"
VERIFICATION_REPORT_PATH = REPORT_ROOT / "verification-latest.json"
DEMO_RUNTIME_MARKER_PATH = DATA_ROOT / "synthetic-interview-demo.json"

APPROVED_INDEX = "https://pypi.org/simple"
MAX_CONFIG_BYTES = 32_768
MAX_LOCK_BYTES = 512 * 1024
MAX_CREDENTIAL_BYTES = 16_384
MAX_VERIFICATION_REPORT_BYTES = 4 * 1024 * 1024
MAX_DEMO_FREEZE_CHECKPOINT_BYTES = 512 * 1024
MAX_DEMO_FREEZE_SOURCE_FILES = 4_096
MAX_DEMO_FREEZE_SOURCE_BYTES = 64 * 1024 * 1024
MAX_DEMO_FREEZE_SOURCE_FILE_BYTES = 2 * 1024 * 1024
MAX_DEMO_FREEZE_COMMAND_OUTPUT_BYTES = 4 * 1024 * 1024
MAX_CAPTURE_SUMMARY_BYTES = 4_000
MAX_DEMO_DIAGNOSTIC_BYTES = 64 * 1024
MAX_DEMO_DIAGNOSTIC_EVENTS = 128
MAX_DEMO_SERVER_OUTPUT_LINE_BYTES = 4 * 1024
COMMAND_TIMEOUT_SECONDS = 900
VERIFY_REEXEC_TIMEOUT_SECONDS = 7_200
# The runner executes four isolated partitions with at most two concurrent
# workers. Bound the coordinator above two complete worker-timeout waves so it
# can collect every receipt and clean up deterministically on a slower Mac.
SHARDED_SUITE_TIMEOUT_SECONDS = 3_720
SHARDED_SUITE_TIMED_OUT_EXIT = 124
GRACEFUL_VERIFY_STOP_SECONDS = 90
DEMO_HEALTH_TIMEOUT_SECONDS = 30
SAFE_REASON_CODE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_]{0,63}$")
SAFE_BUILD_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
SAFE_SHA256 = re.compile(r"^[a-f0-9]{64}$")
SAFE_ENV_NAME = re.compile(r"^[A-Z][A-Z0-9_]{0,79}$")
SAFE_DATA_PATH_COMPONENT = re.compile(r"^[A-Za-z0-9._ -]{1,128}$")
SAFE_TEST_MODULE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)+$")
SAFE_TEST_ID = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)+$")
SAFE_COVERAGE_TOTAL = re.compile(
    r"^TOTAL\s+(?P<statements>[0-9]+)\s+(?P<missing>[0-9]+)\s+"
    r"(?P<branches>[0-9]+)\s+(?P<partial>[0-9]+)\s+"
    r"(?P<percent>[0-9]+(?:\.[0-9]{1,2})?)%$"
)
SAFE_SHARD_METRICS_PREFIX = "CARE4_SAFE_DJANGO_SHARDS_V1 "
LOCK_ENTRY = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)==([^;\s]+)$")
CONFIG_KEY = re.compile(r"^[A-Z][A-Z0-9_]*$")
ALLOWED_CONFIG_KEYS = frozenset(
    {
        "DJANGO_SECRET_KEY",
        "CARE4_MASTER_KEY_V1",
        "CARE4_OPERATIONAL_MODE",
        "CARE4_DEBUG",
        "CARE4_ROUTINE_RECORDING_ENABLED",
        "CARE4_SAMPLE_VOICE_REVIEW_ENABLED",
        "CARE4_BUILD_ID",
        "CARE4_ALLOW_UNSAFE_BIND",
    }
)
ALLOWED_MODES = frozenset({"DEMO", "TRAINING", "SHADOW"})
BOOL_VALUES = frozenset({"0", "1", "false", "true", "no", "yes", "off", "on"})
DEMO_FREEZE_CHECKPOINT_KIND = "CARE4_DEMO_FREEZE_CHECKPOINT"
DEMO_FREEZE_CHECKPOINT_SCHEMA_VERSION = "1.1"
DEMO_FREEZE_SOURCE_ALLOWLIST_VERSION = "CARE4_DEMO_FREEZE_SOURCE_V1"
DEMO_FREEZE_SYNTHETIC_SEED_VERSION = "CARE4_SYNTHETIC_INTERVIEW_SEED_V1"
DEMO_FREEZE_SOURCE_DIRECTORIES = frozenset(
    {
        "apps",
        "care4",
        "docs",
        "ontology",
        "policies",
        "schemas",
        "scripts",
        "static",
        "templates",
        "tests",
    }
)
DEMO_FREEZE_SOURCE_ROOT_FILES = frozenset(
    {
        ".editorconfig",
        ".gitignore",
        "AGENTS.md",
        "DEMO.md",
        "NOTICE.md",
        "README.md",
        "Start Care4 Customer Demo.command",
        "Start Care4 Demo.command",
        "manage.py",
        "pyproject.toml",
        "requirements-dev.in",
        "requirements.in",
        "requirements.lock.txt",
    }
)
DEMO_FREEZE_SOURCE_SUFFIXES = frozenset(
    {
        ".py",
        ".md",
        ".toml",
        ".in",
        ".txt",
        ".json",
        ".html",
        ".css",
        ".js",
        ".mjs",
        ".command",
    }
)
DEMO_FREEZE_SOURCE_TEXT_NAMES = frozenset({".editorconfig", ".gitignore"})
DEMO_FREEZE_EXCLUDED_DIRECTORY_NAMES = frozenset(
    {"__pycache__", ".ruff_cache", ".mypy_cache", ".pytest_cache"}
)
DEMO_FREEZE_REQUIRED_CHECKS = (
    "migration_state",
    "schema_state",
    "build_manifest_state",
    "demo_readiness",
)
SAFE_INHERITED_ENVIRONMENT = frozenset(
    {
        "PATH",
        "SYSTEMROOT",
        "WINDIR",
        "COMSPEC",
        "PATHEXT",
        "LANG",
        "LC_ALL",
        "LC_CTYPE",
        "TERM",
        "COLORTERM",
        "TZ",
        "SSL_CERT_FILE",
        "SSL_CERT_DIR",
    }
)


def _prepare_repository_imports() -> None:
    repository = str(REPOSITORY_ROOT)
    if repository not in sys.path:
        sys.path.insert(0, repository)


class OperatorError(RuntimeError):
    """A bounded, non-sensitive failure suitable for operator output."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class ProcessResult:
    """A subprocess result with raw output kept only in memory for immediate use."""

    returncode: int
    stdout: bytes
    stderr: bytes
    duration_seconds: float
    timed_out: bool = False


@dataclass(frozen=True)
class VerificationResult:
    """Machine-readable command result plus non-persisted output digests."""

    record: dict[str, object]
    stdout_digest: str
    stderr_digest: str


@dataclass(frozen=True)
class DemoPortStatus:
    """Result of a loopback-only bind-and-listen availability check."""

    code: str
    error_number: int | None


@dataclass(frozen=True)
class LoopbackProbeResult:
    """Bounded result from one fixed loopback readiness endpoint."""

    status: int
    content_type: str
    body: bytes
    location: str
    error_code: str | None = None


@dataclass(frozen=True)
class DemoServerReadiness:
    """One precise server-readiness state suitable for operator output."""

    ready: bool
    failure_code: str
    detail: str

    def __bool__(self) -> bool:
        return self.ready


def _fail(code: str, message: str) -> NoReturn:
    raise OperatorError(code, message)


def _relative(path: Path) -> str:
    try:
        return path.relative_to(REPOSITORY_ROOT).as_posix()
    except ValueError:
        return "<outside-repository>"


def _assert_repo_path(path: Path, *, allow_missing: bool = False) -> Path:
    """Reject traversal, out-of-root paths, and symlink components."""

    absolute = path if path.is_absolute() else REPOSITORY_ROOT / path
    try:
        relative = absolute.relative_to(REPOSITORY_ROOT)
    except ValueError:
        _fail("CARE4-PATH-OUTSIDE-ROOT", "A required path is outside the repository")
    if any(part in {"", ".", ".."} for part in relative.parts):
        _fail("CARE4-PATH-NOT-NORMALIZED", "A required path is not normalized")
    cursor = REPOSITORY_ROOT
    if cursor.is_symlink():
        _fail("CARE4-ROOT-SYMLINK", "The repository root must not be a symlink")
    for index, part in enumerate(relative.parts):
        cursor /= part
        try:
            metadata = cursor.lstat()
        except FileNotFoundError:
            if allow_missing:
                return absolute
            _fail("CARE4-PATH-MISSING", f"Required repository path is missing: {_relative(cursor)}")
        if stat.S_ISLNK(metadata.st_mode):
            _fail("CARE4-PATH-SYMLINK", f"Symlink path is refused: {_relative(cursor)}")
        if index < len(relative.parts) - 1 and not stat.S_ISDIR(metadata.st_mode):
            _fail(
                "CARE4-PATH-PARENT-TYPE",
                f"Required path parent is not a directory: {_relative(cursor)}",
            )
    return absolute


def _validated_data_root(
    configured: str | os.PathLike[str],
    *,
    require_isolated_demo: bool = False,
) -> Path:
    """Resolve a runtime root without expansion, traversal, or symlink following."""

    raw = os.fspath(configured)
    if (
        not raw
        or raw.startswith("~")
        or "\x00" in raw
        or any(ord(character) < 0x20 for character in raw)
    ):
        _fail("CARE4-DATA-ROOT-INVALID", "CARE4_DATA_ROOT is malformed")
    supplied = Path(raw)
    if ".." in supplied.parts:
        _fail("CARE4-DATA-ROOT-TRAVERSAL", "CARE4_DATA_ROOT may not contain parent traversal")
    candidate = supplied if supplied.is_absolute() else REPOSITORY_ROOT / supplied
    candidate = candidate.absolute()
    try:
        relative_to_repository = candidate.relative_to(REPOSITORY_ROOT)
    except ValueError:
        _fail("CARE4-DATA-ROOT-OUTSIDE", "CARE4_DATA_ROOT must remain inside the repository")
    if any(
        SAFE_DATA_PATH_COMPONENT.fullmatch(part) is None for part in relative_to_repository.parts
    ):
        _fail(
            "CARE4-DATA-ROOT-CHARACTERS",
            "CARE4_DATA_ROOT contains an unsupported path character",
        )
    if candidate == REPOSITORY_ROOT:
        _fail("CARE4-DATA-ROOT-BROAD", "The repository root cannot be used as runtime storage")
    try:
        candidate.relative_to(LEGACY_DATA_ROOT)
    except ValueError:
        _fail(
            "CARE4-DATA-ROOT-NOT-PRIVATE",
            "CARE4_DATA_ROOT must remain under the repository-local .care4 directory",
        )
    _assert_repo_path(candidate, allow_missing=True)
    if require_isolated_demo:
        try:
            relative = candidate.relative_to(LEGACY_DATA_ROOT)
        except ValueError:
            _fail(
                "CARE4-DEMO-ROOT-NOT-ISOLATED",
                "The interview data root must be a dedicated child of .care4",
            )
        if not relative.parts:
            _fail(
                "CARE4-DEMO-ROOT-NOT-ISOLATED",
                "The interview demo will not modify the ambiguous legacy .care4 root",
            )
    return candidate


def _set_data_root(path: Path) -> None:
    """Update all operator paths after one validated runtime-root selection."""

    global CREDENTIALS_PATH
    global DATA_ROOT
    global DEMO_RUNTIME_MARKER_PATH
    global EXPORT_ROOT
    global MASTER_REWRAP_PENDING_PATH
    global REPORT_ROOT
    global SECRETS_PATH
    global TMP_ROOT
    global VAULT_ROOT
    global VERIFICATION_REPORT_PATH

    DATA_ROOT = path
    SECRETS_PATH = path / "secrets.env"
    MASTER_REWRAP_PENDING_PATH = path / "secrets.env.rewrap-pending"
    CREDENTIALS_PATH = path / "bootstrap-credentials.txt"
    VAULT_ROOT = path / "vault"
    EXPORT_ROOT = path / "exports"
    REPORT_ROOT = path / "reports"
    TMP_ROOT = path / "tmp"
    VERIFICATION_REPORT_PATH = REPORT_ROOT / "verification-latest.json"
    DEMO_RUNTIME_MARKER_PATH = path / "synthetic-interview-demo.json"


def _configure_data_root_from_environment() -> None:
    configured = os.environ.get("CARE4_DATA_ROOT")
    if configured is not None:
        _set_data_root(_validated_data_root(configured))


def _create_private_directory_chain(path: Path) -> None:
    """Create only missing repository descendants with owner-only permissions."""

    checked = _validated_data_root(path)
    relative = checked.relative_to(REPOSITORY_ROOT)
    cursor = REPOSITORY_ROOT
    for part in relative.parts:
        cursor /= part
        try:
            metadata = cursor.lstat()
        except FileNotFoundError:
            previous = os.umask(0o077)
            try:
                cursor.mkdir(mode=0o700)
            except FileExistsError:
                metadata = cursor.lstat()
                if stat.S_ISLNK(metadata.st_mode) or not stat.S_ISDIR(metadata.st_mode):
                    _fail(
                        "CARE4-DIRECTORY-UNSAFE",
                        f"Unsafe runtime directory: {_relative(cursor)}",
                    )
            finally:
                os.umask(previous)
            continue
        if stat.S_ISLNK(metadata.st_mode) or not stat.S_ISDIR(metadata.st_mode):
            _fail(
                "CARE4-DIRECTORY-UNSAFE",
                f"Unsafe runtime directory: {_relative(cursor)}",
            )


def _select_interview_data_root(*, allow_create: bool) -> Path:
    """Select and verify the explicitly owned synthetic interview runtime."""

    configured = os.environ.get("CARE4_DATA_ROOT")
    candidate = _validated_data_root(
        configured if configured is not None else DEFAULT_INTERVIEW_DATA_ROOT,
        require_isolated_demo=True,
    )
    _set_data_root(candidate)
    if not DATA_ROOT.exists():
        if not allow_create:
            _fail(
                "CARE4-DEMO-NOT-INSTALLED",
                "The isolated interview demo is not installed; run `care4 demo` once",
            )
        _create_private_directory_chain(DATA_ROOT)
    else:
        _assert_repo_path(DATA_ROOT)
        if not DATA_ROOT.is_dir():
            _fail("CARE4-DEMO-ROOT-UNSAFE", "The interview data root is not a directory")
    if DEMO_RUNTIME_MARKER_PATH.exists():
        marker = _safe_read(DEMO_RUNTIME_MARKER_PATH, maximum_bytes=512)
        if not hmac.compare_digest(marker, DEMO_RUNTIME_MARKER):
            _fail(
                "CARE4-DEMO-MARKER-INVALID",
                "The interview data root ownership marker is invalid; no data was changed",
            )
    else:
        try:
            first_entry = next(DATA_ROOT.iterdir(), None)
        except OSError:
            _fail("CARE4-DEMO-ROOT-UNSAFE", "The interview data root cannot be inspected safely")
        if first_entry is not None:
            _fail(
                "CARE4-DEMO-ROOT-AMBIGUOUS",
                "The selected runtime contains unrecognized data and was preserved unchanged",
            )
        if not allow_create:
            _fail(
                "CARE4-DEMO-NOT-INSTALLED",
                "The isolated interview demo is not installed; run `care4 demo` once",
            )
        _write_exclusive_private(DEMO_RUNTIME_MARKER_PATH, DEMO_RUNTIME_MARKER)
    return DATA_ROOT


def _select_customer_demo_data_root(*, allow_create: bool) -> Path:
    """Select only the dedicated, marker-owned synthetic customer runtime."""

    configured = os.environ.get("CARE4_DATA_ROOT")
    candidate = _validated_data_root(
        configured if configured is not None else DEFAULT_CUSTOMER_DEMO_DATA_ROOT,
        require_isolated_demo=True,
    )
    if candidate != DEFAULT_CUSTOMER_DEMO_DATA_ROOT:
        _fail(
            "CARE4-CUSTOMER-DEMO-ROOT",
            "The customer demo must use the dedicated .care4/customer-demo runtime",
        )
    _set_data_root(candidate)
    if not DATA_ROOT.exists():
        if not allow_create:
            _fail(
                "CARE4-CUSTOMER-DEMO-NOT-INSTALLED",
                "The customer demo is not installed; run `care4 customer-demo` once",
            )
        _create_private_directory_chain(DATA_ROOT)
    elif not DATA_ROOT.is_dir():
        _fail("CARE4-CUSTOMER-DEMO-ROOT", "The customer data root is not a directory")
    if DEMO_RUNTIME_MARKER_PATH.exists():
        marker = _safe_read(DEMO_RUNTIME_MARKER_PATH, maximum_bytes=512)
        if not hmac.compare_digest(marker, DEMO_RUNTIME_MARKER):
            _fail(
                "CARE4-CUSTOMER-DEMO-MARKER",
                "The customer data-root ownership marker is invalid; no data was changed",
            )
    else:
        try:
            first_entry = next(DATA_ROOT.iterdir(), None)
        except OSError:
            _fail("CARE4-CUSTOMER-DEMO-ROOT", "The customer data root cannot be inspected")
        if first_entry is not None:
            _fail(
                "CARE4-CUSTOMER-DEMO-ROOT",
                "The customer runtime contains unrecognized data and was preserved unchanged",
            )
        if not allow_create:
            _fail(
                "CARE4-CUSTOMER-DEMO-NOT-INSTALLED",
                "The customer demo is not installed; run `care4 customer-demo` once",
            )
        _write_exclusive_private(DEMO_RUNTIME_MARKER_PATH, DEMO_RUNTIME_MARKER)
    return DATA_ROOT


def _select_demo_ready_data_root() -> str:
    """Select an isolated runtime, or inspect the legacy default strictly read-only."""

    configured = os.environ.get("CARE4_DATA_ROOT")
    if configured is not None:
        candidate = _validated_data_root(configured)
        if candidate == LEGACY_DATA_ROOT:
            _set_data_root(candidate)
            _assert_repo_path(DATA_ROOT)
            if not DATA_ROOT.is_dir():
                _fail("CARE4-DEMO-ROOT-UNSAFE", "The legacy runtime root is not a directory")
            return "LEGACY_READ_ONLY"
        _select_interview_data_root(allow_create=False)
        return "ISOLATED_MARKER_OWNED"
    if DEFAULT_INTERVIEW_DATA_ROOT.exists():
        _select_interview_data_root(allow_create=False)
        return "ISOLATED_MARKER_OWNED"
    _set_data_root(_validated_data_root(LEGACY_DATA_ROOT))
    _assert_repo_path(DATA_ROOT)
    if not DATA_ROOT.is_dir():
        _fail(
            "CARE4-DEMO-NOT-INSTALLED",
            "No local demo runtime is available; run `care4 demo` once",
        )
    return "LEGACY_READ_ONLY"


def _safe_read(path: Path, *, maximum_bytes: int) -> bytes:
    try:
        relative_path = path.absolute().relative_to(REPOSITORY_ROOT).as_posix()
    except ValueError:
        _fail("CARE4-PATH-OUTSIDE-ROOT", "A required path is outside the repository")
    try:
        return read_bounded_regular_file(
            trusted_root=REPOSITORY_ROOT,
            relative_path=relative_path,
            maximum_bytes=maximum_bytes,
            purpose="Operator input file",
        )
    except SafeFileMissingError:
        _fail("CARE4-PATH-MISSING", f"Required repository path is missing: {_relative(path)}")
    except SafeFileError:
        _fail(
            "CARE4-FILE-UNSAFE",
            f"Required file is unavailable, unsafe, or oversized: {_relative(path)}",
        )


def _private_directory(path: Path) -> None:
    _assert_repo_path(path, allow_missing=True)
    if path.exists():
        metadata = path.lstat()
        if stat.S_ISLNK(metadata.st_mode) or not stat.S_ISDIR(metadata.st_mode):
            _fail("CARE4-DIRECTORY-UNSAFE", f"Unsafe runtime directory: {_relative(path)}")
    else:
        previous = os.umask(0o077)
        try:
            path.mkdir(mode=0o700)
        finally:
            os.umask(previous)
    if os.name != "nt":
        try:
            path.chmod(0o700)
        except OSError:
            _fail(
                "CARE4-DIRECTORY-PERMISSIONS",
                f"Could not restrict runtime directory permissions: {_relative(path)}",
            )


def _ensure_runtime_tree() -> None:
    _private_directory(DATA_ROOT)
    for path in (VAULT_ROOT, EXPORT_ROOT, REPORT_ROOT, TMP_ROOT):
        _private_directory(path)
    database = DATA_ROOT / "db.sqlite3"
    if database.exists():
        _restrict_private_file(database)


def _restrict_private_file(path: Path) -> None:
    _assert_repo_path(path, allow_missing=True)
    try:
        metadata = path.lstat()
    except FileNotFoundError:
        return
    if stat.S_ISLNK(metadata.st_mode) or not stat.S_ISREG(metadata.st_mode):
        _fail("CARE4-FILE-UNSAFE", f"Unsafe runtime file: {_relative(path)}")
    if os.name != "nt":
        try:
            path.chmod(0o600)
        except OSError:
            _fail(
                "CARE4-FILE-PERMISSIONS",
                f"Could not restrict runtime file permissions: {_relative(path)}",
            )


def _write_exclusive_private(path: Path, content: bytes) -> None:
    _assert_repo_path(path, allow_missing=True)
    if path.exists():
        _fail("CARE4-FILE-EXISTS", f"Refusing to overwrite existing {_relative(path)}")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    descriptor: int | None = None
    created = False
    try:
        descriptor = os.open(path, flags, 0o600)
        created = True
        view = memoryview(content)
        while view:
            written = os.write(descriptor, view)
            if written <= 0:
                _fail("CARE4-FILE-WRITE", f"Could not write {_relative(path)}")
            view = view[written:]
        os.fsync(descriptor)
    except Exception:
        if descriptor is not None:
            os.close(descriptor)
            descriptor = None
        if created:
            try:
                path.unlink()
            except OSError:
                pass
        raise
    finally:
        if descriptor is not None:
            os.close(descriptor)
    if os.name != "nt":
        path.chmod(0o600)


def _write_private_temp(content: bytes, *, prefix: str) -> Path:
    _private_directory(TMP_ROOT)
    descriptor, raw_path = tempfile.mkstemp(prefix=prefix, dir=TMP_ROOT)
    path = Path(raw_path)
    try:
        if os.name != "nt":
            os.fchmod(descriptor, 0o600)
        view = memoryview(content)
        while view:
            written = os.write(descriptor, view)
            if written <= 0:
                _fail("CARE4-TEMP-WRITE", "Could not write a private temporary file")
            view = view[written:]
        os.fsync(descriptor)
    except Exception:
        os.close(descriptor)
        try:
            path.unlink()
        except OSError:
            pass
        raise
    os.close(descriptor)
    return path


def parse_env_file(path: Path) -> dict[str, str]:
    """Parse a bounded KEY=VALUE file without shell evaluation or interpolation."""

    if not path.exists():
        return {}
    raw = _safe_read(path, maximum_bytes=MAX_CONFIG_BYTES)
    try:
        text = raw.decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        _fail("CARE4-CONFIG-UTF8", "The local secrets file is not valid UTF-8")
    values: dict[str, str] = {}
    for line_number, source_line in enumerate(text.splitlines(), start=1):
        line = source_line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            _fail("CARE4-CONFIG-SYNTAX", f"Malformed local configuration line {line_number}")
        key, raw_value = line.split("=", 1)
        key = key.strip()
        value = raw_value.strip()
        if CONFIG_KEY.fullmatch(key) is None:
            _fail("CARE4-CONFIG-KEY", f"Invalid local configuration key on line {line_number}")
        if key not in ALLOWED_CONFIG_KEYS:
            _fail("CARE4-CONFIG-UNKNOWN", f"Unsupported local configuration key: {key}")
        if key in values:
            _fail("CARE4-CONFIG-DUPLICATE", f"Duplicate local configuration key: {key}")
        if not value or any(ord(character) < 0x20 for character in value):
            _fail("CARE4-CONFIG-VALUE", f"Invalid local configuration value for {key}")
        values[key] = value
    return values


def _decode_master_material(encoded: str) -> bytes:
    try:
        ascii_value = encoded.encode("ascii", errors="strict")
        decoded = base64.b64decode(ascii_value, altchars=b"-_", validate=True)
    except (UnicodeEncodeError, binascii.Error, ValueError):
        _fail("CARE4-MASTER-KEY-ENCODING", "Master key material is not valid URL-safe base64")
    if len(decoded) != 32:
        _fail("CARE4-MASTER-KEY-LENGTH", "Master key material must decode to exactly 32 bytes")
    return decoded


def _parse_bool(value: str, *, key: str) -> bool:
    normalized = value.casefold()
    if normalized not in BOOL_VALUES:
        _fail("CARE4-CONFIG-BOOLEAN", f"{key} must use an explicit true or false value")
    return normalized in {"1", "true", "yes", "on"}


def _validate_secrets(values: Mapping[str, str]) -> None:
    required = {"DJANGO_SECRET_KEY", "CARE4_MASTER_KEY_V1", "CARE4_OPERATIONAL_MODE"}
    missing = sorted(required - set(values))
    if missing:
        _fail(
            "CARE4-CONFIG-MISSING",
            f"Local secrets file is missing required key(s): {', '.join(missing)}",
        )
    if len(values["DJANGO_SECRET_KEY"]) < 50:
        _fail("CARE4-DJANGO-SECRET-LENGTH", "The Django secret is structurally too short")
    _decode_master_material(values["CARE4_MASTER_KEY_V1"])
    mode = values["CARE4_OPERATIONAL_MODE"].upper()
    if mode not in ALLOWED_MODES:
        _fail(
            "CARE4-MODE-UNSUPPORTED",
            f"Operational mode {mode!r} is unsupported; use DEMO, TRAINING, or SHADOW",
        )
    for key in (
        "CARE4_DEBUG",
        "CARE4_ROUTINE_RECORDING_ENABLED",
        "CARE4_SAMPLE_VOICE_REVIEW_ENABLED",
        "CARE4_ALLOW_UNSAFE_BIND",
    ):
        if key in values:
            _parse_bool(values[key], key=key)


def _serialize_secrets(values: Mapping[str, str]) -> bytes:
    preferred_order = (
        "DJANGO_SECRET_KEY",
        "CARE4_MASTER_KEY_V1",
        "CARE4_OPERATIONAL_MODE",
        "CARE4_DEBUG",
        "CARE4_ROUTINE_RECORDING_ENABLED",
        "CARE4_ALLOW_UNSAFE_BIND",
        "CARE4_BUILD_ID",
    )
    ordered = [key for key in preferred_order if key in values]
    ordered.extend(sorted(set(values) - set(ordered)))
    return ("".join(f"{key}={values[key]}\n" for key in ordered)).encode("utf-8")


def _runtime_state_needs_existing_key() -> bool:
    database = DATA_ROOT / "db.sqlite3"
    if database.exists():
        _assert_repo_path(database)
        if database.is_file() and database.stat().st_size:
            try:
                flags = os.O_RDONLY
                if hasattr(os, "O_NOFOLLOW"):
                    flags |= os.O_NOFOLLOW
                descriptor = os.open(database, flags)
                try:
                    header = os.read(descriptor, 16)
                finally:
                    os.close(descriptor)
                if header != b"SQLite format 3\x00":
                    return True
                connection = sqlite3.connect(
                    f"{database.as_uri()}?mode=ro",
                    uri=True,
                    timeout=2,
                )
                try:
                    tables = {
                        row[0]
                        for row in connection.execute(
                            "SELECT name FROM sqlite_master WHERE type = 'table'"
                        )
                    }
                    key_bound_tables = (
                        (
                            "organizations_organizationdatakey",
                            "SELECT COUNT(*) FROM organizations_organizationdatakey",
                        ),
                        (
                            "organizations_organizationsigningkey",
                            "SELECT COUNT(*) FROM organizations_organizationsigningkey",
                        ),
                        (
                            "governance_vaultrecord",
                            "SELECT COUNT(*) FROM governance_vaultrecord",
                        ),
                    )
                    for table, query in key_bound_tables:
                        if table not in tables:
                            continue
                        count = connection.execute(query).fetchone()
                        if count and int(count[0]) > 0:
                            return True
                finally:
                    connection.close()
            except (OSError, sqlite3.DatabaseError, ValueError):
                return True
    for directory in (VAULT_ROOT, EXPORT_ROOT):
        if not directory.exists():
            continue
        _assert_repo_path(directory)
        if not directory.is_dir():
            return True
        try:
            if next(directory.iterdir(), None) is not None:
                return True
        except OSError:
            return True
    return False


def _load_or_create_secrets() -> dict[str, str]:
    if MASTER_REWRAP_PENDING_PATH.exists():
        _fail(
            "CARE4-REWRAP-PENDING",
            "A master-key rewrap is pending; resume `rewrap-tenant-keys` with the "
            "same exact old and new key material before bootstrap",
        )
    if SECRETS_PATH.exists():
        values = parse_env_file(SECRETS_PATH)
        _validate_secrets(values)
        if os.name != "nt":
            SECRETS_PATH.chmod(0o600)
        print("PASS local secrets preserved")
        return values
    if _runtime_state_needs_existing_key():
        _fail(
            "CARE4-MASTER-KEY-RECOVERY",
            "Runtime data exists but secrets.env is missing; key recovery is required and "
            "bootstrap will not generate a replacement",
        )
    values = {
        "DJANGO_SECRET_KEY": secrets.token_urlsafe(64),
        "CARE4_MASTER_KEY_V1": base64.urlsafe_b64encode(secrets.token_bytes(32)).decode("ascii"),
        "CARE4_OPERATIONAL_MODE": "DEMO",
        "CARE4_DEBUG": "true",
        "CARE4_ROUTINE_RECORDING_ENABLED": "false",
        "CARE4_ALLOW_UNSAFE_BIND": "false",
    }
    _write_exclusive_private(SECRETS_PATH, _serialize_secrets(values))
    print("PASS local secrets generated without displaying secret material")
    return values


def _load_secrets(*, required: bool, allow_rewrap_pending: bool = False) -> dict[str, str]:
    if MASTER_REWRAP_PENDING_PATH.exists() and not allow_rewrap_pending:
        _fail(
            "CARE4-REWRAP-PENDING",
            "A master-key rewrap is pending; normal operation is blocked until the "
            "rewrap command is resumed with the same exact key material",
        )
    if not SECRETS_PATH.exists():
        if required:
            _fail(
                "CARE4-CONFIG-MISSING",
                "Local secrets are missing; run `python scripts/care4.py bootstrap`",
            )
        return {}
    values = parse_env_file(SECRETS_PATH)
    _validate_secrets(values)
    return values


def _read_lock() -> dict[str, tuple[str, str]]:
    try:
        text = _safe_read(LOCK_PATH, maximum_bytes=MAX_LOCK_BYTES).decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        _fail("CARE4-LOCK-UTF8", "requirements.lock.txt is not valid UTF-8")
    locked: dict[str, tuple[str, str]] = {}
    for line_number, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        match = LOCK_ENTRY.fullmatch(line)
        if match is None:
            _fail(
                "CARE4-LOCK-ENTRY",
                f"requirements.lock.txt line {line_number} is not an exact name==version pin",
            )
        display_name, version = match.groups()
        normalized = re.sub(r"[-_.]+", "-", display_name).casefold()
        if normalized in locked:
            _fail("CARE4-LOCK-DUPLICATE", f"Duplicate locked package: {display_name}")
        locked[normalized] = (display_name, version)
    if not locked:
        _fail("CARE4-LOCK-EMPTY", "requirements.lock.txt has no exact package pins")
    if APPROVED_INDEX not in text:
        _fail("CARE4-LOCK-SOURCE", "requirements.lock.txt omits the approved PyPI index")
    return locked


def _python_version(command: Sequence[str]) -> tuple[int, int, int] | None:
    probe = (
        "import json,sys;"
        "print(json.dumps([sys.version_info.major,sys.version_info.minor,sys.version_info.micro]))"
    )
    try:
        result = _execute([*command, "-c", probe], timeout=15)
        if result.returncode != 0:
            return None
        parsed = json.loads(result.stdout.decode("utf-8"))
        if (
            not isinstance(parsed, list)
            or len(parsed) != 3
            or any(not isinstance(item, int) for item in parsed)
        ):
            return None
        return parsed[0], parsed[1], parsed[2]
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None


def _version_supported(version: tuple[int, int, int]) -> bool:
    return is_supported_python(version)


def _locate_bootstrap_python() -> list[str]:
    launcher = shutil.which("py") if os.name == "nt" else None
    candidates: list[list[str]] = []
    for command in python_candidate_commands(
        current_executable=sys.executable,
        windows_launcher=launcher,
    ):
        executable = command[0]
        if executable == sys.executable or (launcher is not None and executable == launcher):
            resolved = executable
        else:
            found = shutil.which(executable)
            if found is None:
                continue
            resolved = found
        candidate = [resolved, *command[1:]]
        if candidate not in candidates:
            candidates.append(candidate)
    for candidate in candidates:
        version = _python_version(candidate)
        if version is not None and _version_supported(version):
            return candidate
    _fail(
        "CARE4-PYTHON-UNSUPPORTED",
        "Care4 requires a compatible Python interpreter in the range "
        f"{RUNTIME_SUPPORT_POLICY.range_label}",
    )


def _python_minor_execution_available(major: int, minor: int) -> bool:
    """Probe only local interpreter commands for one reviewed minor version."""

    if sys.version_info[:2] == (major, minor):
        return True
    candidates: list[list[str]] = []
    named = shutil.which(f"python{major}.{minor}")
    if named is not None:
        candidates.append([named])
    if os.name == "nt":
        launcher = shutil.which("py")
        if launcher is not None:
            candidates.append([launcher, f"-{major}.{minor}"])
    return any(
        version is not None and version[:2] == (major, minor)
        for version in (_python_version(candidate) for candidate in candidates)
    )


def _venv_python() -> Path:
    if os.name == "nt":
        return VENV_ROOT / "Scripts" / "python.exe"
    return VENV_ROOT / "bin" / "python"


def _ensure_venv(bootstrap_python: Sequence[str]) -> Path:
    runtime_python = _venv_python()
    if VENV_ROOT.exists():
        _assert_repo_path(VENV_ROOT)
        if not VENV_ROOT.is_dir():
            _fail("CARE4-VENV-TYPE", ".venv exists but is not a directory")
        marker = VENV_ROOT / "pyvenv.cfg"
        if not marker.exists() or not runtime_python.exists():
            _fail(
                "CARE4-VENV-PARTIAL",
                "The existing .venv is incomplete; preserve evidence, remove only that known "
                "partial environment, and rerun bootstrap",
            )
        _assert_repo_path(marker)
        version = _python_version([str(runtime_python)])
        if version is None or not _version_supported(version):
            _fail("CARE4-VENV-UNSUPPORTED", "The existing .venv uses an unsupported Python")
        print(f"PASS existing virtual environment uses Python {'.'.join(map(str, version))}")
        return runtime_python
    environment = _base_process_environment(offline=True)
    result = _execute(
        [*bootstrap_python, "-m", "venv", str(VENV_ROOT)],
        env=environment,
        timeout=180,
    )
    if result.returncode != 0:
        _fail(
            "CARE4-VENV-CREATE",
            "Virtual-environment creation failed; an incomplete .venv may require reviewed removal",
        )
    version = _python_version([str(runtime_python)])
    if version is None or not _version_supported(version):
        _fail("CARE4-VENV-CREATE", "The new virtual environment is not usable")
    print(f"PASS virtual environment created with Python {'.'.join(map(str, version))}")
    return runtime_python


def _base_process_environment(*, offline: bool) -> dict[str, str]:
    environment = {
        name: value
        for name, value in os.environ.items()
        if name.upper() in SAFE_INHERITED_ENVIRONMENT
    }
    environment["PYTHONNOUSERSITE"] = "1"
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    environment["TMPDIR"] = str(TMP_ROOT)
    environment["TEMP"] = str(TMP_ROOT)
    environment["TMP"] = str(TMP_ROOT)
    environment["PYTHONPYCACHEPREFIX"] = str(TMP_ROOT / "pycache")
    environment["PIP_DISABLE_PIP_VERSION_CHECK"] = "1"
    environment["PIP_NO_INPUT"] = "1"
    environment["PIP_NO_CACHE_DIR"] = "1"
    if offline:
        environment["PIP_NO_INDEX"] = "1"
        environment["CARE4_NETWORK_DISABLED"] = "1"
    else:
        environment.pop("PIP_NO_INDEX", None)
        environment["PIP_INDEX_URL"] = APPROVED_INDEX
        environment.pop("PIP_EXTRA_INDEX_URL", None)
    return environment


def _runtime_environment(
    values: Mapping[str, str],
    *,
    settings_module: str = "care4.settings.development",
    extra: Mapping[str, str] | None = None,
) -> dict[str, str]:
    environment = _base_process_environment(offline=True)
    environment.update(values)
    environment["CARE4_DATA_ROOT"] = str(DATA_ROOT)
    environment["DJANGO_SETTINGS_MODULE"] = settings_module
    if extra:
        environment.update(extra)
    return environment


def _execute(
    command: Sequence[str],
    *,
    env: Mapping[str, str] | None = None,
    cwd: Path = REPOSITORY_ROOT,
    timeout: int = COMMAND_TIMEOUT_SECONDS,
) -> ProcessResult:
    started = time.monotonic()
    try:
        completed = subprocess.run(  # nosec B603
            list(command),
            cwd=cwd,
            env=dict(env) if env is not None else _base_process_environment(offline=True),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            check=False,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        stdout = exc.stdout if isinstance(exc.stdout, bytes) else b""
        stderr = exc.stderr if isinstance(exc.stderr, bytes) else b""
        return ProcessResult(
            returncode=124,
            stdout=stdout,
            stderr=stderr,
            duration_seconds=time.monotonic() - started,
            timed_out=True,
        )
    return ProcessResult(
        returncode=completed.returncode,
        stdout=completed.stdout,
        stderr=completed.stderr,
        duration_seconds=time.monotonic() - started,
    )


def _execute_with_graceful_timeout(
    command: Sequence[str],
    *,
    env: Mapping[str, str],
    timeout: float,
) -> ProcessResult:
    """Give the shard coordinator time to terminate its private worker groups."""

    started = time.monotonic()
    try:
        process = subprocess.Popen(  # noqa: S603  # nosec B603
            list(command),
            cwd=REPOSITORY_ROOT,
            env=dict(env),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=(
                int(getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)) if os.name == "nt" else 0
            ),
            start_new_session=False,
        )
    except OSError:
        return ProcessResult(1, b"", b"", time.monotonic() - started)
    try:
        stdout, stderr = process.communicate(timeout=timeout)
        return ProcessResult(
            process.returncode,
            stdout,
            stderr,
            time.monotonic() - started,
        )
    except subprocess.TimeoutExpired:
        if process.poll() is None:
            try:
                if os.name == "nt" and hasattr(signal, "CTRL_BREAK_EVENT"):
                    process.send_signal(signal.CTRL_BREAK_EVENT)
                else:
                    process.send_signal(signal.SIGTERM)
            except OSError:
                pass
        try:
            stdout, stderr = process.communicate(timeout=GRACEFUL_VERIFY_STOP_SECONDS)
        except subprocess.TimeoutExpired as exc:
            if process.poll() is None:
                try:
                    process.kill()
                except OSError:
                    pass
            try:
                stdout, stderr = process.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                stdout = exc.stdout if isinstance(exc.stdout, bytes) else b""
                stderr = exc.stderr if isinstance(exc.stderr, bytes) else b""
        return ProcessResult(
            124,
            stdout,
            stderr,
            time.monotonic() - started,
            timed_out=True,
        )


def _execute_interactive(command: Sequence[str], *, env: Mapping[str, str]) -> int:
    """Run the long-lived local server with its terminal attached."""

    completed = subprocess.run(  # nosec B603
        list(command),
        cwd=REPOSITORY_ROOT,
        env=dict(env),
        check=False,
    )
    return completed.returncode


def _dependencies_ready(runtime_python: Path, locked: Mapping[str, tuple[str, str]]) -> bool:
    expected = {name: version for name, version in (item for item in locked.values())}
    probe = (
        "import importlib.metadata as m,json,sys;"
        "expected=json.loads(sys.argv[1]);"
        "actual={};"
        "\nfor name in expected:\n"
        " try: actual[name]=m.version(name)\n"
        " except m.PackageNotFoundError: actual[name]=None\n"
        "print(json.dumps(actual,sort_keys=True));"
        "sys.exit(0 if actual==expected else 1)"
    )
    result = _execute(
        [str(runtime_python), "-c", probe, json.dumps(expected, sort_keys=True)],
        env=_base_process_environment(offline=True),
        timeout=60,
    )
    return result.returncode == 0


def _install_locked_dependencies(
    runtime_python: Path, locked: Mapping[str, tuple[str, str]]
) -> None:
    if _dependencies_ready(runtime_python, locked):
        print(f"PASS {len(locked)} exact locked dependencies already available")
        return
    print("Installing the approved exact lock from PyPI; no package cache is used.")
    command = [
        str(runtime_python),
        "-m",
        "pip",
        "--isolated",
        "install",
        "--no-cache-dir",
        "--disable-pip-version-check",
        "--no-input",
        "--index-url",
        APPROVED_INDEX,
        "--requirement",
        str(LOCK_PATH),
    ]
    result = _execute(command, env=_base_process_environment(offline=False), timeout=900)
    if result.returncode != 0:
        _fail(
            "CARE4-DEPENDENCY-INSTALL",
            "The bounded approved dependency installation failed; "
            "no runtime network fallback exists",
        )
    if not _dependencies_ready(runtime_python, locked):
        _fail(
            "CARE4-DEPENDENCY-MISMATCH",
            "Installed package metadata does not match requirements.lock.txt",
        )
    print(f"PASS installed {len(locked)} exact locked dependencies")


def _check_installed_licenses(runtime_python: Path, values: Mapping[str, str]) -> None:
    result = _execute(
        [str(runtime_python), str(REPOSITORY_ROOT / "scripts" / "check_licenses.py")],
        env=_runtime_environment(values),
        timeout=180,
    )
    if result.returncode != 0:
        _fail(
            "CARE4-LICENSE-CHECK",
            "Installed dependency metadata or the committed license ledger failed review",
        )
    print("PASS installed dependency metadata matches the reviewed license ledger")


def _safe_output(raw: bytes, *, limit: int = MAX_CAPTURE_SUMMARY_BYTES) -> str:
    """Return bounded operator output with high-risk assignment values redacted."""

    decoded = raw[: limit * 4].decode("utf-8", errors="replace")
    if "Traceback (most recent call last):" in decoded:
        exception_classes = re.findall(
            r"(?m)^([A-Za-z_][A-Za-z0-9_.]*(?:Error|Exception)):", decoded
        )
        suffix = f" ({exception_classes[-1]})" if exception_classes else ""
        return (
            f"Command failed safely{suffix}; traceback and message text were withheld "
            "by privacy policy."
        )
    decoded = "".join(
        character if character in "\n\t" or ord(character) >= 0x20 else "\ufffd"
        for character in decoded
    )
    sensitive_label = r"(password|passphrase|secret|master[_ -]?key|token)"
    decoded = re.sub(
        rf"(?i)\b{sensitive_label}\s*=\s*[^\s]+",
        r"\1=<redacted>",
        decoded,
    )
    decoded = re.sub(
        rf"(?im)^\s*{sensitive_label}\s*:\s*\S+\s*$",
        r"\1: <redacted>",
        decoded,
    )
    decoded = re.sub(
        r"(?im)^\s*authorization\s*:\s*.+$",
        "authorization: <redacted>",
        decoded,
    )
    if len(decoded) > limit:
        decoded = f"{decoded[:limit]}\n[output truncated]"
    return decoded.strip()


def _echo_process_result(result: ProcessResult) -> None:
    stdout = _safe_output(result.stdout)
    stderr = _safe_output(result.stderr)
    if stdout:
        print(stdout)
    if stderr:
        print(stderr, file=sys.stderr)


def _invoke_management(
    command_name: str,
    arguments: Sequence[str] = (),
    *,
    extra_environment: Mapping[str, str] | None = None,
    suppress_output: bool = False,
    timeout: int = COMMAND_TIMEOUT_SECONDS,
    allow_rewrap_pending: bool = False,
    settings_module: str = "care4.settings.development",
) -> int:
    values = _load_secrets(
        required=True,
        allow_rewrap_pending=allow_rewrap_pending,
    )
    runtime_python = _require_runtime_python()
    environment = _runtime_environment(
        values,
        settings_module=settings_module,
        extra=extra_environment,
    )
    result = _execute(
        [str(runtime_python), str(MANAGE_PATH), command_name, *arguments],
        env=environment,
        timeout=timeout,
    )
    if not suppress_output:
        _echo_process_result(result)
    if result.timed_out:
        print(f"FAIL {command_name} timed out", file=sys.stderr)
        return 124
    return result.returncode


def _require_runtime_python() -> Path:
    runtime_python = _venv_python()
    marker = VENV_ROOT / "pyvenv.cfg"
    if not VENV_ROOT.exists():
        _fail("CARE4-VENV-MISSING", "The local virtual environment is missing; run bootstrap")
    _assert_repo_path(VENV_ROOT)
    if not marker.exists() or not runtime_python.exists():
        _fail(
            "CARE4-VENV-PARTIAL",
            "The local virtual environment is incomplete; preserve it for review before repair",
        )
    _assert_repo_path(marker)
    version = _python_version([str(runtime_python)])
    if version is None or not _version_supported(version):
        _fail(
            "CARE4-VENV-UNSUPPORTED", "The local virtual environment is incomplete or unsupported"
        )
    return runtime_python


def _validate_credentials_file() -> None:
    content = _safe_read(CREDENTIALS_PATH, maximum_bytes=MAX_CREDENTIAL_BYTES)
    if not content.strip():
        _fail("CARE4-CREDENTIALS-EMPTY", "Bootstrap credential file is empty")
    if os.name != "nt":
        CREDENTIALS_PATH.chmod(0o600)


def command_bootstrap(_arguments: argparse.Namespace) -> int:
    _assert_repo_path(REPOSITORY_ROOT / "AGENTS.md")
    _assert_repo_path(MANAGE_PATH)
    _assert_repo_path(LOCK_PATH)
    locked = _read_lock()
    _ensure_runtime_tree()
    bootstrap_python = _locate_bootstrap_python()
    runtime_python = _ensure_venv(bootstrap_python)
    _install_locked_dependencies(runtime_python, locked)
    values = _load_or_create_secrets()
    _check_installed_licenses(runtime_python, values)
    environment = _runtime_environment(values)
    migration = _execute(
        [str(runtime_python), str(MANAGE_PATH), "migrate", "--noinput"],
        env=environment,
        timeout=300,
    )
    _echo_process_result(migration)
    if migration.returncode != 0:
        _fail("CARE4-MIGRATION", "Database migration failed; demonstration data was not seeded")
    _restrict_private_file(DATA_ROOT / "db.sqlite3")
    seeded = _execute(
        [str(runtime_python), str(MANAGE_PATH), "seed_demo"],
        env=environment,
        timeout=300,
    )
    _echo_process_result(seeded)
    if seeded.returncode != 0:
        _fail("CARE4-DEMO-SEED", "Synthetic demonstration seeding failed")
    credentials_existed = CREDENTIALS_PATH.exists()
    administrative = _execute(
        [
            str(runtime_python),
            str(MANAGE_PATH),
            "bootstrap_admin",
            "--credentials-file",
            str(CREDENTIALS_PATH),
        ],
        env=environment,
        timeout=120,
    )
    if administrative.returncode != 0:
        _fail(
            "CARE4-ADMIN-BOOTSTRAP",
            "Local administrative account creation failed; secret command output was suppressed",
        )
    _validate_credentials_file()
    if credentials_existed:
        print("PASS existing bootstrap credentials and administrator preserved")
    else:
        print(
            "PASS local administrative account created; credentials were written to "
            f"{_relative(CREDENTIALS_PATH)} and were not printed"
        )
        membership_seed = _execute(
            [str(runtime_python), str(MANAGE_PATH), "seed_demo"],
            env=environment,
            timeout=300,
        )
        _echo_process_result(membership_seed)
        if membership_seed.returncode != 0:
            _fail(
                "CARE4-DEMO-SEED",
                "Administrative tenant membership reconciliation failed",
            )
    print("Running final local diagnostics.")
    result = _execute(
        [str(runtime_python), str(SCRIPT_PATH), "doctor"],
        env=environment,
        timeout=180,
    )
    _echo_process_result(result)
    return result.returncode


def _in_runtime_venv() -> bool:
    try:
        return Path(sys.prefix).absolute() == VENV_ROOT
    except OSError:
        return False


def command_doctor(_arguments: argparse.Namespace) -> int:
    try:
        values = _load_secrets(required=False)
    except OperatorError as exc:
        print(f"FAIL configuration: {exc}", file=sys.stderr)
        print("UNAVAILABLE external_models: Hosted model services are disabled")
        print(
            "UNAVAILABLE local_synthetic_speech_runtime_support: "
            "Browser/device support cannot be tested; visible text remains the fallback"
        )
        print("UNAVAILABLE exact_voice_cloning: Prohibited by canonical policy")
        print("UNAVAILABLE remote_text_to_speech: Prohibited by canonical policy")
        print(
            "UNAVAILABLE care_recipient_raw_audio_playback_to_candidate: "
            "Prohibited by canonical policy"
        )
        print("UNAVAILABLE generated_voice_export: Prohibited by canonical policy")
        print(
            "UNAVAILABLE candidate_audio_capture: Candidate recording and transfer are prohibited"
        )
        print("UNAVAILABLE candidate_voice_analysis: Prohibited by canonical policy")
        print("UNAVAILABLE candidate_media_analysis: Candidate audio/video analysis is absent")
        return 1
    if not _in_runtime_venv():
        runtime_python = _require_runtime_python()
        result = _execute(
            [str(runtime_python), str(SCRIPT_PATH), "doctor"],
            env=_runtime_environment(values),
            timeout=180,
        )
        _echo_process_result(result)
        return result.returncode
    os.environ.update(_runtime_environment(values))
    _prepare_repository_imports()
    try:
        import django

        django.setup()
        from care4.diagnostics import doctor_report

        report = doctor_report()
    except Exception as exc:
        print(
            f"FAIL configuration: diagnostics unavailable ({type(exc).__name__})",
            file=sys.stderr,
        )
        return 1
    checks = report.get("checks")
    if not isinstance(checks, list):
        print("FAIL diagnostics: invalid diagnostic response", file=sys.stderr)
        return 1
    for item in checks:
        if not isinstance(item, dict):
            continue
        status = str(item.get("status", "FAIL"))
        code = str(item.get("code", "unknown"))
        detail = str(item.get("detail", "No detail"))
        print(f"{status} {code}: {detail[:240]}")
    return 1 if report.get("overall") == "FAIL" else 0


def _loopback_host(host: str) -> bool:
    if host.casefold() == "localhost":
        return True
    candidate = host[1:-1] if host.startswith("[") and host.endswith("]") else host
    try:
        return ipaddress.ip_address(candidate).is_loopback
    except ValueError:
        return False


def command_run(arguments: argparse.Namespace) -> int:
    values = _load_secrets(required=True)
    host = str(arguments.host)
    port = int(arguments.port)
    loopback = _loopback_host(host)
    if not loopback:
        configured = _parse_bool(
            values.get("CARE4_ALLOW_UNSAFE_BIND", "false"),
            key="CARE4_ALLOW_UNSAFE_BIND",
        )
        if not configured or not arguments.allow_unsafe_host:
            _fail(
                "CARE4-HOST-REFUSED",
                "Non-loopback binding is refused; it requires both the reviewed configuration "
                "gate and --allow-unsafe-host",
            )
        try:
            ipaddress.ip_address(host)
        except ValueError:
            _fail("CARE4-HOST-INVALID", "Host binding must be an explicit IP address")
        print("WARNING non-loopback binding exposes this local pilot beyond localhost")
    runtime_python = _require_runtime_python()
    mode = values["CARE4_OPERATIONAL_MODE"].upper()
    shown_host = f"[{host}]" if ":" in host and not host.startswith("[") else host
    bind_host = shown_host
    print(f"Care4 operational mode: {mode}")
    print(f"Local URL: http://{shown_host}:{port}/")
    print("Stop the server with Ctrl-C.")
    return _execute_interactive(
        [
            str(runtime_python),
            str(MANAGE_PATH),
            "runserver",
            f"{bind_host}:{port}",
            "--noreload",
        ],
        env=_runtime_environment(
            values,
            extra={
                "CARE4_LOOPBACK_PORT": str(port),
                "CARE4_VOICE_MODEL_TRIAL": (
                    "1" if loopback and os.environ.get("CARE4_VOICE_MODEL_TRIAL") == "1" else "0"
                ),
            },
        ),
    )


def _private_nonempty_file_ready(path: Path) -> bool:
    try:
        metadata = path.lstat()
    except OSError:
        return False
    if stat.S_ISLNK(metadata.st_mode) or not stat.S_ISREG(metadata.st_mode):
        return False
    if metadata.st_size <= 0:
        return False
    return os.name == "nt" or stat.S_IMODE(metadata.st_mode) & 0o077 == 0


def _private_directory_ready(path: Path) -> bool:
    try:
        metadata = path.lstat()
    except OSError:
        return False
    if stat.S_ISLNK(metadata.st_mode) or not stat.S_ISDIR(metadata.st_mode):
        return False
    return os.name == "nt" or stat.S_IMODE(metadata.st_mode) & 0o077 == 0


def _demo_installation_needs_bootstrap() -> bool:
    """Check installation metadata without changing the selected runtime."""

    try:
        runtime_python = _require_runtime_python()
        locked = _read_lock()
        if not _dependencies_ready(runtime_python, locked):
            return True
        values = _load_secrets(required=True)
        if values["CARE4_OPERATIONAL_MODE"].upper() != "DEMO":
            return True
        database = DATA_ROOT / "db.sqlite3"
        if not _private_nonempty_file_ready(database):
            return True
        if not _private_nonempty_file_ready(CREDENTIALS_PATH):
            return True
        migration = _execute(
            [str(runtime_python), str(MANAGE_PATH), "migrate", "--check"],
            env=_runtime_environment(values),
            timeout=120,
        )
        return migration.returncode != 0
    except OperatorError:
        return True


def _demo_configuration_checks(values: Mapping[str, str]) -> list[tuple[str, bool, str]]:
    mode = values["CARE4_OPERATIONAL_MODE"].upper()
    debug_enabled = _parse_bool(values.get("CARE4_DEBUG", "false"), key="CARE4_DEBUG")
    recording_disabled = not _parse_bool(
        values.get("CARE4_ROUTINE_RECORDING_ENABLED", "false"),
        key="CARE4_ROUTINE_RECORDING_ENABLED",
    )
    unsafe_bind_disabled = not _parse_bool(
        values.get("CARE4_ALLOW_UNSAFE_BIND", "false"),
        key="CARE4_ALLOW_UNSAFE_BIND",
    )
    return [
        ("operational_mode", mode == "DEMO", "DEMO mode is required"),
        (
            "data_root_permissions",
            _private_directory_ready(DATA_ROOT),
            "The selected repository-local data root must be owner-only",
        ),
        (
            "database_permissions",
            _private_nonempty_file_ready(DATA_ROOT / "db.sqlite3"),
            "The local synthetic database must be non-empty and owner-only",
        ),
        (
            "local_static_files",
            debug_enabled,
            "The local demo needs development static-file serving enabled",
        ),
        (
            "routine_recording_default",
            recording_disabled,
            "Routine recording must remain disabled for the interview default",
        ),
        (
            "loopback_policy",
            unsafe_bind_disabled,
            "Unsafe network binding must remain disabled",
        ),
        (
            "bootstrap_credentials",
            _private_nonempty_file_ready(CREDENTIALS_PATH),
            "A non-empty owner-only local sign-in credential file is required",
        ),
    ]


def _release_evidence_status(
    runtime_python: Path,
    values: Mapping[str, str],
) -> tuple[str, str, bool]:
    """Return bounded aggregate-evidence status without mutating source or runtime state."""

    try:
        VERIFICATION_REPORT_PATH.lstat()
    except FileNotFoundError:
        return (
            "UNAVAILABLE",
            "No aggregate verification report exists yet; run `care4 verify` before release",
            True,
        )
    except OSError:
        return (
            "UNAVAILABLE",
            "The aggregate verification report cannot be inspected safely",
            True,
        )

    try:
        raw = _safe_read(
            VERIFICATION_REPORT_PATH,
            maximum_bytes=MAX_VERIFICATION_REPORT_BYTES,
        )
        parsed = json.loads(
            raw.decode("utf-8", errors="strict"), object_pairs_hook=_strict_safe_metrics_object
        )
        if not isinstance(parsed, dict):
            raise ValueError("verification report is not an object")
        _validate_verification_report(parsed)
    except (OperatorError, UnicodeDecodeError, json.JSONDecodeError, ValueError):
        return (
            "UNAVAILABLE",
            "The aggregate verification report is malformed, unsafe, or schema-invalid",
            True,
        )

    if parsed.get("overall_result") != "PASS":
        return (
            "FAIL",
            "The latest aggregate verification report does not record PASS",
            True,
        )

    freshness = _execute(
        [str(runtime_python), "scripts/update_build_manifest.py", "--check"],
        env=_runtime_environment(values),
        timeout=120,
    )
    if freshness.returncode != 0 or freshness.timed_out:
        return (
            "FAIL",
            "The aggregate report or build manifest is stale relative to the current source",
            True,
        )
    return (
        "PASS",
        "Current aggregate PASS and matching non-writing build-manifest check",
        False,
    )


def command_demo_ready(arguments: argparse.Namespace) -> int:
    """Run a fast, non-mutating readiness check for the selected local demo."""

    focused_interview = bool(getattr(arguments, "focused_interview", False))
    root_class = _select_demo_ready_data_root()
    values = _load_secrets(required=True)
    runtime_python = _require_runtime_python()
    if not _in_runtime_venv():
        readiness_command = "interview-demo-ready" if focused_interview else "demo-ready"
        result = _execute(
            [str(runtime_python), str(SCRIPT_PATH), readiness_command],
            env=_runtime_environment(values),
            timeout=180,
        )
        _echo_process_result(result)
        return result.returncode

    if root_class == "LEGACY_READ_ONLY":
        print(
            "NOTE data_root_scope: Legacy .care4 is being inspected read-only; "
            "the demo launcher never mutates this ambiguous root"
        )
    else:
        print("PASS data_root_scope: Marker-owned isolated interview runtime")

    checks = _demo_configuration_checks(values)
    locked = _read_lock()
    checks.append(
        (
            "locked_dependencies",
            _dependencies_ready(runtime_python, locked),
            "The repository-local environment must match the exact dependency lock",
        )
    )
    os.environ.update(_runtime_environment(values))
    _prepare_repository_imports()
    try:
        import django

        django.setup()
        from apps.core.presenter import demo_readiness_report
        from care4.diagnostics import doctor_report

        diagnostics = doctor_report()
        readiness = demo_readiness_report()
    except Exception as exc:
        print(
            f"FAIL application_readiness: Local checks unavailable ({type(exc).__name__})",
            file=sys.stderr,
        )
        return 1

    evidence_status, evidence_detail, evidence_failure = _release_evidence_status(
        runtime_python,
        values,
    )

    for code, passed, failure_detail in checks:
        print(f"{'PASS' if passed else 'FAIL'} {code}: {failure_detail if not passed else 'Ready'}")
    diagnostic_failure = diagnostics.get("overall") == "FAIL"
    diagnostic_detail = (
        "One or more required local checks failed"
        if diagnostic_failure
        else "Required local checks passed"
    )
    print(f"{'FAIL' if diagnostic_failure else 'PASS'} local_diagnostics: {diagnostic_detail}")
    required_readiness_failure = False
    for code in sorted(readiness):
        item = readiness[code]
        status = str(item.get("status", "UNAVAILABLE"))
        detail = str(item.get("detail", "Readiness detail unavailable"))[:240]
        print(f"{status} {code}: {detail}")
        if code != "optional_speech" and status != "PASS":
            required_readiness_failure = True
    if shutil.which("node") is None:
        print(
            "UNAVAILABLE node_browser_verifier: Node.js is absent; this fast preflight "
            "does not claim browser behavioral verification"
        )
    else:
        print("PASS node_browser_verifier: Node.js is available for the full verifier")
    print(f"{evidence_status} release_evidence: {evidence_detail}")
    failed = any(not passed for _code, passed, _detail in checks)
    failed = failed or diagnostic_failure or required_readiness_failure
    if focused_interview:
        print(
            "NOTE interview_scope: Aggregate release verification is explicitly deferred; "
            "this gate claims only a local synthetic interview demonstration"
        )
    else:
        failed = failed or evidence_failure
    readiness_detail = (
        "Resolve the reported local prerequisite before presenting"
        if failed
        else "Synthetic interview journey is ready"
    )
    readiness_name = "interview_demo_ready" if focused_interview else "demo_ready"
    print(f"{'FAIL' if failed else 'PASS'} {readiness_name}: {readiness_detail}")
    return 1 if failed else 0


def _demo_freeze_checkpoint_path() -> Path:
    return REPORT_ROOT / "demo-freeze-checkpoint.json"


def _read_demo_freeze_source_file(path: Path) -> bytes:
    """Read one allowlisted source file without following links or accepting binary data."""

    try:
        relative = path.relative_to(REPOSITORY_ROOT)
        before = path.lstat()
        content = read_bounded_regular_file(
            trusted_root=REPOSITORY_ROOT,
            relative_path=relative,
            maximum_bytes=MAX_DEMO_FREEZE_SOURCE_FILE_BYTES,
            purpose="Demo freeze source file",
            allow_empty=True,
        )
        after = path.lstat()
    except (OSError, SafeFileError, ValueError):
        _fail(
            "CARE4-DEMO-FREEZE-SOURCE",
            f"An allowlisted source file is unavailable or unsafe: {_relative(path)}",
        )
    identity_before = (
        before.st_dev,
        before.st_ino,
        stat.S_IFMT(before.st_mode),
        before.st_size,
        before.st_mtime_ns,
        before.st_ctime_ns,
    )
    identity_after = (
        after.st_dev,
        after.st_ino,
        stat.S_IFMT(after.st_mode),
        after.st_size,
        after.st_mtime_ns,
        after.st_ctime_ns,
    )
    if not stat.S_ISREG(after.st_mode) or identity_before != identity_after:
        _fail(
            "CARE4-DEMO-FREEZE-SOURCE",
            f"An allowlisted source file changed while it was read: {_relative(path)}",
        )
    if b"\x00" in content:
        _fail(
            "CARE4-DEMO-FREEZE-SOURCE",
            f"An allowlisted source file is not plain text: {_relative(path)}",
        )
    try:
        content.decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        _fail(
            "CARE4-DEMO-FREEZE-SOURCE",
            f"An allowlisted source file is not valid UTF-8: {_relative(path)}",
        )
    return content


def _demo_freeze_source_members() -> tuple[tuple[str, bytes], ...]:
    """Return the bounded positive allowlist used by the interview freeze checkpoint."""

    candidates: list[Path] = []
    inspected_entries = 0
    for filename in sorted(DEMO_FREEZE_SOURCE_ROOT_FILES):
        candidate = REPOSITORY_ROOT / filename
        try:
            metadata = candidate.lstat()
        except OSError:
            _fail(
                "CARE4-DEMO-FREEZE-SOURCE",
                f"A required allowlisted source file is missing: {filename}",
            )
        if stat.S_ISLNK(metadata.st_mode) or not stat.S_ISREG(metadata.st_mode):
            _fail(
                "CARE4-DEMO-FREEZE-SOURCE",
                f"A required allowlisted source file is unsafe: {filename}",
            )
        candidates.append(candidate)

    for directory_name in sorted(DEMO_FREEZE_SOURCE_DIRECTORIES):
        source_root = REPOSITORY_ROOT / directory_name
        try:
            root_metadata = source_root.lstat()
        except OSError:
            _fail(
                "CARE4-DEMO-FREEZE-SOURCE",
                f"A required allowlisted source directory is missing: {directory_name}",
            )
        if stat.S_ISLNK(root_metadata.st_mode) or not stat.S_ISDIR(root_metadata.st_mode):
            _fail(
                "CARE4-DEMO-FREEZE-SOURCE",
                f"A required allowlisted source directory is unsafe: {directory_name}",
            )
        pending = [source_root]
        while pending:
            current = pending.pop()
            try:
                _assert_repo_path(current)
                with os.scandir(current) as iterator:
                    entries = sorted(iterator, key=lambda item: item.name)
            except OSError:
                _fail(
                    "CARE4-DEMO-FREEZE-SOURCE",
                    f"An allowlisted source directory cannot be inspected: {_relative(current)}",
                )
            inspected_entries += len(entries)
            if inspected_entries > MAX_DEMO_FREEZE_SOURCE_FILES * 4:
                _fail(
                    "CARE4-DEMO-FREEZE-SOURCE",
                    "The allowlisted source tree exceeds its bounded directory-entry limit",
                )
            for entry in entries:
                path = Path(entry.path)
                try:
                    if entry.is_symlink():
                        _fail(
                            "CARE4-DEMO-FREEZE-SOURCE",
                            f"An allowlisted source path is an unexpected link: {_relative(path)}",
                        )
                    if entry.is_dir(follow_symlinks=False):
                        if entry.name not in DEMO_FREEZE_EXCLUDED_DIRECTORY_NAMES:
                            pending.append(path)
                        continue
                    if not entry.is_file(follow_symlinks=False):
                        _fail(
                            "CARE4-DEMO-FREEZE-SOURCE",
                            f"An allowlisted source path is not a regular file: {_relative(path)}",
                        )
                except OSError:
                    _fail(
                        "CARE4-DEMO-FREEZE-SOURCE",
                        f"An allowlisted source path cannot be inspected: {_relative(path)}",
                    )
                if (
                    path.suffix.casefold() not in DEMO_FREEZE_SOURCE_SUFFIXES
                    and path.name not in DEMO_FREEZE_SOURCE_TEXT_NAMES
                ):
                    _fail(
                        "CARE4-DEMO-FREEZE-SOURCE",
                        f"An allowlisted directory contains an unsupported file: {_relative(path)}",
                    )
                candidates.append(path)

    if len(candidates) > MAX_DEMO_FREEZE_SOURCE_FILES:
        _fail(
            "CARE4-DEMO-FREEZE-SOURCE",
            "The allowlisted source tree exceeds its bounded file-count limit",
        )
    members: list[tuple[str, bytes]] = []
    total_bytes = 0
    for path in sorted(candidates, key=lambda item: item.relative_to(REPOSITORY_ROOT).as_posix()):
        relative = path.relative_to(REPOSITORY_ROOT).as_posix()
        content = _read_demo_freeze_source_file(path)
        total_bytes += len(content)
        if total_bytes > MAX_DEMO_FREEZE_SOURCE_BYTES:
            _fail(
                "CARE4-DEMO-FREEZE-SOURCE",
                "The allowlisted source tree exceeds its bounded byte limit",
            )
        members.append((relative, content))
    if not members:
        _fail("CARE4-DEMO-FREEZE-SOURCE", "The demo source allowlist is unexpectedly empty")
    if len({name for name, _content in members}) != len(members):
        _fail("CARE4-DEMO-FREEZE-SOURCE", "The demo source allowlist contains duplicates")
    return tuple(members)


def _demo_freeze_members_fingerprint(
    members: Sequence[tuple[str, bytes]],
    *,
    domain: str,
) -> dict[str, object]:
    digest = hashlib.sha256(usedforsecurity=True)
    digest.update(domain.encode("ascii", errors="strict") + b"\n")
    total_bytes = 0
    for name, content in members:
        encoded_name = name.encode("utf-8", errors="strict")
        digest.update(len(encoded_name).to_bytes(4, "big"))
        digest.update(encoded_name)
        digest.update(len(content).to_bytes(8, "big"))
        digest.update(content)
        total_bytes += len(content)
    return {
        "file_count": len(members),
        "uncompressed_bytes": total_bytes,
        "sha256": digest.hexdigest(),
    }


def _demo_freeze_fingerprints() -> dict[str, object]:
    members = _demo_freeze_source_members()
    source = _demo_freeze_members_fingerprint(
        members,
        domain=DEMO_FREEZE_SOURCE_ALLOWLIST_VERSION,
    )
    source.update(
        {
            "allowlist_version": DEMO_FREEZE_SOURCE_ALLOWLIST_VERSION,
            "directories": sorted(DEMO_FREEZE_SOURCE_DIRECTORIES),
            "root_files": sorted(DEMO_FREEZE_SOURCE_ROOT_FILES),
        }
    )
    migration_members = tuple(
        member
        for member in members
        if re.fullmatch(r"apps/[^/]+/migrations/[0-9]{4}_[^/]+\.py", member[0]) is not None
    )
    schema_members = tuple(
        member
        for member in members
        if re.fullmatch(r"schemas/v1/[^/]+\.schema\.json", member[0]) is not None
    )
    if not migration_members or not schema_members:
        _fail(
            "CARE4-DEMO-FREEZE-SOURCE",
            "Migration or schema source inventory is unexpectedly empty",
        )
    seed_members = [member for member in members if member[0] == "apps/core/demo.py"]
    if len(seed_members) != 1:
        _fail(
            "CARE4-DEMO-FREEZE-SOURCE",
            "The synthetic seed implementation is absent from the allowlisted source",
        )
    migration_state = _demo_freeze_members_fingerprint(
        migration_members,
        domain="CARE4_DEMO_FREEZE_MIGRATIONS_V1",
    )
    schema_state = _demo_freeze_members_fingerprint(
        schema_members,
        domain="CARE4_DEMO_FREEZE_SCHEMAS_V1",
    )
    seed_sha256 = hashlib.sha256(seed_members[0][1], usedforsecurity=True).hexdigest()
    return {
        "source": source,
        "migration_state": migration_state,
        "schema_state": schema_state,
        "synthetic_seed": {
            "version": DEMO_FREEZE_SYNTHETIC_SEED_VERSION,
            "source_path": "apps/core/demo.py",
            "source_sha256": seed_sha256,
        },
    }


def _demo_freeze_command_result(
    name: str,
    command: Sequence[str],
    *,
    environment: Mapping[str, str],
    timeout: int,
) -> dict[str, object]:
    result = _execute(command, env=environment, timeout=timeout)
    output_too_large = (
        len(result.stdout) > MAX_DEMO_FREEZE_COMMAND_OUTPUT_BYTES
        or len(result.stderr) > MAX_DEMO_FREEZE_COMMAND_OUTPUT_BYTES
    )
    if result.timed_out:
        status_value = "TIMED_OUT"
        exit_code: int | None = None
    else:
        status_value = "PASS" if result.returncode == 0 and not output_too_large else "FAIL"
        exit_code = min(max(result.returncode, 0), 255)
    return {
        "name": name,
        "command": _display_command(command),
        "status": status_value,
        "exit_code": exit_code,
        "timed_out": result.timed_out,
        "duration_seconds": round(min(max(result.duration_seconds, 0.0), 86_400.0), 6),
        "stdout_bytes": min(len(result.stdout), MAX_DEMO_FREEZE_COMMAND_OUTPUT_BYTES + 1),
        "stdout_sha256": hashlib.sha256(result.stdout, usedforsecurity=True).hexdigest(),
        "stderr_bytes": min(len(result.stderr), MAX_DEMO_FREEZE_COMMAND_OUTPUT_BYTES + 1),
        "stderr_sha256": hashlib.sha256(result.stderr, usedforsecurity=True).hexdigest(),
    }


def _run_demo_freeze_checks(
    runtime_python: Path,
    values: Mapping[str, str],
) -> list[dict[str, object]]:
    environment = _runtime_environment(values)
    specifications = (
        (
            "migration_state",
            [str(runtime_python), str(MANAGE_PATH), "migrate", "--check"],
            180,
        ),
        (
            "schema_state",
            [str(runtime_python), "scripts/check_schemas.py"],
            180,
        ),
        (
            "build_manifest_state",
            [str(runtime_python), "scripts/update_build_manifest.py", "--check"],
            180,
        ),
        (
            "demo_readiness",
            [str(runtime_python), str(SCRIPT_PATH), "demo-ready"],
            300,
        ),
    )
    return [
        _demo_freeze_command_result(
            name,
            command,
            environment=environment,
            timeout=timeout,
        )
        for name, command, timeout in specifications
    ]


def _demo_freeze_build_id(values: Mapping[str, str]) -> str:
    build_id = values.get("CARE4_BUILD_ID", "care4-local-uncommitted")
    if SAFE_BUILD_ID.fullmatch(build_id) is None:
        _fail(
            "CARE4-DEMO-FREEZE-BUILD",
            "CARE4_BUILD_ID is not safe to record in the non-sensitive checkpoint",
        )
    return build_id


def _demo_freeze_checkpoint(
    *,
    values: Mapping[str, str],
    runtime_python: Path,
    fingerprints: Mapping[str, object],
    checks: Sequence[Mapping[str, object]],
) -> dict[str, object]:
    evidence_status, evidence_detail, evidence_blocks = _release_evidence_status(
        runtime_python,
        values,
    )
    git = _git_metadata()
    provenance = {
        "kind": "GIT_WORKTREE" if git.get("availability") == "PASS" else "ARCHIVE_CHECKOUT",
        **git,
    }
    limitations = [
        "This checkpoint covers only the local synthetic demo; it is not production, legal, "
        "clinical, psychometric, fairness, accessibility, or security validation.",
        "Real-browser speech, rendering, zoom, and assistive-technology behavior require the "
        "documented manual Mac checks.",
    ]
    if evidence_status != "PASS":
        limitations.append(f"Aggregate verification did not pass: {evidence_detail}")
    if provenance["availability"] != "PASS":
        limitations.append(
            "Git provenance is unavailable; only archive-checkout provenance is recorded."
        )
    if shutil.which("node") is None:
        limitations.append(
            "Node.js browser-behavior verification is unavailable in this environment."
        )
    migration_state = dict(cast(Mapping[str, object], fingerprints["migration_state"]))
    schema_state = dict(cast(Mapping[str, object], fingerprints["schema_state"]))
    by_name = {str(item["name"]): item for item in checks}
    migration_state["database_check_status"] = by_name["migration_state"]["status"]
    schema_state["checker_status"] = by_name["schema_state"]["status"]
    return {
        "schema_version": DEMO_FREEZE_CHECKPOINT_SCHEMA_VERSION,
        "checkpoint_kind": DEMO_FREEZE_CHECKPOINT_KIND,
        "created_at_utc": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "build_id": _demo_freeze_build_id(values),
        "operational_mode": values["CARE4_OPERATIONAL_MODE"].upper(),
        "data_scope": "MARKER_OWNED_SYNTHETIC_INTERVIEW_RUNTIME",
        "provenance": provenance,
        "source": fingerprints["source"],
        "migration_state": migration_state,
        "schema_state": schema_state,
        "synthetic_seed": fingerprints["synthetic_seed"],
        "readiness_checks": [dict(item) for item in checks],
        "aggregate_verification": {
            "status": evidence_status,
            "detail": evidence_detail,
            "blocks_checkpoint": evidence_blocks,
        },
        "limitations": limitations,
        "sensitive_content_included": False,
    }


def _demo_freeze_invalid() -> NoReturn:
    _fail(
        "CARE4-DEMO-FREEZE-INVALID",
        "The demo freeze checkpoint is malformed, unsafe, or incompatible",
    )


def _demo_freeze_exact_mapping(value: object, keys: set[str]) -> Mapping[str, object]:
    if not isinstance(value, dict) or set(value) != keys:
        _demo_freeze_invalid()
    return cast(Mapping[str, object], value)


def _valid_demo_freeze_text(value: object, *, maximum: int = 1_000) -> bool:
    return (
        isinstance(value, str)
        and 1 <= len(value) <= maximum
        and not any(ord(character) < 0x20 for character in value)
    )


def _validate_demo_freeze_checkpoint(checkpoint: Mapping[str, object]) -> None:
    expected_keys = {
        "schema_version",
        "checkpoint_kind",
        "created_at_utc",
        "build_id",
        "operational_mode",
        "data_scope",
        "provenance",
        "source",
        "migration_state",
        "schema_state",
        "synthetic_seed",
        "readiness_checks",
        "aggregate_verification",
        "limitations",
        "sensitive_content_included",
    }
    if set(checkpoint) != expected_keys:
        _demo_freeze_invalid()
    timestamp = checkpoint.get("created_at_utc")
    try:
        parsed_timestamp = datetime.fromisoformat(str(timestamp).replace("Z", "+00:00"))
    except ValueError:
        _demo_freeze_invalid()
    if (
        checkpoint.get("schema_version") != DEMO_FREEZE_CHECKPOINT_SCHEMA_VERSION
        or checkpoint.get("checkpoint_kind") != DEMO_FREEZE_CHECKPOINT_KIND
        or not isinstance(timestamp, str)
        or len(timestamp) > 40
        or parsed_timestamp.tzinfo is None
        or parsed_timestamp.utcoffset() != UTC.utcoffset(parsed_timestamp)
        or not isinstance(checkpoint.get("build_id"), str)
        or SAFE_BUILD_ID.fullmatch(cast(str, checkpoint["build_id"])) is None
        or checkpoint.get("operational_mode") != "DEMO"
        or checkpoint.get("data_scope") != "MARKER_OWNED_SYNTHETIC_INTERVIEW_RUNTIME"
        or checkpoint.get("sensitive_content_included") is not False
    ):
        _demo_freeze_invalid()

    provenance = _demo_freeze_exact_mapping(
        checkpoint.get("provenance"),
        {"kind", "availability", "reason", "commit", "dirty", "changed_path_count"},
    )
    availability = provenance.get("availability")
    commit = provenance.get("commit")
    if (
        availability not in {"PASS", "UNAVAILABLE"}
        or provenance.get("kind")
        != ("GIT_WORKTREE" if availability == "PASS" else "ARCHIVE_CHECKOUT")
        or not _valid_demo_freeze_text(provenance.get("reason"), maximum=300)
        or not isinstance(commit, str)
        or (
            commit not in {"UNAVAILABLE", "UNBORN"}
            and re.fullmatch(r"[a-f0-9]{40}", commit) is None
        )
    ):
        _demo_freeze_invalid()
    dirty = provenance.get("dirty")
    changed_count = provenance.get("changed_path_count")
    if availability == "PASS":
        if type(dirty) is not bool or not _bounded_integer(changed_count, maximum=100_000):
            _demo_freeze_invalid()
    elif dirty is not None or changed_count is not None:
        _demo_freeze_invalid()

    source = _demo_freeze_exact_mapping(
        checkpoint.get("source"),
        {
            "allowlist_version",
            "directories",
            "root_files",
            "file_count",
            "uncompressed_bytes",
            "sha256",
        },
    )
    if (
        source.get("allowlist_version") != DEMO_FREEZE_SOURCE_ALLOWLIST_VERSION
        or source.get("directories") != sorted(DEMO_FREEZE_SOURCE_DIRECTORIES)
        or source.get("root_files") != sorted(DEMO_FREEZE_SOURCE_ROOT_FILES)
        or not _bounded_integer(source.get("file_count"), maximum=MAX_DEMO_FREEZE_SOURCE_FILES)
        or source.get("file_count") == 0
        or not _bounded_integer(
            source.get("uncompressed_bytes"), maximum=MAX_DEMO_FREEZE_SOURCE_BYTES
        )
        or not isinstance(source.get("sha256"), str)
        or SAFE_SHA256.fullmatch(cast(str, source["sha256"])) is None
    ):
        _demo_freeze_invalid()

    for field_name, status_name in (
        ("migration_state", "database_check_status"),
        ("schema_state", "checker_status"),
    ):
        state = _demo_freeze_exact_mapping(
            checkpoint.get(field_name),
            {"file_count", "uncompressed_bytes", "sha256", status_name},
        )
        if (
            not _bounded_integer(state.get("file_count"), maximum=MAX_DEMO_FREEZE_SOURCE_FILES)
            or state.get("file_count") == 0
            or not _bounded_integer(
                state.get("uncompressed_bytes"), maximum=MAX_DEMO_FREEZE_SOURCE_BYTES
            )
            or not isinstance(state.get("sha256"), str)
            or SAFE_SHA256.fullmatch(cast(str, state["sha256"])) is None
            or state.get(status_name) not in {"PASS", "FAIL", "TIMED_OUT"}
        ):
            _demo_freeze_invalid()

    seed = _demo_freeze_exact_mapping(
        checkpoint.get("synthetic_seed"),
        {"version", "source_path", "source_sha256"},
    )
    if (
        seed.get("version") != DEMO_FREEZE_SYNTHETIC_SEED_VERSION
        or seed.get("source_path") != "apps/core/demo.py"
        or not isinstance(seed.get("source_sha256"), str)
        or SAFE_SHA256.fullmatch(cast(str, seed["source_sha256"])) is None
    ):
        _demo_freeze_invalid()

    checks = checkpoint.get("readiness_checks")
    if not isinstance(checks, list) or len(checks) != len(DEMO_FREEZE_REQUIRED_CHECKS):
        _demo_freeze_invalid()
    observed_names: list[str] = []
    for value in checks:
        check = _demo_freeze_exact_mapping(
            value,
            {
                "name",
                "command",
                "status",
                "exit_code",
                "timed_out",
                "duration_seconds",
                "stdout_bytes",
                "stdout_sha256",
                "stderr_bytes",
                "stderr_sha256",
            },
        )
        name = check.get("name")
        status_value = check.get("status")
        duration = check.get("duration_seconds")
        if not isinstance(name, str):
            _demo_freeze_invalid()
        observed_names.append(name)
        if (
            status_value not in {"PASS", "FAIL", "TIMED_OUT"}
            or not _valid_demo_freeze_text(check.get("command"))
            or type(check.get("timed_out")) is not bool
            or not isinstance(duration, (int, float))
            or isinstance(duration, bool)
            or not 0 <= duration <= 86_400
            or not _bounded_integer(
                check.get("stdout_bytes"), maximum=MAX_DEMO_FREEZE_COMMAND_OUTPUT_BYTES + 1
            )
            or not _bounded_integer(
                check.get("stderr_bytes"), maximum=MAX_DEMO_FREEZE_COMMAND_OUTPUT_BYTES + 1
            )
        ):
            _demo_freeze_invalid()
        for digest_name in ("stdout_sha256", "stderr_sha256"):
            digest_value = check.get(digest_name)
            if not isinstance(digest_value, str) or SAFE_SHA256.fullmatch(digest_value) is None:
                _demo_freeze_invalid()
        exit_code = check.get("exit_code")
        if status_value == "TIMED_OUT":
            if exit_code is not None or check.get("timed_out") is not True:
                _demo_freeze_invalid()
        elif not _bounded_integer(exit_code, maximum=255) or check.get("timed_out") is not False:
            _demo_freeze_invalid()
        if status_value == "PASS" and exit_code != 0:
            _demo_freeze_invalid()
    if observed_names != list(DEMO_FREEZE_REQUIRED_CHECKS):
        _demo_freeze_invalid()

    aggregate = _demo_freeze_exact_mapping(
        checkpoint.get("aggregate_verification"),
        {"status", "detail", "blocks_checkpoint"},
    )
    if (
        aggregate.get("status") not in {"PASS", "FAIL", "UNAVAILABLE"}
        or not _valid_demo_freeze_text(aggregate.get("detail"), maximum=500)
        or aggregate.get("blocks_checkpoint") != (aggregate.get("status") != "PASS")
    ):
        _demo_freeze_invalid()
    limitations = checkpoint.get("limitations")
    if (
        not isinstance(limitations, list)
        or not 2 <= len(limitations) <= 8
        or any(not _valid_demo_freeze_text(item, maximum=500) for item in limitations)
    ):
        _demo_freeze_invalid()


def _atomic_write_demo_freeze_checkpoint(checkpoint: Mapping[str, object]) -> None:
    _validate_demo_freeze_checkpoint(checkpoint)
    content = (
        json.dumps(
            checkpoint,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            indent=2,
        ).encode("utf-8")
        + b"\n"
    )
    if len(content) > MAX_DEMO_FREEZE_CHECKPOINT_BYTES:
        _fail("CARE4-DEMO-FREEZE-SIZE", "The demo freeze checkpoint exceeds its size limit")
    _private_directory(REPORT_ROOT)
    destination = _demo_freeze_checkpoint_path()
    try:
        existing = destination.lstat()
    except FileNotFoundError:
        existing = None
    except OSError:
        _fail("CARE4-DEMO-FREEZE-WRITE", "The prior checkpoint cannot be inspected safely")
    if existing is not None and (
        stat.S_ISLNK(existing.st_mode) or not stat.S_ISREG(existing.st_mode)
    ):
        _fail("CARE4-DEMO-FREEZE-WRITE", "The prior checkpoint is not a regular file")
    descriptor, temporary_name = tempfile.mkstemp(prefix=".demo-freeze-", dir=REPORT_ROOT)
    temporary = Path(temporary_name)
    try:
        if os.name != "nt":
            os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "wb") as handle:
            descriptor = -1
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, destination)
        if os.name != "nt":
            destination.chmod(0o600)
    except Exception:
        if descriptor >= 0:
            os.close(descriptor)
        try:
            temporary.unlink()
        except OSError:
            pass
        raise


def _read_demo_freeze_checkpoint() -> dict[str, object]:
    try:
        _demo_freeze_checkpoint_path().lstat()
    except FileNotFoundError:
        _fail(
            "CARE4-DEMO-FREEZE-MISSING",
            "No demo freeze checkpoint exists; run `care4 demo-freeze-check --write` after "
            "reviewing the marker-owned synthetic runtime",
        )
    except OSError:
        _fail(
            "CARE4-DEMO-FREEZE-INVALID",
            "The demo freeze checkpoint cannot be inspected safely",
        )
    raw = _safe_read(
        _demo_freeze_checkpoint_path(),
        maximum_bytes=MAX_DEMO_FREEZE_CHECKPOINT_BYTES,
    )
    try:
        parsed = json.loads(
            raw.decode("utf-8", errors="strict"),
            object_pairs_hook=_strict_safe_metrics_object,
        )
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
        _demo_freeze_invalid()
    if not isinstance(parsed, dict):
        _demo_freeze_invalid()
    checkpoint = cast(dict[str, object], parsed)
    _validate_demo_freeze_checkpoint(checkpoint)
    return checkpoint


def _demo_freeze_mismatches(
    recorded: Mapping[str, object],
    current: Mapping[str, object],
) -> list[str]:
    mismatches: list[str] = []
    for name in ("build_id", "operational_mode", "data_scope", "source", "synthetic_seed"):
        if recorded.get(name) != current.get(name):
            mismatches.append(name)
    for state_name, status_name in (
        ("migration_state", "database_check_status"),
        ("schema_state", "checker_status"),
    ):
        recorded_state = cast(Mapping[str, object], recorded[state_name])
        current_state = cast(Mapping[str, object], current[state_name])
        for key in ("file_count", "uncompressed_bytes", "sha256"):
            if recorded_state.get(key) != current_state.get(key):
                mismatches.append(state_name)
                break
        if recorded_state.get(status_name) != "PASS":
            mismatches.append(f"recorded_{status_name}")
    recorded_provenance = cast(Mapping[str, object], recorded["provenance"])
    current_provenance = cast(Mapping[str, object], current["provenance"])
    for key in ("kind", "availability", "commit"):
        if recorded_provenance.get(key) != current_provenance.get(key):
            mismatches.append("provenance")
            break
    recorded_checks = cast(list[Mapping[str, object]], recorded["readiness_checks"])
    if any(item.get("status") != "PASS" for item in recorded_checks):
        mismatches.append("recorded_readiness")
    if recorded.get("aggregate_verification") != current.get("aggregate_verification"):
        mismatches.append("aggregate_verification")
    recorded_aggregate = cast(Mapping[str, object], recorded["aggregate_verification"])
    if recorded_aggregate.get("status") != "PASS":
        mismatches.append("recorded_aggregate_verification")
    return sorted(set(mismatches))


def command_demo_freeze_check(arguments: argparse.Namespace) -> int:
    """Write or read-only verify one marker-owned, non-sensitive interview checkpoint."""

    _select_interview_data_root(allow_create=False)
    values = _load_secrets(required=True)
    if values["CARE4_OPERATIONAL_MODE"].upper() != "DEMO":
        _fail("CARE4-DEMO-FREEZE-MODE", "The freeze checkpoint requires DEMO mode")
    runtime_python = _require_runtime_python()
    write_mode = bool(getattr(arguments, "write", False))
    if not _in_runtime_venv():
        child_command = [str(runtime_python), str(SCRIPT_PATH), "demo-freeze-check"]
        child_command.append("--write" if write_mode else "--check")
        child = _execute(
            child_command,
            env=_runtime_environment(values),
            timeout=900,
        )
        _echo_process_result(child)
        return child.returncode

    recorded = None if write_mode else _read_demo_freeze_checkpoint()
    fingerprints = _demo_freeze_fingerprints()
    checks = _run_demo_freeze_checks(runtime_python, values)
    current = _demo_freeze_checkpoint(
        values=values,
        runtime_python=runtime_python,
        fingerprints=fingerprints,
        checks=checks,
    )
    _validate_demo_freeze_checkpoint(current)
    for check in checks:
        status_value = str(check["status"])
        detail = "passed" if status_value == "PASS" else "did not pass"
        print(f"{status_value} {check['name']}: {detail}")
    aggregate = cast(Mapping[str, object], current["aggregate_verification"])
    print(f"{aggregate['status']} aggregate_verification: {aggregate['detail']}")
    if any(check.get("status") != "PASS" for check in checks) or aggregate.get("status") != "PASS":
        print(
            "FAIL demo_freeze_checkpoint: required readiness or aggregate verification "
            "did not pass",
            file=sys.stderr,
        )
        return 1

    if write_mode:
        _atomic_write_demo_freeze_checkpoint(current)
        print(
            "PASS demo_freeze_checkpoint: non-sensitive checkpoint written under the "
            "marker-owned runtime reports directory"
        )
        return 0

    if recorded is None:
        _fail("CARE4-DEMO-FREEZE-INVALID", "The read-only checkpoint state is unavailable")
    mismatches = _demo_freeze_mismatches(recorded, current)
    if mismatches:
        print(
            "FAIL demo_freeze_checkpoint: current source or readiness no longer matches "
            f"the checkpoint ({', '.join(mismatches)})",
            file=sys.stderr,
        )
        return 1
    print(
        "PASS demo_freeze_checkpoint: current digests and required demo readiness match; "
        "no files were written"
    )
    return 0


def _demo_diagnostic_log_path() -> Path:
    return REPORT_ROOT / "demo-launch-latest.log"


class DemoLaunchDiagnostics:
    """Persist only allowlisted startup classifications, never raw server output."""

    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.Lock()
        self._event_count = 0
        self._latest_failure: tuple[str, str] | None = None
        self._thread: threading.Thread | None = None

    @classmethod
    def create(cls) -> DemoLaunchDiagnostics:
        _private_directory(REPORT_ROOT)
        destination = _demo_diagnostic_log_path()
        try:
            existing = destination.lstat()
        except FileNotFoundError:
            existing = None
        except OSError:
            _fail(
                "CARE4-DEMO-DIAGNOSTIC",
                "The prior sanitized launcher diagnostic cannot be inspected safely",
            )
        if existing is not None and (
            stat.S_ISLNK(existing.st_mode) or not stat.S_ISREG(existing.st_mode)
        ):
            _fail(
                "CARE4-DEMO-DIAGNOSTIC",
                "The prior sanitized launcher diagnostic is not a regular file",
            )
        descriptor, temporary_name = tempfile.mkstemp(prefix=".demo-launch-", dir=REPORT_ROOT)
        temporary = Path(temporary_name)
        try:
            if os.name != "nt":
                os.fchmod(descriptor, 0o600)
            os.close(descriptor)
            descriptor = -1
            os.replace(temporary, destination)
            if os.name != "nt":
                destination.chmod(0o600)
        except Exception:
            if descriptor >= 0:
                os.close(descriptor)
            try:
                temporary.unlink()
            except OSError:
                pass
            raise
        instance = cls(destination)
        instance.record("LAUNCH_STARTED", "Care4 demo launch supervision started.")
        return instance

    def record(self, code: str, detail: str, *, failure_code: str | None = None) -> None:
        if SAFE_REASON_CODE.fullmatch(code) is None:
            _fail("CARE4-DEMO-DIAGNOSTIC", "An internal diagnostic code is invalid")
        if not detail or len(detail) > 300 or any(ord(character) < 0x20 for character in detail):
            _fail("CARE4-DEMO-DIAGNOSTIC", "An internal diagnostic detail is invalid")
        encoded = (
            json.dumps(
                {
                    "code": code,
                    "detail": detail,
                    "timestamp_utc": datetime.now(UTC)
                    .isoformat(timespec="milliseconds")
                    .replace("+00:00", "Z"),
                },
                ensure_ascii=True,
                allow_nan=False,
                sort_keys=True,
                separators=(",", ":"),
            ).encode("ascii")
            + b"\n"
        )
        with self._lock:
            if failure_code is not None:
                self._latest_failure = (failure_code, detail)
            if self._event_count >= MAX_DEMO_DIAGNOSTIC_EVENTS:
                return
            try:
                metadata = self.path.lstat()
            except OSError:
                return
            if stat.S_ISLNK(metadata.st_mode) or not stat.S_ISREG(metadata.st_mode):
                return
            if metadata.st_size + len(encoded) > MAX_DEMO_DIAGNOSTIC_BYTES:
                return
            flags = os.O_WRONLY | os.O_APPEND
            if hasattr(os, "O_NOFOLLOW"):
                flags |= os.O_NOFOLLOW
            try:
                descriptor = os.open(self.path, flags)
                try:
                    os.write(descriptor, encoded)
                    os.fsync(descriptor)
                finally:
                    os.close(descriptor)
                if os.name != "nt":
                    self.path.chmod(0o600)
            except OSError:
                return
            self._event_count += 1

    def consume_output(self, stream: Any) -> None:
        try:
            while True:
                raw = stream.readline(MAX_DEMO_SERVER_OUTPUT_LINE_BYTES + 1)
                if not raw:
                    break
                classified = _classify_demo_server_output(bytes(raw))
                if classified is not None:
                    code, detail, failure_code = classified
                    self.record(code, detail, failure_code=failure_code)
        finally:
            try:
                stream.close()
            except OSError:
                pass

    def start(self, stream: Any) -> None:
        thread = threading.Thread(
            target=self.consume_output,
            args=(stream,),
            name="care4-demo-output-monitor",
            daemon=True,
        )
        self._thread = thread
        thread.start()

    def join(self, timeout: float = 1.0) -> None:
        if self._thread is not None:
            self._thread.join(timeout=timeout)

    def latest_failure(self) -> tuple[str, str] | None:
        with self._lock:
            return self._latest_failure


def _classify_demo_server_output(raw: bytes) -> tuple[str, str, str | None] | None:
    """Map untrusted child output to a fixed, non-sensitive diagnostic vocabulary."""

    lowered = raw[: MAX_DEMO_SERVER_OUTPUT_LINE_BYTES + 1].lower()
    if b"operation not permitted" in lowered or b"permission denied" in lowered:
        detail = "The operating system denied a loopback-only listening socket."
        return "SERVER_BIND_PERMISSION_DENIED", detail, "CARE4-DEMO-LOOPBACK-PERMISSION"
    if b"address already in use" in lowered or b"port is already in use" in lowered:
        detail = "The selected loopback port became occupied before Django could listen."
        return "SERVER_PORT_RACE", detail, "CARE4-DEMO-PORT-RACE"
    if b"no module named" in lowered or b"modulenotfounderror" in lowered:
        detail = "Django could not import a required repository-local runtime module."
        return "SERVER_IMPORT_FAILURE", detail, "CARE4-DEMO-SERVER-IMPORT"
    if b"improperlyconfigured" in lowered or b"configurationerror" in lowered:
        detail = "Django rejected the local demo configuration during startup."
        return "SERVER_CONFIGURATION_FAILURE", detail, "CARE4-DEMO-SERVER-CONFIGURATION"
    if b"database is locked" in lowered or b"unable to open database file" in lowered:
        detail = "Django could not safely open the repository-local demo database."
        return "SERVER_DATABASE_FAILURE", detail, "CARE4-DEMO-SERVER-DATABASE"
    if b"system check identified no issues" in lowered:
        return "SERVER_SYSTEM_CHECK_PASS", "Django system checks passed during startup.", None
    if b"starting development server at http://127.0.0.1:" in lowered:
        return "SERVER_LISTENING_LOOPBACK", "Django reported a numeric loopback listener.", None
    if b"traceback (most recent call last)" in lowered:
        detail = "Django emitted a startup traceback; raw traceback content was not retained."
        return "SERVER_STARTUP_TRACEBACK", detail, "CARE4-DEMO-SERVER-STARTUP"
    return None


def _loopback_port_status(port: int) -> DemoPortStatus:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            # Match Django's listener behavior so a clean restart is not mistaken
            # for an occupied port merely because a prior connection is in TIME_WAIT.
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            probe.bind(("127.0.0.1", port))
            probe.listen(1)
    except OSError as exc:
        if exc.errno == errno.EADDRINUSE:
            return DemoPortStatus("OCCUPIED", exc.errno)
        if exc.errno in {errno.EACCES, errno.EPERM}:
            return DemoPortStatus("PERMISSION_DENIED", exc.errno)
        return DemoPortStatus("ERROR", exc.errno)
    return DemoPortStatus("AVAILABLE", None)


def _port_available(port: int) -> bool:
    return _loopback_port_status(port).code == "AVAILABLE"


def _choose_demo_port(requested: int) -> int:
    candidates = [requested]
    candidates.extend(range(requested + 1, min(requested + 51, 65_536)))
    if requested != 8000:
        candidates.extend(range(8000, 8051))
    for candidate in dict.fromkeys(candidates):
        status_value = _loopback_port_status(candidate)
        if status_value.code == "AVAILABLE":
            return candidate
        if status_value.code == "PERMISSION_DENIED":
            _fail(
                "CARE4-DEMO-LOOPBACK-PERMISSION",
                "The operating system denied a loopback-only listening socket; Care4 did not "
                "request a LAN or non-loopback bind",
            )
        if status_value.code == "ERROR":
            _fail(
                "CARE4-DEMO-PORT-PROBE",
                "The loopback listening-socket check failed for a reason other than occupancy",
            )
    _fail(
        "CARE4-DEMO-PORT",
        "No loopback port is available in the bounded local search range",
    )


def _choose_customer_demo_port(requested: int) -> int:
    """Choose a customer-demo port without ever adopting the interview port."""

    if requested == 8000:
        _fail(
            "CARE4-CUSTOMER-DEMO-PORT",
            "Port 8000 is reserved for the presenter/caregiver demo; use port 8010",
        )
    candidates = range(requested, min(requested + 51, 65_536))
    for candidate in candidates:
        if candidate == 8000:
            continue
        status_value = _loopback_port_status(candidate)
        if status_value.code == "AVAILABLE":
            return candidate
        if status_value.code == "PERMISSION_DENIED":
            _fail(
                "CARE4-CUSTOMER-DEMO-LOOPBACK-PERMISSION",
                "The operating system denied a loopback-only listening socket",
            )
        if status_value.code == "ERROR":
            _fail(
                "CARE4-CUSTOMER-DEMO-PORT-PROBE",
                "The customer-demo loopback port check failed unexpectedly",
            )
    _fail(
        "CARE4-CUSTOMER-DEMO-PORT",
        "No loopback port is available in the bounded customer-demo range",
    )


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(
        self,
        request: urllib.request.Request,
        file_pointer: object,
        code: int,
        message: str,
        headers: object,
        new_url: str,
    ) -> None:
        return None


def _loopback_probe(port: int, path: str) -> LoopbackProbeResult:
    if path not in {
        "/health/",
        "/presenter/",
        "/customer-demo/",
        "/sign-in/",
        "/static/css/care4.css",
    }:
        _fail("CARE4-DEMO-PROBE", "Only reviewed local readiness paths may be probed")
    url = f"http://127.0.0.1:{port}{path}"
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({}),
        _NoRedirectHandler(),
    )
    # This URL is constructed from a validated port and a fixed numeric loopback host/path.
    request = urllib.request.Request(  # noqa: S310  # nosec B310
        url,
        headers={"User-Agent": "Care4-Local-Readiness/1.0"},
        method="GET",
    )
    try:
        response = opener.open(request, timeout=2)  # noqa: S310  # nosec B310
    except urllib.error.HTTPError as exc:
        response = exc
    except (OSError, urllib.error.URLError) as exc:
        reason = exc.reason if isinstance(exc, urllib.error.URLError) else exc
        error_number = reason.errno if isinstance(reason, OSError) else None
        if error_number in {errno.EACCES, errno.EPERM}:
            error_code = "PERMISSION_DENIED"
        elif error_number == errno.ECONNREFUSED:
            error_code = "CONNECTION_REFUSED"
        elif isinstance(reason, TimeoutError):
            error_code = "TIMEOUT"
        else:
            error_code = "UNAVAILABLE"
        return LoopbackProbeResult(0, "", b"", "", error_code)
    try:
        body = response.read(8_193)
        content_type = str(response.headers.get("Content-Type", ""))
        location = str(response.headers.get("Location", ""))
        return LoopbackProbeResult(int(response.status), content_type, body, location)
    finally:
        response.close()


def _health_readiness(port: int) -> DemoServerReadiness:
    result = _loopback_probe(port, "/health/")
    if result.error_code == "PERMISSION_DENIED":
        return DemoServerReadiness(
            False,
            "CARE4-DEMO-LOOPBACK-PERMISSION",
            "The operating system denied the loopback-only health request.",
        )
    if result.error_code is not None:
        return DemoServerReadiness(
            False,
            "CARE4-DEMO-HEALTH-CONNECT",
            "The loopback health endpoint did not accept a connection.",
        )
    if result.status != 200:
        return DemoServerReadiness(
            False,
            "CARE4-DEMO-HEALTH-STATUS",
            f"The loopback health endpoint returned HTTP {result.status}, not 200.",
        )
    if not result.content_type.casefold().startswith("application/json"):
        return DemoServerReadiness(
            False,
            "CARE4-DEMO-HEALTH-MIME",
            "The loopback health endpoint did not return application/json.",
        )
    if len(result.body) > 8_192:
        return DemoServerReadiness(
            False,
            "CARE4-DEMO-HEALTH-SIZE",
            "The loopback health response exceeded the reviewed size limit.",
        )
    try:
        payload = json.loads(result.body.decode("utf-8", errors="strict"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return DemoServerReadiness(
            False,
            "CARE4-DEMO-HEALTH-JSON",
            "The loopback health response was not valid UTF-8 JSON.",
        )
    valid = (
        isinstance(payload, dict)
        and set(payload) == {"status", "mode"}
        and payload.get("status") == "ok"
        and payload.get("mode") == "DEMO"
    )
    if not valid:
        return DemoServerReadiness(
            False,
            "CARE4-DEMO-HEALTH-PAYLOAD",
            "The loopback health response did not confirm ok DEMO mode.",
        )
    return DemoServerReadiness(True, "", "Health endpoint passed.")


def _health_is_ready(port: int) -> bool:
    return _health_readiness(port).ready


def _route_readiness(port: int) -> DemoServerReadiness:
    static_result = _loopback_probe(port, "/static/css/care4.css")
    if static_result.error_code is not None:
        return DemoServerReadiness(
            False,
            "CARE4-DEMO-STATIC-CONNECT",
            "The required local stylesheet could not be requested over loopback.",
        )
    if static_result.status != 200:
        return DemoServerReadiness(
            False,
            "CARE4-DEMO-STATIC-STATUS",
            f"The required local stylesheet returned HTTP {static_result.status}, not 200.",
        )
    if not static_result.content_type.casefold().startswith("text/css"):
        return DemoServerReadiness(
            False,
            "CARE4-DEMO-STATIC-MIME",
            "The required local stylesheet did not return text/css.",
        )
    if not static_result.body:
        return DemoServerReadiness(
            False,
            "CARE4-DEMO-STATIC-EMPTY",
            "The required local stylesheet response was empty.",
        )
    presenter_result = _loopback_probe(port, "/presenter/")
    if presenter_result.error_code is not None:
        return DemoServerReadiness(
            False,
            "CARE4-DEMO-PRESENTER-CONNECT",
            "The Presenter Hub route could not be requested over loopback.",
        )
    presenter_ready = presenter_result.status == 200 or (
        presenter_result.status in {301, 302, 303, 307, 308}
        and presenter_result.location.startswith("/sign-in/")
    )
    if not presenter_ready:
        return DemoServerReadiness(
            False,
            "CARE4-DEMO-PRESENTER-ROUTE",
            "The Presenter Hub returned neither a page nor the reviewed local sign-in redirect.",
        )
    sign_in_result = _loopback_probe(port, "/sign-in/")
    if sign_in_result.error_code is not None or sign_in_result.status != 200:
        return DemoServerReadiness(
            False,
            "CARE4-DEMO-SIGNIN-ROUTE",
            "The local sign-in page was not available for demo authentication.",
        )
    if (
        not sign_in_result.content_type.casefold().startswith("text/html")
        or not sign_in_result.body
    ):
        return DemoServerReadiness(
            False,
            "CARE4-DEMO-SIGNIN-CONTENT",
            "The local sign-in page did not return a non-empty HTML response.",
        )
    return DemoServerReadiness(True, "", "Static, Presenter Hub, and sign-in routes passed.")


def _demo_routes_are_ready(port: int) -> bool:
    return _route_readiness(port).ready


def _customer_route_readiness(port: int) -> DemoServerReadiness:
    static_result = _loopback_probe(port, "/static/css/care4.css")
    if (
        static_result.error_code is not None
        or static_result.status != 200
        or not static_result.content_type.casefold().startswith("text/css")
        or not static_result.body
    ):
        return DemoServerReadiness(
            False,
            "CARE4-CUSTOMER-DEMO-STATIC",
            "The customer demo's required local stylesheet was unavailable.",
        )
    customer_result = _loopback_probe(port, "/customer-demo/")
    customer_ready = customer_result.error_code is None and (
        customer_result.status == 200
        or (
            customer_result.status in {301, 302, 303, 307, 308}
            and customer_result.location.startswith("/sign-in/")
        )
    )
    if not customer_ready:
        return DemoServerReadiness(
            False,
            "CARE4-CUSTOMER-DEMO-ROUTE",
            "The customer hub returned neither a page nor the reviewed sign-in redirect.",
        )
    sign_in_result = _loopback_probe(port, "/sign-in/")
    if (
        sign_in_result.error_code is not None
        or sign_in_result.status != 200
        or not sign_in_result.content_type.casefold().startswith("text/html")
        or not sign_in_result.body
    ):
        return DemoServerReadiness(
            False,
            "CARE4-CUSTOMER-DEMO-SIGNIN",
            "The customer demo sign-in page was unavailable.",
        )
    return DemoServerReadiness(True, "", "Customer hub, static, and sign-in routes passed.")


def _demo_server_readiness(port: int) -> DemoServerReadiness:
    health = _health_readiness(port)
    return _route_readiness(port) if health.ready else health


def _customer_demo_server_readiness(port: int) -> DemoServerReadiness:
    health = _health_readiness(port)
    return _customer_route_readiness(port) if health.ready else health


def _wait_for_demo_server(
    child: subprocess.Popen[bytes],
    *,
    port: int,
    diagnostics: DemoLaunchDiagnostics | None = None,
    timeout_seconds: int = DEMO_HEALTH_TIMEOUT_SECONDS,
    readiness_check: Callable[[int], DemoServerReadiness] = _demo_server_readiness,
) -> DemoServerReadiness:
    deadline = time.monotonic() + timeout_seconds
    last_state: DemoServerReadiness | None = None
    while time.monotonic() < deadline:
        returncode = child.poll()
        if returncode is not None:
            if diagnostics is not None:
                diagnostics.join()
                classified = diagnostics.latest_failure()
                if classified is not None:
                    failure_code, detail = classified
                    return DemoServerReadiness(False, failure_code, detail)
            return DemoServerReadiness(
                False,
                "CARE4-DEMO-SERVER-EXIT",
                f"Django exited before readiness with status {returncode}.",
            )
        state = readiness_check(port)
        if state.ready:
            if diagnostics is not None:
                diagnostics.record("LOOPBACK_READINESS_PASS", "All live loopback checks passed.")
            return state
        if diagnostics is not None and state != last_state:
            diagnostics.record("LOOPBACK_READINESS_WAIT", state.detail)
        last_state = state
        time.sleep(0.2)
    if last_state is not None:
        return last_state
    return DemoServerReadiness(
        False,
        "CARE4-DEMO-HEALTH-TIMEOUT",
        "The loopback readiness deadline expired before any endpoint check completed.",
    )


def _terminate_demo_server(child: subprocess.Popen[bytes]) -> bool:
    if child.poll() is not None:
        return True
    try:
        child.terminate()
    except OSError:
        return child.poll() is not None
    try:
        child.wait(timeout=5)
    except subprocess.TimeoutExpired:
        try:
            child.kill()
        except OSError:
            return child.poll() is not None
        try:
            child.wait(timeout=5)
        except subprocess.TimeoutExpired:
            return False
    return True


def _open_presenter_hub(port: int, environment: Mapping[str, str]) -> bool:
    if platform.system() != "Darwin":
        print("FAIL browser_open: Automatic opening is supported only by the macOS launcher")
        return False
    opener = Path("/usr/bin/open")
    if not opener.is_file():
        print("FAIL browser_open: The reviewed macOS open utility is unavailable")
        return False
    url = f"http://127.0.0.1:{port}/presenter/"
    result = _execute([str(opener), url], env=environment, timeout=15)
    if result.returncode != 0:
        print("FAIL browser_open: Open the displayed loopback Presenter Hub URL manually")
        return False
    print("PASS browser_open: Presenter Hub opened after local health checks")
    return True


def _open_customer_demo(port: int, environment: Mapping[str, str]) -> bool:
    if platform.system() != "Darwin":
        print("FAIL browser_open: Automatic opening is supported only by the macOS launcher")
        return False
    opener = Path("/usr/bin/open")
    if not opener.is_file():
        print("FAIL browser_open: The reviewed macOS open utility is unavailable")
        return False
    url = f"http://127.0.0.1:{port}/customer-demo/"
    result = _execute([str(opener), url], env=environment, timeout=15)
    if result.returncode != 0:
        print("FAIL browser_open: Open the displayed loopback customer-demo URL manually")
        return False
    print("PASS browser_open: Customer demo opened after local health checks")
    return True


def _start_demo_server(
    runtime_python: Path,
    *,
    port: int,
    environment: Mapping[str, str],
    diagnostics: DemoLaunchDiagnostics | None = None,
) -> subprocess.Popen[bytes]:
    # The executable and argument vector are fixed repository-local values; no shell is used.
    child = subprocess.Popen(  # noqa: S603  # nosec B603
        [
            str(runtime_python),
            str(MANAGE_PATH),
            "runserver",
            f"127.0.0.1:{port}",
            "--noreload",
        ],
        cwd=REPOSITORY_ROOT,
        env=dict(environment),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE if diagnostics is not None else subprocess.DEVNULL,
        stderr=subprocess.STDOUT if diagnostics is not None else subprocess.DEVNULL,
        start_new_session=False,
    )
    if diagnostics is not None:
        if child.stdout is None:
            _terminate_demo_server(child)
            _fail(
                "CARE4-DEMO-DIAGNOSTIC",
                "The supervised server output monitor could not be attached",
            )
        diagnostics.start(child.stdout)
    return child


def _demo_ready_requires_fixture_repair(result: ProcessResult) -> bool:
    """Return true only for known synthetic-fixture readiness failures."""

    repairable = {
        "audit",
        "data",
        "packages",
        "scenario_graphs",
        "shared_result",
        "text_path",
    }
    rendered = result.stdout.decode("utf-8", errors="replace")
    for line in rendered.splitlines():
        match = re.match(r"^(?:FAIL|UNAVAILABLE) ([A-Za-z0-9_]+):", line)
        if match is not None and match.group(1) in repairable:
            return True
    return False


def command_customer_demo_ready(_arguments: argparse.Namespace) -> int:
    """Run focused, non-release readiness checks for the isolated customer demo."""

    _select_customer_demo_data_root(allow_create=False)
    values = _load_secrets(required=True)
    runtime_python = _require_runtime_python()
    environment = _runtime_environment(
        values,
        settings_module="care4.settings.customer_demo",
        extra={"CARE4_LOOPBACK_PORT": os.environ.get("CARE4_LOOPBACK_PORT", "8010")},
    )
    commands = (
        (
            "django_system_check",
            [str(runtime_python), str(MANAGE_PATH), "check"],
        ),
        (
            "migration_consistency",
            [str(runtime_python), str(MANAGE_PATH), "migrate", "--check"],
        ),
        (
            "model_migration_freshness",
            [
                str(runtime_python),
                str(MANAGE_PATH),
                "makemigrations",
                "--check",
                "--dry-run",
            ],
        ),
        (
            "customer_fixtures",
            [str(runtime_python), str(MANAGE_PATH), "customer_demo_ready"],
        ),
    )
    failed = False
    for label, command in commands:
        result = _execute(command, env=environment, timeout=120)
        if result.returncode == 0 and not result.timed_out:
            print(f"PASS {label}: Ready")
        else:
            failed = True
            detail = _safe_output(result.stderr or result.stdout, limit=400)
            print(
                f"FAIL {label}: {detail or 'The focused customer-demo check failed safely'}",
                file=sys.stderr,
            )
    file_checks = (
        ("database", DATA_ROOT / "db.sqlite3"),
        ("bootstrap_credentials", CREDENTIALS_PATH),
        ("customer_credentials", DATA_ROOT / "customer-demo-credentials.txt"),
        ("local_stylesheet", REPOSITORY_ROOT / "static" / "css" / "care4.css"),
    )
    for label, path in file_checks:
        is_ready = (
            _private_nonempty_file_ready(path)
            if path.parent == DATA_ROOT
            else path.is_file() and path.stat().st_size > 0
        )
        if is_ready:
            print(f"PASS {label}: Ready")
        else:
            failed = True
            print(f"FAIL {label}: Required repository-local file is unavailable", file=sys.stderr)
    mode_ready = values["CARE4_OPERATIONAL_MODE"].upper() == "DEMO"
    print(
        f"{'PASS' if mode_ready else 'FAIL'} operational_mode: "
        f"{'Synthetic local DEMO mode' if mode_ready else 'DEMO mode is required'}"
    )
    if not mode_ready:
        failed = True
    print("PASS network_scope: Customer demo is configured for numeric loopback HTTP only")
    print("INTERVIEW-ONLY • LOCAL SYNTHETIC DATA • NOT A RELEASE OR PAYMENT SYSTEM")
    return 1 if failed else 0


def command_demo(arguments: argparse.Namespace) -> int:
    """Prepare the owned synthetic runtime and supervise one loopback demo server."""

    focused_interview = bool(getattr(arguments, "focused_interview", False))
    customer_demo = bool(getattr(arguments, "customer_demo", False))
    if customer_demo:
        _select_customer_demo_data_root(allow_create=True)
    else:
        _select_interview_data_root(allow_create=True)
    _ensure_runtime_tree()
    diagnostics = DemoLaunchDiagnostics.create()
    print(f"Sanitized diagnostics: {_relative(diagnostics.path)}")
    if SECRETS_PATH.exists():
        existing_values = _load_secrets(required=True)
        if existing_values["CARE4_OPERATIONAL_MODE"].upper() != "DEMO":
            _fail(
                "CARE4-DEMO-MODE",
                "The selected interview runtime is not configured for DEMO mode",
            )
    if _demo_installation_needs_bootstrap():
        print("SETUP isolated synthetic interview runtime requires safe bootstrap")
        bootstrap_result = command_bootstrap(argparse.Namespace())
        if bootstrap_result != 0:
            diagnostics.record(
                "BOOTSTRAP_FAILED",
                "Repository-local bootstrap did not complete.",
                failure_code="CARE4-DEMO-BOOTSTRAP",
            )
            return bootstrap_result
    else:
        print(
            "PASS existing repository-local environment and "
            f"{'customer demo' if customer_demo else 'interview'} runtime preserved"
        )

    if customer_demo:
        provisioned = _invoke_management(
            "provision_customer_demo",
            timeout=300,
            settings_module="care4.settings.customer_demo",
            extra_environment={"CARE4_LOOPBACK_PORT": str(arguments.port)},
        )
        if provisioned != 0:
            diagnostics.record(
                "CUSTOMER_PROVISION_FAILED",
                "The isolated synthetic customer fixtures or credentials were unavailable.",
                failure_code="CARE4-CUSTOMER-DEMO-PROVISION",
            )
            _fail(
                "CARE4-CUSTOMER-DEMO-PROVISION",
                "Customer-demo provisioning failed without changing the interview runtime",
            )

    values = _load_secrets(required=True)
    runtime_python = _require_runtime_python()
    settings_module = (
        "care4.settings.customer_demo" if customer_demo else "care4.settings.development"
    )
    environment = _runtime_environment(values, settings_module=settings_module)
    readiness_command = (
        "customer-demo-ready"
        if customer_demo
        else ("interview-demo-ready" if focused_interview else "demo-ready")
    )
    if focused_interview:
        print("INTERVIEW-ONLY • LOCAL SYNTHETIC DATA • RELEASE VERIFICATION DEFERRED")
    ready = _execute(
        [str(runtime_python), str(SCRIPT_PATH), readiness_command],
        env=environment,
        timeout=180,
    )
    _echo_process_result(ready)
    if ready.returncode != 0:
        if _demo_ready_requires_fixture_repair(ready):
            print("REPAIR reconciling only stable synthetic fixture identifiers")
            seeded = _invoke_management("seed_demo", timeout=300)
            if seeded != 0:
                diagnostics.record(
                    "FIXTURE_REPAIR_FAILED",
                    "The bounded synthetic fixture repair did not complete.",
                    failure_code="CARE4-DEMO-SEED",
                )
                _fail("CARE4-DEMO-SEED", "Safe synthetic fixture repair failed")
            ready = _execute(
                [str(runtime_python), str(SCRIPT_PATH), readiness_command],
                env=environment,
                timeout=180,
            )
            _echo_process_result(ready)
        if ready.returncode != 0:
            diagnostics.record(
                "PREFLIGHT_FAILED",
                "The non-destructive interview preflight did not pass.",
                failure_code="CARE4-DEMO-NOT-READY",
            )
            _fail(
                "CARE4-DEMO-NOT-READY",
                "Interview readiness did not pass; no unrelated runtime mutation was attempted",
            )

    if not customer_demo and DATA_ROOT == DEFAULT_INTERVIEW_DATA_ROOT:
        if _invoke_management("provision_interview_login", timeout=60) != 0:
            _fail("CARE4-INTERVIEW-LOGIN", "The fictional interview login could not be prepared")

    requested_port = _port_argument(str(arguments.port))
    requested_status = _loopback_port_status(requested_port)
    if requested_status.code == "OCCUPIED":
        existing = (
            _customer_demo_server_readiness(requested_port)
            if customer_demo
            else _demo_server_readiness(requested_port)
        )
        existing_description = (
            "a healthy Care4 demo" if existing.ready else "another or unhealthy local process"
        )
        print(
            f"NOTE port {requested_port} already serves {existing_description}; "
            "it will be left untouched"
        )
    try:
        port = (
            _choose_customer_demo_port(requested_port)
            if customer_demo
            else _choose_demo_port(requested_port)
        )
    except OperatorError as exc:
        diagnostics.record(
            "LOOPBACK_PORT_FAILED",
            str(exc),
            failure_code=exc.code,
        )
        raise
    if port != requested_port:
        print(f"NOTE port {requested_port} is occupied; using loopback port {port}")
    environment = dict(environment)
    environment["CARE4_LOOPBACK_PORT"] = str(port)
    child = _start_demo_server(
        runtime_python,
        port=port,
        environment=environment,
        diagnostics=diagnostics,
    )
    prior_handlers: dict[signal.Signals, Any] = {}
    browser_gate_failed = False

    def stop_handler(_signum: int, _frame: FrameType | None) -> None:
        raise KeyboardInterrupt

    try:
        for selected_signal in (signal.SIGINT, signal.SIGTERM):
            prior_handlers[selected_signal] = signal.getsignal(selected_signal)
            signal.signal(selected_signal, stop_handler)
        try:
            readiness = _wait_for_demo_server(
                child,
                port=port,
                diagnostics=diagnostics,
                readiness_check=(
                    _customer_demo_server_readiness if customer_demo else _demo_server_readiness
                ),
            )
            if not readiness:
                failure_code = getattr(readiness, "failure_code", "CARE4-DEMO-HEALTH")
                failure_detail = getattr(
                    readiness,
                    "detail",
                    "The supervised loopback server did not pass readiness checks.",
                )
                diagnostics.record(
                    "SERVER_READINESS_FAILED",
                    failure_detail,
                    failure_code=failure_code,
                )
                _fail(
                    failure_code,
                    f"{failure_detail} See {_relative(diagnostics.path)} for sanitized diagnostics",
                )
            destination_url = (
                f"http://127.0.0.1:{port}/customer-demo/"
                if customer_demo
                else f"http://127.0.0.1:{port}/presenter/"
            )
            route_label = "customer hub" if customer_demo else "Presenter Hub"
            print(f"PASS local server health, static files, {route_label}, and sign-in routes")
            print(f"{'Customer demo' if customer_demo else 'Presenter Hub'}: {destination_url}")
            print("DEMO • FICTIONAL DATA ONLY • local authoritative text path available")
            if bool(arguments.open_browser):
                browser_gate_failed = not (
                    _open_customer_demo(port, environment)
                    if customer_demo
                    else _open_presenter_hub(port, environment)
                )
                if browser_gate_failed:
                    diagnostics.record(
                        "BROWSER_OPEN_FAILED",
                        "The fixed macOS browser-open command did not complete.",
                        failure_code="CARE4-DEMO-BROWSER-OPEN",
                    )
                else:
                    post_open = (
                        _customer_demo_server_readiness(port)
                        if customer_demo
                        else _demo_server_readiness(port)
                    )
                    if child.poll() is not None or not post_open.ready:
                        diagnostics.record(
                            "POST_OPEN_READINESS_FAILED",
                            "The server stopped or failed a route check immediately after "
                            "browser open.",
                            failure_code="CARE4-DEMO-POST-OPEN",
                        )
                        _fail(
                            "CARE4-DEMO-POST-OPEN",
                            "The server did not remain ready immediately after opening the browser",
                        )
                    diagnostics.record(
                        "BROWSER_OPEN_PASS",
                        (
                            "The customer hub was opened and live readiness still passed."
                            if customer_demo
                            else "The Presenter Hub was opened and live readiness still passed."
                        ),
                    )
            else:
                print("NOTE browser_open: Disabled; open the displayed loopback URL manually")
            print("Stop the server with Ctrl-C.")
            child.wait()
            diagnostics.join()
            _fail(
                "CARE4-DEMO-SERVER-EXIT",
                "The local server stopped without an operator interrupt",
            )
        except KeyboardInterrupt:
            if not _terminate_demo_server(child):
                _fail(
                    "CARE4-DEMO-SHUTDOWN",
                    "The local server did not stop after bounded terminate and kill attempts",
                )
            diagnostics.join()
            diagnostics.record("SERVER_STOPPED", "The operator stopped the local Care4 server.")
            print("PASS local Care4 demo server stopped")
            return 1 if browser_gate_failed else 0
    finally:
        _terminate_demo_server(child)
        diagnostics.join()
        for selected_signal, prior_handler in prior_handlers.items():
            signal.signal(selected_signal, prior_handler)


def command_interview_demo_ready(arguments: argparse.Namespace) -> int:
    """Run the explicitly scoped interview-only gate without a release claim."""

    arguments.focused_interview = True
    return command_demo_ready(arguments)


def command_interview_demo_now(arguments: argparse.Namespace) -> int:
    """Launch the explicitly scoped interview-only synthetic demo."""

    arguments.focused_interview = True
    return command_demo(arguments)


def command_customer_demo(arguments: argparse.Namespace) -> int:
    """Launch the isolated loopback-only synthetic customer sandbox."""

    arguments.customer_demo = True
    arguments.focused_interview = True
    return command_demo(arguments)


def _display_command(command: Sequence[str], environment_labels: Sequence[str] = ()) -> str:
    rendered: list[str] = []
    for item in command:
        try:
            relative = Path(item).relative_to(REPOSITORY_ROOT)
        except (ValueError, OSError):
            rendered.append(item)
        else:
            rendered.append(relative.as_posix())
    command_text = subprocess.list2cmdline(rendered) if os.name == "nt" else shlex.join(rendered)
    if environment_labels:
        return f"{' '.join(environment_labels)} {command_text}"
    return command_text


def _output_summary(raw: bytes) -> tuple[str, str]:
    digest = hashlib.sha256(raw, usedforsecurity=True).hexdigest()
    if not raw:
        return "No output captured.", digest
    summary = (
        f"Captured {len(raw)} byte(s); SHA-256 {digest}. "
        "Output text withheld from the report by privacy policy."
    )
    return summary[:MAX_CAPTURE_SUMMARY_BYTES], digest


def _strict_safe_metrics_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate safe-metrics key")
        result[key] = value
    return result


def _bounded_integer(value: object, *, maximum: int = 100_000) -> bool:
    return type(value) is int and 0 <= value <= maximum


def _safe_sharded_metrics_summary(raw: bytes) -> str | None:
    try:
        decoded = raw.decode("ascii", errors="strict")
    except UnicodeDecodeError:
        return None
    candidates = [
        line.removeprefix(SAFE_SHARD_METRICS_PREFIX)
        for line in decoded.splitlines()
        if line.startswith(SAFE_SHARD_METRICS_PREFIX)
    ]
    if len(candidates) != 1 or len(candidates[0]) > 32_768:
        return None
    try:
        payload = json.loads(candidates[0], object_pairs_hook=_strict_safe_metrics_object)
    except (json.JSONDecodeError, ValueError):
        return None
    if not isinstance(payload, dict) or set(payload) != {
        "discovered_modules",
        "discovered_tests",
        "inventory_sha256",
        "receipt_count",
        "schema_version",
        "shards",
        "skipped",
        "tests_run",
    }:
        return None
    if (
        payload.get("schema_version") != "1.0"
        or not _bounded_integer(payload.get("discovered_modules"), maximum=10_000)
        or not _bounded_integer(payload.get("discovered_tests"))
        or not _bounded_integer(payload.get("receipt_count"), maximum=4)
        or not _bounded_integer(payload.get("skipped"))
        or not _bounded_integer(payload.get("tests_run"))
        or not isinstance(payload.get("inventory_sha256"), str)
        or re.fullmatch(r"[a-f0-9]{64}", payload["inventory_sha256"]) is None
    ):
        return None
    shards = payload.get("shards")
    if not isinstance(shards, list) or len(shards) != 4:
        return None
    validated_shards: list[dict[str, object]] = []
    for shard in shards:
        if not isinstance(shard, dict) or set(shard) != {
            "errors",
            "failing_test_ids",
            "failing_test_ids_truncated",
            "failures",
            "index",
            "planned_tests",
            "retry_modules",
            "retry_modules_truncated",
            "skipped",
            "status",
            "tests_run",
            "unexpected_successes",
        }:
            return None
        if (
            not _bounded_integer(shard.get("index"), maximum=4)
            or not 1 <= shard["index"] <= 4
            or not _bounded_integer(shard.get("planned_tests"))
            or shard.get("status") not in {"PASS", "SKIPPED", "FAIL", "TIMED_OUT"}
            or type(shard.get("failing_test_ids_truncated")) is not bool
            or type(shard.get("retry_modules_truncated")) is not bool
        ):
            return None
        nullable_counts = (
            shard.get("errors"),
            shard.get("failures"),
            shard.get("skipped"),
            shard.get("tests_run"),
            shard.get("unexpected_successes"),
        )
        if any(value is not None and not _bounded_integer(value) for value in nullable_counts):
            return None
        retry_modules = shard.get("retry_modules")
        failing_ids = shard.get("failing_test_ids")
        if (
            not isinstance(retry_modules, list)
            or len(retry_modules) > 16
            or any(
                not isinstance(module, str)
                or len(module) > 200
                or SAFE_TEST_MODULE.fullmatch(module) is None
                for module in retry_modules
            )
            or retry_modules != sorted(set(retry_modules))
            or not isinstance(failing_ids, list)
            or len(failing_ids) > 16
            or any(
                not isinstance(test_id, str)
                or len(test_id) > 512
                or SAFE_TEST_ID.fullmatch(test_id) is None
                for test_id in failing_ids
            )
            or failing_ids != sorted(set(failing_ids))
        ):
            return None
        receipt_counts = (
            shard["errors"],
            shard["failures"],
            shard["skipped"],
            shard["tests_run"],
            shard["unexpected_successes"],
        )
        has_receipt = shard["tests_run"] is not None
        if any((value is None) == has_receipt for value in receipt_counts):
            return None
        if has_receipt:
            planned = cast(int, shard["planned_tests"])
            tests_run = cast(int, shard["tests_run"])
            skipped = cast(int, shard["skipped"])
            failures = cast(int, shard["failures"])
            errors = cast(int, shard["errors"])
            unexpected = cast(int, shard["unexpected_successes"])
            if tests_run > planned or skipped > planned:
                return None
            if shard["status"] == "PASS" and (
                tests_run != planned or skipped or failures or errors or unexpected
            ):
                return None
            if shard["status"] == "SKIPPED" and (
                failures or errors or unexpected or (not skipped and tests_run == planned)
            ):
                return None
        elif shard["status"] not in {"FAIL", "TIMED_OUT"}:
            return None
        if shard["status"] not in {"FAIL", "TIMED_OUT"} and (retry_modules or failing_ids):
            return None
        validated_shards.append(shard)
    if [shard["index"] for shard in validated_shards] != [1, 2, 3, 4]:
        return None
    if payload["discovered_tests"] != sum(
        cast(int, shard["planned_tests"]) for shard in validated_shards
    ):
        return None
    receipts = [shard for shard in validated_shards if shard["tests_run"] is not None]
    if (
        payload["receipt_count"] != len(receipts)
        or payload["tests_run"] != sum(cast(int, shard["tests_run"]) for shard in receipts)
        or payload["skipped"] != sum(cast(int, shard["skipped"]) for shard in receipts)
    ):
        return None
    shard_status_parts: list[str] = []
    for shard in validated_shards:
        display_tests_run = shard["tests_run"] if shard["tests_run"] is not None else "?"
        display_skipped = shard["skipped"] if shard["skipped"] is not None else "?"
        shard_status_parts.append(
            f"{shard['index']}={shard['status']} {display_tests_run}/{shard['planned_tests']} "
            f"skipped={display_skipped}"
        )
    shard_status = ", ".join(shard_status_parts)
    actionable: list[str] = []
    for shard in validated_shards:
        if shard["retry_modules"]:
            suffix = ",..." if shard["retry_modules_truncated"] else ""
            retry_modules = cast(list[str], shard["retry_modules"])
            actionable.append(
                f"shard {shard['index']} retry modules={','.join(retry_modules)}{suffix}"
            )
        if shard["failing_test_ids"]:
            suffix = ",..." if shard["failing_test_ids_truncated"] else ""
            failing_test_ids = cast(list[str], shard["failing_test_ids"])
            actionable.append(
                f"shard {shard['index']} failing tests={','.join(failing_test_ids)}{suffix}"
            )
    summary = (
        f"Django inventory: {payload['discovered_tests']} test(s) in "
        f"{payload['discovered_modules']} module(s), SHA-256 {payload['inventory_sha256']}. "
        f"Runner events: {payload['tests_run']}; skip events: {payload['skipped']}; "
        f"receipts: {payload['receipt_count']}/4. Shards: {shard_status}."
    )
    if actionable:
        summary = f"{summary} {'; '.join(actionable)}."
    return summary[:MAX_CAPTURE_SUMMARY_BYTES]


def _safe_coverage_summary(raw: bytes) -> str | None:
    try:
        lines = raw.decode("ascii", errors="strict").splitlines()
    except UnicodeDecodeError:
        return None
    matches = [SAFE_COVERAGE_TOTAL.fullmatch(line.strip()) for line in lines]
    totals = [match for match in matches if match is not None]
    if len(totals) != 1:
        return None
    values = totals[0].groupdict()
    return (
        f"Coverage total: {values['percent']}% "
        f"(statements={values['statements']}, missing={values['missing']}, "
        f"branches={values['branches']}, partial={values['partial']})."
    )


def _verification_command(
    command: Sequence[str],
    *,
    environment: Mapping[str, str],
    display: str | None = None,
    timeout: int = COMMAND_TIMEOUT_SECONDS,
    unavailable_exit_codes: frozenset[int] = frozenset(),
    timed_out_exit_codes: frozenset[int] = frozenset(),
    safe_stdout_kind: str | None = None,
    graceful_timeout: bool = False,
) -> VerificationResult:
    if safe_stdout_kind not in {None, "django_shards", "coverage_total"}:
        _fail("CARE4-VERIFICATION-SUMMARY", "Unsupported safe verification summary kind")
    result = (
        _execute_with_graceful_timeout(command, env=environment, timeout=timeout)
        if graceful_timeout
        else _execute(command, env=environment, timeout=timeout)
    )
    stdout_summary, stdout_digest = _output_summary(result.stdout)
    stderr_summary, stderr_digest = _output_summary(result.stderr)
    structured_summary: str | None = None
    if safe_stdout_kind == "django_shards":
        structured_summary = _safe_sharded_metrics_summary(result.stdout)
    elif safe_stdout_kind == "coverage_total":
        structured_summary = _safe_coverage_summary(result.stdout)
    evidence_invalid = (
        safe_stdout_kind is not None
        and not result.timed_out
        and result.returncode == 0
        and structured_summary is None
    )
    if structured_summary is not None:
        stdout_summary = structured_summary
    elif evidence_invalid:
        stdout_summary = "Required safe structured command evidence was absent or malformed."
    if result.timed_out or result.returncode in timed_out_exit_codes:
        status = "TIMED_OUT"
        exit_code: int | None = None
    else:
        if evidence_invalid:
            status = "FAIL"
        elif result.returncode == 0:
            status = "PASS"
        elif result.returncode in unavailable_exit_codes:
            status = "UNAVAILABLE"
        else:
            status = "FAIL"
        exit_code = (
            min(128 + abs(result.returncode), 255)
            if result.returncode < 0
            else min(result.returncode, 255)
        )
    record: dict[str, object] = {
        "command": display or _display_command(command),
        "status": status,
        "exit_code": exit_code,
        "duration_seconds": round(min(result.duration_seconds, 86_400), 6),
        "stdout_summary": stdout_summary,
        "stderr_summary": stderr_summary,
    }
    return VerificationResult(record, stdout_digest, stderr_digest)


def _git_metadata() -> dict[str, object]:
    repository_result = _execute(
        ["git", "rev-parse", "--is-inside-work-tree"],
        timeout=30,
    )
    if (
        repository_result.returncode != 0
        or repository_result.stdout.decode("ascii", errors="ignore").strip() != "true"
    ):
        return {
            "availability": "UNAVAILABLE",
            "reason": "Git metadata is absent or unreadable; archive provenance only.",
            "commit": "UNAVAILABLE",
            "dirty": None,
            "changed_path_count": None,
        }
    commit_result = _execute(["git", "rev-parse", "--verify", "HEAD"], timeout=30)
    candidate = commit_result.stdout.decode("ascii", errors="ignore").strip().casefold()
    commit = candidate if re.fullmatch(r"[a-f0-9]{40}", candidate) else "UNBORN"
    status_result = _execute(
        ["git", "status", "--porcelain=v1", "--untracked-files=all"],
        timeout=30,
    )
    if status_result.returncode != 0:
        return {
            "availability": "UNAVAILABLE",
            "reason": "Git exists, but working-tree status could not be read.",
            "commit": commit,
            "dirty": None,
            "changed_path_count": None,
        }
    lines = [line for line in status_result.stdout.splitlines() if line.strip()]
    return {
        "availability": "PASS",
        "reason": "Git HEAD and working-tree status were read from this checkout.",
        "commit": commit,
        "dirty": bool(lines),
        "changed_path_count": len(lines),
    }


def _dependency_versions(
    runtime_python: Path, locked: Mapping[str, tuple[str, str]]
) -> tuple[list[dict[str, str]], list[str]]:
    expected_names = [display for display, _version in locked.values()]
    probe = (
        "import importlib.metadata as m,json,sys;"
        "names=json.loads(sys.argv[1]);"
        "result=[];"
        "\nfor name in names:\n"
        " try: version=m.version(name)\n"
        " except m.PackageNotFoundError: version='UNAVAILABLE'\n"
        " result.append({'name':name,'version':version})\n"
        "print(json.dumps(result,sort_keys=True))"
    )
    result = _execute(
        [str(runtime_python), "-c", probe, json.dumps(expected_names)],
        env=_base_process_environment(offline=True),
        timeout=60,
    )
    if result.returncode != 0:
        return [], ["Dependency-version metadata could not be collected."]
    try:
        parsed = json.loads(result.stdout.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return [], ["Dependency-version metadata was malformed."]
    versions: list[dict[str, str]] = []
    missing: list[str] = []
    if not isinstance(parsed, list):
        return [], ["Dependency-version metadata had an unexpected shape."]
    for item in parsed:
        if not isinstance(item, dict):
            continue
        name = item.get("name")
        version = item.get("version")
        if isinstance(name, str) and isinstance(version, str):
            versions.append({"name": name, "version": version})
            if version == "UNAVAILABLE":
                missing.append(name)
    limitations = [f"Dependency metadata unavailable for {name}." for name in sorted(missing)]
    return sorted(versions, key=lambda item: item["name"].casefold()), limitations


def _atomic_write_report(report: Mapping[str, object]) -> None:
    content = (
        json.dumps(
            report,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            indent=2,
        ).encode("utf-8")
        + b"\n"
    )
    temporary = _write_private_temp(content, prefix="verification-report-")
    try:
        os.replace(temporary, VERIFICATION_REPORT_PATH)
        if os.name != "nt":
            VERIFICATION_REPORT_PATH.chmod(0o600)
    except Exception:
        try:
            temporary.unlink()
        except OSError:
            pass
        raise


def _validate_verification_report(report: Mapping[str, object]) -> None:
    _prepare_repository_imports()
    try:
        import django

        django.setup()
        from care4.json_tools import validate_schema

        validate_schema(dict(report), "verification_report")
    except Exception as exc:
        _fail(
            "CARE4-VERIFICATION-SCHEMA",
            f"Verification report failed local schema validation ({type(exc).__name__})",
        )


def command_verify(_arguments: argparse.Namespace) -> int:
    _ensure_runtime_tree()
    values = _load_secrets(required=True)
    runtime_python = _require_runtime_python()
    if not _in_runtime_venv():
        child_result = _execute(
            [str(runtime_python), str(SCRIPT_PATH), "verify"],
            env=_runtime_environment(values),
            timeout=VERIFY_REEXEC_TIMEOUT_SECONDS,
        )
        _echo_process_result(child_result)
        return child_result.returncode
    locked = _read_lock()
    environment = _runtime_environment(values)
    verification_work = Path(tempfile.mkdtemp(prefix="verify-work-", dir=TMP_ROOT))
    isolated = verification_work / "fresh-data"
    isolated.mkdir(mode=0o700)
    environment["TMPDIR"] = str(verification_work)
    environment["TEMP"] = str(verification_work)
    environment["TMP"] = str(verification_work)
    environment["COVERAGE_FILE"] = str(verification_work / "coverage-data")
    environment["MYPY_CACHE_DIR"] = str(verification_work / "mypy-cache")
    environment["RUFF_CACHE_DIR"] = str(verification_work / "ruff-cache")
    environment["PYTHONPYCACHEPREFIX"] = str(verification_work / "pycache")
    if os.name != "nt":
        verification_work.chmod(0o700)
        isolated.chmod(0o700)
    isolated_environment = dict(environment)
    isolated_environment["CARE4_DATA_ROOT"] = str(isolated)
    test_shard_root = verification_work / "django-test-shards"
    test_environment = dict(environment)
    test_environment.pop("CARE4_MASTER_KEY_V1", None)
    test_environment.pop("DJANGO_SECRET_KEY", None)
    test_environment.update(
        {
            "CARE4_ALLOW_UNSAFE_BIND": "false",
            "CARE4_BUILD_ID": "care4-local-verification-shards",
            "CARE4_DEBUG": "false",
            "CARE4_OPERATIONAL_MODE": "DEMO",
            "CARE4_ROUTINE_RECORDING_ENABLED": "false",
            "DJANGO_SETTINGS_MODULE": "care4.settings.test",
            "PYTHONHASHSEED": "0",
        }
    )
    test_environment["CARE4_DATA_ROOT"] = str(test_shard_root / "inventory-data")
    test_environment["CARE4_TEST_SHARD_ROOT"] = str(test_shard_root)
    production_check_environment = dict(environment)
    production_check_environment.update(
        {
            "CARE4_ALLOWED_HOST": "care4.local",
            "CARE4_DEBUG": "false",
            "DJANGO_SETTINGS_MODULE": "care4.settings.production",
        }
    )
    python = str(runtime_python)
    manage = str(MANAGE_PATH)
    sharded_test_command = [
        python,
        "scripts/run_django_test_shards.py",
        "--shards=4",
        "--settings=care4.settings.test",
    ]
    specifications: list[tuple[list[str], dict[str, str], str | None, int, frozenset[int]]] = [
        (
            [python, "-m", "compileall", "-q", "care4", "apps", "scripts"],
            environment,
            None,
            180,
            frozenset(),
        ),
        ([python, manage, "check"], environment, None, 180, frozenset()),
        (
            [
                python,
                manage,
                "check",
                "--deploy",
                "--settings=care4.settings.production",
            ],
            production_check_environment,
            _display_command(
                [
                    python,
                    manage,
                    "check",
                    "--deploy",
                    "--settings=care4.settings.production",
                ],
                (
                    "CARE4_ALLOWED_HOST=<verification-only>",
                    "CARE4_DEBUG=false",
                ),
            ),
            180,
            frozenset(),
        ),
        (
            [python, manage, "makemigrations", "--check", "--dry-run"],
            environment,
            None,
            180,
            frozenset(),
        ),
        (
            [python, manage, "migrate", "--noinput"],
            isolated_environment,
            _display_command(
                [python, manage, "migrate", "--noinput"],
                ("CARE4_DATA_ROOT=<isolated-private-temp>",),
            ),
            300,
            frozenset(),
        ),
        ([python, "-m", "coverage", "erase"], environment, None, 60, frozenset()),
        (
            sharded_test_command,
            test_environment,
            _display_command(
                sharded_test_command,
                (
                    "CARE4_DATA_ROOT=<isolated-test-inventory>",
                    "CARE4_TEST_SHARD_ROOT=<four-isolated-private-shards>",
                    "COVERAGE_FILE=<combined-private-temp>",
                ),
            ),
            SHARDED_SUITE_TIMEOUT_SECONDS,
            frozenset(),
        ),
        (
            [
                python,
                "-m",
                "coverage",
                "report",
                "--precision=2",
                "--fail-under=80",
            ],
            environment,
            None,
            120,
            frozenset(),
        ),
        ([python, "-m", "ruff", "format", "--check", "."], environment, None, 180, frozenset()),
        ([python, "-m", "ruff", "check", "."], environment, None, 180, frozenset()),
        (
            [python, "-m", "mypy", "care4", "apps", "scripts"],
            environment,
            None,
            600,
            frozenset(),
        ),
        (
            [python, "-m", "bandit", "-q", "-r", "care4", "apps", "scripts"],
            environment,
            None,
            300,
            frozenset(),
        ),
        ([python, "-m", "pip", "check"], environment, None, 120, frozenset()),
        ([python, "scripts/check_project_metadata.py"], environment, None, 180, frozenset()),
        (
            [python, "scripts/check_browser_js.py"],
            environment,
            None,
            180,
            frozenset({2}),
        ),
        ([python, "scripts/check_source_hygiene.py"], environment, None, 180, frozenset()),
        (
            [python, "scripts/check_source_archive.py", "check"],
            environment,
            None,
            180,
            frozenset(),
        ),
        ([python, "scripts/check_licenses.py"], environment, None, 180, frozenset()),
        ([python, "scripts/check_schemas.py"], environment, None, 180, frozenset()),
        (
            [python, "scripts/check_forbidden_capabilities.py"],
            environment,
            None,
            180,
            frozenset(),
        ),
        (
            [python, "scripts/check_sensitive_data_policy.py"],
            environment,
            None,
            180,
            frozenset(),
        ),
        ([python, "scripts/check_docs.py"], environment, None, 180, frozenset()),
        ([python, "scripts/care4.py", "doctor"], environment, None, 180, frozenset()),
        ([python, "scripts/demo_smoke.py"], environment, None, 300, frozenset()),
        ([python, manage, "verify_audit"], environment, None, 180, frozenset()),
        ([python, manage, "verify_package"], environment, None, 180, frozenset()),
        (
            [python, "scripts/privacy_smoke.py"],
            isolated_environment,
            _display_command(
                [python, "scripts/privacy_smoke.py"],
                ("CARE4_DATA_ROOT=<isolated-private-temp>",),
            ),
            300,
            frozenset(),
        ),
        ([python, manage, "enforce_retention"], environment, None, 180, frozenset()),
        ([python, "scripts/determinism_check.py"], environment, None, 180, frozenset()),
        ([python, "scripts/determinism_check.py"], environment, None, 180, frozenset()),
        (["git", "diff", "--check"], environment, None, 120, frozenset({127, 128, 129})),
    ]
    command_results: list[VerificationResult] = []
    cleanup_failed = False
    try:
        for (
            command,
            command_environment,
            display,
            timeout,
            unavailable_codes,
        ) in specifications:
            if command == ["git", "diff", "--check"]:
                print(
                    "NOTE git diff --check covers tracked differences only; "
                    "check_source_hygiene.py independently covers intended untracked source.",
                    flush=True,
                )
            print(f"RUN {display or _display_command(command)}", flush=True)
            verification_result = _verification_command(
                command,
                environment=command_environment,
                display=display,
                timeout=timeout,
                unavailable_exit_codes=unavailable_codes,
                timed_out_exit_codes=(
                    frozenset({SHARDED_SUITE_TIMED_OUT_EXIT})
                    if command == sharded_test_command
                    else frozenset()
                ),
                safe_stdout_kind=(
                    "django_shards"
                    if command == sharded_test_command
                    else "coverage_total"
                    if command[:4] == [python, "-m", "coverage", "report"]
                    else None
                ),
                graceful_timeout=command == sharded_test_command,
            )
            print(
                f"{verification_result.record['status']} {verification_result.record['command']}",
                flush=True,
            )
            command_results.append(verification_result)
    finally:
        try:
            shutil.rmtree(verification_work)
        except OSError:
            cleanup_failed = True
        if verification_work.exists():
            cleanup_failed = True
    if cleanup_failed:
        empty_digest = hashlib.sha256(b"", usedforsecurity=True).hexdigest()
        cleanup_record: dict[str, object] = {
            "command": "remove verifier-owned private temporary work tree",
            "status": "FAIL",
            "exit_code": 1,
            "duration_seconds": 0.0,
            "stdout_summary": "No output captured.",
            "stderr_summary": "Private verifier temporary state could not be removed completely.",
        }
        command_results.append(VerificationResult(cleanup_record, empty_digest, empty_digest))
        print("FAIL remove verifier-owned private temporary work tree", flush=True)
    deterministic_results = [
        result
        for result in command_results
        if str(result.record.get("command", "")).endswith("scripts/determinism_check.py")
    ]
    if len(deterministic_results) == 2:
        first, second = deterministic_results
        if (
            first.record["status"] == "PASS"
            and second.record["status"] == "PASS"
            and (
                first.stdout_digest != second.stdout_digest
                or first.stderr_digest != second.stderr_digest
            )
        ):
            second.record["status"] = "FAIL"
            second.record["stderr_summary"] = (
                "Repeated deterministic check output differed from the preceding run."
            )
    dependency_versions, metadata_limitations = _dependency_versions(runtime_python, locked)
    limitations = [
        "Verification is local and offline; it is not a production-readiness certification.",
        "Automated accessibility checks do not establish WCAG conformance.",
        "Clinical, psychometric, predictive, fairness, legal, security, accessibility, "
        "and design-partner evidence remain outstanding.",
        "git diff --check covers tracked differences only; the independent source-hygiene "
        "check covers intended source files while this repository remains untracked.",
        *metadata_limitations,
    ]
    browser_result = next(
        (
            result.record
            for result in command_results
            if isinstance(result.record.get("command"), str)
            and str(result.record["command"]).endswith("scripts/check_browser_js.py")
        ),
        None,
    )
    if browser_result is not None and browser_result["status"] == "UNAVAILABLE":
        limitations.append(
            "Node.js was unavailable, so Stage 2 JavaScript syntax and behavioral "
            "verification remains incomplete."
        )
    if not _python_minor_execution_available(3, 14):
        limitations.append(
            "Python 3.14 execution was unavailable; injected policy-boundary tests cover "
            "acceptance logic, but this suite ran on the recorded current interpreter."
        )
    overall = (
        "PASS"
        if command_results
        and all(result.record["status"] in {"PASS", "UNAVAILABLE"} for result in command_results)
        else "FAIL"
    )
    git_result = next(
        (
            result.record
            for result in command_results
            if result.record.get("command") == "git diff --check"
        ),
        None,
    )
    if git_result is not None and git_result["status"] == "UNAVAILABLE":
        limitations.append(
            "Git provenance and tracked-diff checks were unavailable; independent source "
            "hygiene still ran, but archive origin cannot be authenticated."
        )
    report: dict[str, object] = {
        "schema_version": "1.3",
        "verification_profile": "CARE4_COMPLETE_OFFLINE_V2",
        "required_checker_commands": [
            "scripts/check_project_metadata.py",
            "scripts/check_browser_js.py",
            "scripts/check_source_hygiene.py",
            "scripts/check_source_archive.py",
        ],
        "timestamp_utc": datetime.now(UTC)
        .isoformat(timespec="microseconds")
        .replace("+00:00", "Z"),
        "git": _git_metadata(),
        "python_version": platform.python_version(),
        "dependency_versions": dependency_versions,
        "commands": [result.record for result in command_results],
        "overall_result": overall,
        "limitations": sorted(set(limitations)),
        "sensitive_content_included": False,
    }
    os.environ.update(environment)
    _validate_verification_report(report)
    _atomic_write_report(report)
    print(f"{overall} verification report: {_relative(VERIFICATION_REPORT_PATH)}")
    return 0 if overall == "PASS" else 1


def command_seed_demo(_arguments: argparse.Namespace) -> int:
    return _invoke_management("seed_demo")


def command_reset_demo(_arguments: argparse.Namespace) -> int:
    reset_result = _invoke_management("reset_demo")
    if reset_result != 0:
        return reset_result
    credential_result = _invoke_management(
        "reset_bootstrap_credentials",
        ["--credentials-file", str(CREDENTIALS_PATH)],
        suppress_output=True,
    )
    if credential_result != 0:
        print(
            "FAIL explicit bootstrap-credential rotation did not complete; "
            "secret command output was suppressed",
            file=sys.stderr,
        )
        return credential_result
    membership_result = _invoke_management("seed_demo")
    if membership_result == 0:
        print(
            "PASS synthetic demo data and generated local bootstrap credentials reset; "
            "the new password was not printed"
        )
    return membership_result


def command_enforce_retention(_arguments: argparse.Namespace) -> int:
    return _invoke_management("enforce_retention")


def command_verify_audit(_arguments: argparse.Namespace) -> int:
    return _invoke_management("verify_audit")


def command_verify_package(arguments: argparse.Namespace) -> int:
    management_arguments: list[str] = []
    if arguments.package_id:
        management_arguments.extend(["--package-id", arguments.package_id])
    return _invoke_management("verify_package", management_arguments)


def command_rotate_tenant_key(arguments: argparse.Namespace) -> int:
    return _invoke_management(
        "rotate_tenant_key",
        [
            "--organization-id",
            arguments.organization_id,
            "--reason-code",
            arguments.reason_code,
        ],
    )


def _secret_input(prompt: str, environment_name: str | None) -> str:
    if environment_name is not None:
        if SAFE_ENV_NAME.fullmatch(environment_name) is None:
            _fail("CARE4-SECRET-ENV-NAME", "Secret environment-variable name is invalid")
        value = os.environ.get(environment_name)
        if not value:
            _fail("CARE4-SECRET-ENV-MISSING", "Requested secret environment variable is absent")
        return value
    try:
        return getpass.getpass(prompt)
    except (EOFError, KeyboardInterrupt):
        _fail("CARE4-SECRET-INPUT", "Secure secret input was cancelled or unavailable")


def command_rewrap_tenant_keys(arguments: argparse.Namespace) -> int:
    values = _load_secrets(required=True, allow_rewrap_pending=True)
    old_encoded = _secret_input(
        "Current master key (input hidden): ", arguments.old_key_environment
    )
    new_encoded = _secret_input("New master key (input hidden): ", arguments.new_key_environment)
    old_material = _decode_master_material(old_encoded)
    new_material = _decode_master_material(new_encoded)
    configured_material = _decode_master_material(values["CARE4_MASTER_KEY_V1"])
    if not hmac.compare_digest(old_material, configured_material):
        _fail("CARE4-REWRAP-OLD-KEY", "Supplied current key does not match local configuration")
    if hmac.compare_digest(old_material, new_material):
        _fail("CARE4-REWRAP-SAME-KEY", "New master key must differ from the current key")
    replacement_values = dict(values)
    replacement_values["CARE4_MASTER_KEY_V1"] = new_encoded
    pending_content = _serialize_secrets(replacement_values)
    if MASTER_REWRAP_PENDING_PATH.exists():
        existing_pending = _safe_read(
            MASTER_REWRAP_PENDING_PATH,
            maximum_bytes=MAX_CONFIG_BYTES,
        )
        if not hmac.compare_digest(existing_pending, pending_content):
            _fail(
                "CARE4-REWRAP-RECOVERY-MISMATCH",
                "The pending rewrap was created with different key material or configuration; "
                "supply the original exact inputs",
            )
    else:
        _write_exclusive_private(MASTER_REWRAP_PENDING_PATH, pending_content)
    result = _invoke_management(
        "rewrap_tenant_keys",
        extra_environment={
            "CARE4_OLD_MASTER_KEY": old_encoded,
            "CARE4_NEW_MASTER_KEY": new_encoded,
            "CARE4_MASTER_REWRAP_RECOVERY": "true",
        },
        suppress_output=True,
        timeout=600,
        allow_rewrap_pending=True,
    )
    if result != 0:
        _fail(
            "CARE4-REWRAP-FAILED",
            "Tenant-key rewrap did not complete. The restrictive recovery file was preserved; "
            "resume with the same exact old and new key material. Command output was suppressed.",
        )
    try:
        os.replace(MASTER_REWRAP_PENDING_PATH, SECRETS_PATH)
    except OSError:
        _fail(
            "CARE4-REWRAP-PROMOTION",
            "Tenant keys may already use the new master key, but configuration promotion "
            "failed. The recovery file was preserved; resume with the same exact inputs.",
        )
    if os.name != "nt":
        try:
            SECRETS_PATH.chmod(0o600)
        except OSError:
            _fail(
                "CARE4-REWRAP-PERMISSIONS",
                "The new master-key configuration is active, but restrictive file "
                "permissions could not be verified. Stop normal operation and secure "
                ".care4/secrets.env before continuing.",
            )
    print("PASS tenant keys rewrapped and local master-key configuration updated")
    return 0


def _validate_passphrase(value: str) -> str:
    if not 12 <= len(value) <= 1024:
        _fail("CARE4-EXPORT-PASSPHRASE", "Export passphrase must contain 12 to 1024 characters")
    if any(ord(character) < 0x20 for character in value):
        _fail("CARE4-EXPORT-PASSPHRASE", "Export passphrase contains a control character")
    return value


def command_export_assessment(arguments: argparse.Namespace) -> int:
    extra: dict[str, str] | None = None
    if arguments.export_format == "encrypted":
        supplied = _secret_input(
            "Export passphrase (input hidden): ", arguments.passphrase_environment
        )
        confirmation = supplied
        if arguments.passphrase_environment is None:
            confirmation = _secret_input("Confirm export passphrase: ", None)
        if not hmac.compare_digest(supplied, confirmation):
            _fail("CARE4-EXPORT-PASSPHRASE", "Export passphrases do not match")
        extra = {"CARE4_EXPORT_PASSPHRASE": _validate_passphrase(supplied)}
    else:
        print(
            "WARNING plaintext signed export is sensitive and leaves application-controlled "
            "retention and access controls"
        )
    return _invoke_management(
        "export_assessment",
        [
            "--assessment-id",
            arguments.assessment_id,
            "--format",
            arguments.export_format,
        ],
        extra_environment=extra,
    )


def command_delete_demo_data(_arguments: argparse.Namespace) -> int:
    return _invoke_management("delete_demo_data")


def _uuid_argument(value: str) -> str:
    try:
        return str(uuid.UUID(value))
    except (ValueError, AttributeError):
        raise argparse.ArgumentTypeError("must be a canonical UUID") from None


def _reason_argument(value: str) -> str:
    if SAFE_REASON_CODE.fullmatch(value) is None:
        raise argparse.ArgumentTypeError(
            "must be a 1-64 character code containing only letters, digits, or underscore"
        )
    return value


def _port_argument(value: str) -> int:
    try:
        port = int(value, 10)
    except ValueError:
        raise argparse.ArgumentTypeError("must be an integer") from None
    if not 1 <= port <= 65_535:
        raise argparse.ArgumentTypeError("must be between 1 and 65535")
    return port


def command_voice_lab(arguments: argparse.Namespace) -> int:
    """Run the isolated local enrollment without loading the care database or its keys."""
    node = shutil.which("node")
    if node is None:
        _fail("CARE4-VOICE-LAB-NODE", "Voice enrollment requires an installed Node.js runtime")
    server = _assert_repo_path(REPOSITORY_ROOT / "scripts" / "voice_lab_server.mjs")
    return _execute_interactive([node, str(server)], env=_base_process_environment(offline=True))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="care4",
        description="Operate the local-only Care4 synthetic pilot.",
    )
    subcommands = parser.add_subparsers(dest="command", required=True)

    lab = subcommands.add_parser("voice-lab", help="Open a private local voice enrollment")
    lab.set_defaults(handler=command_voice_lab)

    bootstrap = subcommands.add_parser(
        "bootstrap", help="Create or safely resume the local environment and synthetic demo"
    )
    bootstrap.set_defaults(handler=command_bootstrap)

    doctor = subcommands.add_parser(
        "doctor", help="Report bounded configuration and runtime diagnostics"
    )
    doctor.set_defaults(handler=command_doctor)

    demo_ready = subcommands.add_parser(
        "demo-ready",
        help="Run the fast read-only preflight for the selected synthetic interview demo",
    )
    demo_ready.set_defaults(handler=command_demo_ready)

    interview_demo_ready = subcommands.add_parser(
        "interview-demo-ready",
        help="Run the focused synthetic interview gate without claiming release readiness",
    )
    interview_demo_ready.set_defaults(handler=command_interview_demo_ready)

    customer_demo_ready = subcommands.add_parser(
        "customer-demo-ready",
        help="Run focused checks for the isolated synthetic customer sandbox",
    )
    customer_demo_ready.set_defaults(handler=command_customer_demo_ready)

    demo_freeze = subcommands.add_parser(
        "demo-freeze-check",
        help="Write or read-only verify the marker-owned synthetic demo freeze checkpoint",
    )
    demo_freeze_mode = demo_freeze.add_mutually_exclusive_group()
    demo_freeze_mode.add_argument(
        "--write",
        action="store_true",
        help="Replace the generated checkpoint only after all required readiness checks pass",
    )
    demo_freeze_mode.add_argument(
        "--check",
        action="store_true",
        help="Explicitly select the default read-only checkpoint verification mode",
    )
    demo_freeze.set_defaults(handler=command_demo_freeze_check)

    demo = subcommands.add_parser(
        "demo",
        help="Safely prepare and start the isolated synthetic interview demo",
    )
    demo.add_argument("--port", default=8000, type=_port_argument)
    demo.add_argument(
        "--open-browser",
        action="store_true",
        help="On macOS, open the Presenter Hub only after loopback health checks pass",
    )
    demo.set_defaults(handler=command_demo)

    interview_demo_now = subcommands.add_parser(
        "interview-demo-now",
        help="Start the focused loopback-only synthetic interview demo",
    )
    interview_demo_now.add_argument("--port", default=8000, type=_port_argument)
    interview_demo_now.add_argument(
        "--open-browser",
        action="store_true",
        help="On macOS, open the Presenter Hub only after focused live checks pass",
    )
    interview_demo_now.set_defaults(handler=command_interview_demo_now)

    customer_demo = subcommands.add_parser(
        "customer-demo",
        help="Start the isolated localhost-only synthetic customer sandbox",
    )
    customer_demo.add_argument("--port", default=8010, type=_port_argument)
    customer_demo.add_argument(
        "--open-browser",
        action="store_true",
        help="On macOS, open the customer hub only after focused live checks pass",
    )
    customer_demo.set_defaults(handler=command_customer_demo)

    run = subcommands.add_parser("run", help="Run the local Django server")
    run.add_argument("--host", default="127.0.0.1")
    run.add_argument("--port", default=8000, type=_port_argument)
    run.add_argument(
        "--allow-unsafe-host",
        action="store_true",
        help=(
            "Second deliberate gate for a reviewed non-loopback bind; "
            "CARE4_ALLOW_UNSAFE_BIND must also be true"
        ),
    )
    run.set_defaults(handler=command_run)

    verify = subcommands.add_parser(
        "verify", help="Run the complete offline suite and write the JSON verification report"
    )
    verify.set_defaults(handler=command_verify)

    for cli_name, help_text, handler in (
        ("seed-demo", "Idempotently seed synthetic demonstration data", command_seed_demo),
        (
            "reset-demo",
            "Reset synthetic demonstration data and generated local credentials",
            command_reset_demo,
        ),
        (
            "enforce-retention",
            "Enforce configured local media and export retention",
            command_enforce_retention,
        ),
        ("verify-audit", "Verify all organization audit chains", command_verify_audit),
        (
            "delete-demo-data",
            "Idempotently delete only identified synthetic demo data",
            command_delete_demo_data,
        ),
    ):
        command_parser = subcommands.add_parser(cli_name, help=help_text)
        command_parser.set_defaults(handler=handler)

    verify_package = subcommands.add_parser(
        "verify-package", help="Verify one or all encrypted signed assessment packages"
    )
    verify_package.add_argument("--package-id", type=_uuid_argument)
    verify_package.set_defaults(handler=command_verify_package)

    rotate = subcommands.add_parser(
        "rotate-tenant-key",
        help="Create a new active tenant data key while retaining old-key reads",
    )
    rotate.add_argument("--organization-id", required=True, type=_uuid_argument)
    rotate.add_argument("--reason-code", required=True, type=_reason_argument)
    rotate.set_defaults(handler=command_rotate_tenant_key)

    rewrap = subcommands.add_parser(
        "rewrap-tenant-keys",
        help=(
            "Rewrap every tenant key for a planned master-key rotation; "
            "keys are prompted securely by default"
        ),
    )
    rewrap.add_argument(
        "--old-key-environment",
        metavar="NAME",
        help="Read current key from this explicitly named environment variable",
    )
    rewrap.add_argument(
        "--new-key-environment",
        metavar="NAME",
        help="Read new key from this explicitly named environment variable",
    )
    rewrap.set_defaults(handler=command_rewrap_tenant_keys)

    export = subcommands.add_parser(
        "export-assessment",
        help="Export a verified signed assessment package under a generated local name",
    )
    export.add_argument("--assessment-id", required=True, type=_uuid_argument)
    export.add_argument(
        "--format",
        dest="export_format",
        required=True,
        choices=("plaintext", "encrypted"),
    )
    export.add_argument(
        "--passphrase-environment",
        metavar="NAME",
        help="For encrypted export, read the passphrase from this named environment variable",
    )
    export.set_defaults(handler=command_export_assessment)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    try:
        parser = build_parser()
        arguments = parser.parse_args(argv)
        if arguments.command == "voice-lab":
            return command_voice_lab(arguments)
        _configure_data_root_from_environment()
        if (
            getattr(arguments, "command", None) == "bootstrap"
            and "CARE4_DATA_ROOT" not in os.environ
        ):
            # A bare first-run command must not adopt an ambiguous legacy
            # database. Use the marker-owned interview runtime by default.
            _select_interview_data_root(allow_create=True)
        elif (
            getattr(arguments, "command", None)
            not in {
                None,
                "demo",
                "demo-ready",
                "customer-demo",
                "customer-demo-ready",
            }
            and "CARE4_DATA_ROOT" not in os.environ
            and DEFAULT_INTERVIEW_DATA_ROOT.exists()
        ):
            # Once installed, bare operator commands consistently use the same
            # marker-owned demo rather than the unrelated legacy runtime.
            _select_interview_data_root(allow_create=False)
        handler = arguments.handler
        result = handler(arguments)
    except OperatorError as exc:
        print(f"FAIL {exc.code}: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print(
            "FAIL CARE4-INTERRUPTED: Operation interrupted; no completion is claimed",
            file=sys.stderr,
        )
        return 130
    except Exception as exc:
        print(
            f"FAIL CARE4-UNEXPECTED: Operation failed safely ({type(exc).__name__}); "
            "inspect local state and run doctor before retrying",
            file=sys.stderr,
        )
        return 1
    if not isinstance(result, int):
        print("FAIL CARE4-RESULT: Command returned an invalid result", file=sys.stderr)
        return 1
    return result


if __name__ == "__main__":
    raise SystemExit(main())

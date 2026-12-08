"""Strict standard-library access to Care4's canonical Python support policy."""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NoReturn

from care4.safe_files import SafeFileError, read_bounded_regular_file

REPOSITORY_ROOT = Path(__file__).absolute().parent.parent
DEFAULT_POLICY_PATH = REPOSITORY_ROOT / "policies" / "runtime-support.v1.json"
MAX_POLICY_BYTES = 8 * 1024
POLICY_KEYS = frozenset(
    {
        "schema_id",
        "schema_version",
        "minimum",
        "maximum_exclusive",
        "supported_minor_versions",
    }
)


class RuntimeSupportError(RuntimeError):
    """The runtime-support policy is missing, malformed, or internally inconsistent."""


@dataclass(frozen=True)
class RuntimeSupportPolicy:
    """Validated inclusive-minimum/exclusive-maximum Python minor-version policy."""

    schema_version: str
    minimum: tuple[int, int]
    maximum_exclusive: tuple[int, int]
    supported_minor_versions: tuple[str, ...]

    def supports(self, version: Sequence[int]) -> bool:
        if len(version) < 2:
            return False
        major, minor = version[0], version[1]
        if (
            isinstance(major, bool)
            or isinstance(minor, bool)
            or not isinstance(major, int)
            or not isinstance(minor, int)
        ):
            return False
        return self.minimum <= (major, minor) < self.maximum_exclusive

    @property
    def range_label(self) -> str:
        lower = ".".join(str(item) for item in self.minimum)
        upper = ".".join(str(item) for item in self.maximum_exclusive)
        return f">={lower},<{upper}"


def _raise_duplicate(key: str) -> NoReturn:
    raise RuntimeSupportError(f"duplicate runtime-support policy key: {key}")


def _pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            _raise_duplicate(key)
        result[key] = value
    return result


def _version_pair(value: object, *, field: str) -> tuple[int, int]:
    if (
        not isinstance(value, list)
        or len(value) != 2
        or any(isinstance(item, bool) or not isinstance(item, int) for item in value)
    ):
        raise RuntimeSupportError(f"{field} must be exactly two non-boolean integers")
    pair = (value[0], value[1])
    if not 3 <= pair[0] <= 99 or not 0 <= pair[1] <= 99:
        raise RuntimeSupportError(f"{field} is outside the supported policy syntax")
    return pair


def _read_policy_bytes(path: Path) -> bytes:
    try:
        return read_bounded_regular_file(
            trusted_root=path.parent,
            relative_path=path.name,
            maximum_bytes=MAX_POLICY_BYTES,
            purpose="Runtime-support policy",
            allow_empty=False,
        )
    except SafeFileError as exc:
        raise RuntimeSupportError("runtime-support policy is missing or unreadable") from exc


def load_runtime_support_policy(
    path: Path = DEFAULT_POLICY_PATH,
) -> RuntimeSupportPolicy:
    """Load and fully validate the canonical policy without third-party packages."""

    def reject_constant(value: str) -> NoReturn:
        raise RuntimeSupportError(f"non-finite policy value is forbidden: {value}")

    try:
        text = _read_policy_bytes(path).decode("utf-8", errors="strict")
        raw = json.loads(
            text,
            object_pairs_hook=_pairs,
            parse_constant=reject_constant,
        )
    except RuntimeSupportError:
        raise
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RuntimeSupportError("runtime-support policy is not strict UTF-8 JSON") from exc
    if not isinstance(raw, dict) or set(raw) != POLICY_KEYS:
        raise RuntimeSupportError("runtime-support policy has missing or unknown fields")
    if raw["schema_version"] != "1.0":
        raise RuntimeSupportError("unsupported runtime-support policy schema version")
    if raw["schema_id"] != "https://care4.local/schemas/v1/runtime-support.schema.json":
        raise RuntimeSupportError("runtime-support policy declares the wrong schema")
    minimum = _version_pair(raw["minimum"], field="minimum")
    maximum = _version_pair(raw["maximum_exclusive"], field="maximum_exclusive")
    if minimum >= maximum or minimum[0] != maximum[0]:
        raise RuntimeSupportError("runtime-support range must be ordered within one major version")
    versions = raw["supported_minor_versions"]
    if (
        not isinstance(versions, list)
        or not versions
        or len(versions) > 20
        or any(not isinstance(value, str) or len(value) > 12 for value in versions)
    ):
        raise RuntimeSupportError("supported_minor_versions must be a bounded string array")
    expected = tuple(f"{minimum[0]}.{minor}" for minor in range(minimum[1], maximum[1]))
    supplied = tuple(versions)
    if supplied != expected or len(set(supplied)) != len(supplied):
        raise RuntimeSupportError(
            "supported_minor_versions must exactly enumerate the canonical range in order"
        )
    return RuntimeSupportPolicy(
        schema_version="1.0",
        minimum=minimum,
        maximum_exclusive=maximum,
        supported_minor_versions=supplied,
    )


RUNTIME_SUPPORT_POLICY = load_runtime_support_policy()


def is_supported_python(version: Sequence[int]) -> bool:
    """Return whether a version tuple is inside the reviewed minor-version range."""

    return RUNTIME_SUPPORT_POLICY.supports(version)


def python_candidate_commands(
    *,
    current_executable: str,
    windows_launcher: str | None = None,
) -> tuple[tuple[str, ...], ...]:
    """Return stable interpreter probes from newest reviewed minor to oldest."""

    candidates: list[tuple[str, ...]] = [(current_executable,)]
    for version in reversed(RUNTIME_SUPPORT_POLICY.supported_minor_versions):
        candidates.append((f"python{version}",))
    if windows_launcher:
        for version in reversed(RUNTIME_SUPPORT_POLICY.supported_minor_versions):
            candidates.append((windows_launcher, f"-{version}"))
    candidates.extend((("python3",), ("python",)))
    return tuple(dict.fromkeys(candidates))
